"""LLM 生成/修正后端：让大模型完成"数据→论断"与"定向修正候选"。

核心分工（解耦原则）
    * 大模型只做三件事：选议题、定极性、挑证据（evidence_key 组合）。
    * 数值与来源一律由后端从证据包权威注入，不信任模型回填的 value，
      从根本上杜绝造数；模型输出经白名单校验，错误反馈重试。
    * 三硬约束 C1/C2/C3、Ψ 估算、argmax 仍由 module4 确定性代码完成，
      数学正确性不交给模型。
    * 无 API key（offline）或调用失败时，回退到已验证的规则后端并在审计中
      标注 backend=rule_fallback，保证流程永远可跑、产物诚实。
"""

from __future__ import annotations

import json

from core.evidence_packet import (EvidencePacket, EvidencePacketBuilder,
                                  build_all_packets)
from core.llm_client import (LLMClient, LLMCallError, LLMError, LLMJSONError,
                             OfflineMode, ReplayMiss, get_client)
from core.local_data import LocalDataProvider
from core.module1_agents import TEMPLATES
from core.types import (Claim, ClaimType, Company, Conclusion, DefectType,
                        Premise, Role)
from experiments.rule_backend import (RuleBasedGenerationBackend,
                                      RuleBasedRevisionBackend)

# ---------------------------------------------------------------- 生成 prompt

GEN_SYSTEM = """你是一名严谨的卖方投研分析师。你只能依据给定的"证据清单"生成句级研报论断。
铁律：
1. 只能使用 evidence 中真实存在的 evidence_key；严禁编造键，严禁使用清单外的任何数字或事实。
2. conclusion.topic 必须在 allowed_topics 内；polarity 只能取 -1、0、1。
3. 只输出一个 JSON 对象，不要输出任何解释、前后缀或 markdown 代码块。
4. 多源印证、避免片面：每条论断至少引用 2 条证据，且优先选择来自不同数据源（source）的证据相互交叉验证；只有当该议题在证据清单中确实仅存在单一数据源时，才允许单来源论断。
输出格式：
{"claims":[{"claim_type":"fact","conclusion":{"topic":"REVENUE_GROWTH","polarity":1},"methods":["vertical_compare"],"evidence_keys":["cninfo:营业收入:2024","cninfo:营业收入:2025"]}]}
字段约定：
- claim_type：fact=事实陈述（数值/篇幅/份数）；dir=方向或高低判断（估值、跑赢跑输、好坏）；attr=归因（事件与结果的因果联系）。
- polarity：+1 正向/利好/低估/上涨/跑赢/增加；-1 反向/利空/高估/下跌/跑输/减少；0 中性/持平。
- methods：从给定 methods 清单中选择与该论断最匹配的一个或多个。
请确保每条论断的证据充分、用足清单中不同来源的事实交叉印证，极性与数据方向一致。"""


def gen_user_message(packet: EvidencePacket) -> str:
    payload = json.dumps(packet.to_prompt_dict(), ensure_ascii=False)
    sources = sorted(packet.allowed_sources)
    return (f"以下是 {packet.company.name}（{packet.company.code}）的"
            f"{packet.role.value} 角色证据包：\n{payload}\n"
            f"本角色可引用数据源：{sources}。"
            "请基于这些证据，覆盖该角色可被支持的议题，生成 2-4 条论断；"
            "当存在多个数据源时务必跨源组合证据交叉印证，严格只输出规定格式的 JSON。")


# ---------------------------------------------------------------- 修正 prompt

REV_SYSTEM = """你是一名投研质量复核专家。给定一条未达可信度阈值的论断及其缺陷类型，你要产出"不漂移"的修正候选。
要求：
1. 议题（topic）与结论极性必须与原论断保持一致，禁止议题漂移。
2. 只能使用证据清单中真实存在的 evidence_key，且必须保留原论断中未受攻击的来源；严禁编造键或数字。
3. 针对缺陷补证据，并优先引入来自不同数据源的独立证据形成交叉验证：推理跳跃则增加前提，缺乏独立验证则增加异源独立来源，前提质量差则换用/补充更权威来源；只要证据清单中存在第二个数据源，修正候选就应覆盖至少 2 个来源。
4. 只输出一个 JSON 对象，不要解释或 markdown。
输出格式：{"candidates":[{"note":"修正思路","evidence_keys":["evidence_key","evidence_key"]}]}
请给出 2-3 个不同的、证据键组合互不相同的候选。"""


def rev_user_message(claim: Claim, defect: DefectType,
                     packet: EvidencePacket) -> str:
    used = [p.evidence_key for p in claim.premises]
    unused = [e.evidence_key for e in packet.evidence if e.evidence_key not in used]
    context = {
        "原论断": {
            "claim_type": claim.claim_type.value,
            "conclusion": {"topic": claim.conclusion.topic,
                           "polarity": claim.conclusion.polarity},
            "已用证据": used, "当前可信度": round(claim.phi, 4),
        },
        "缺陷类型": defect.value,
        "证据清单": packet.to_prompt_dict()["evidence"],
        "尚未引用的证据": unused,
        "硬约束": ["C1 议题与极性不变", "C2 保留未受攻击的来源",
                  "C3 不得与高可信结论同议题反极性"],
    }
    return json.dumps(context, ensure_ascii=False)


# ---------------------------------------------------------------- 生成后端

class LLMGenerationBackend:
    """模块2 后端：按角色分别调用 LLM，grounded 校验后汇总为 Claim。"""

    def __init__(self, provider: LocalDataProvider,
                 client: LLMClient | None = None, max_attempts: int = 2) -> None:
        self.dp = provider
        self.client = client or get_client()
        self.max_attempts = max_attempts
        self._next_id = 1
        self.rule = RuleBasedGenerationBackend(provider)
        self.builder = EvidencePacketBuilder(provider)
        self.audit: dict[str, dict] = {}

    def _id(self) -> int:
        cid = self._next_id
        self._next_id += 1
        return cid

    def generate_claims(self, team, company: Company) -> list[Claim]:
        packets = build_all_packets(self.dp, company)
        all_claims: list[Claim] = []
        role_audit: dict[str, dict] = {}

        # 整体离线：直接回退规则后端，保持与已验证结果一致。
        if self.client.mode == "offline":
            rule_claims = self.rule.generate_claims(team, company)
            self.audit[company.code] = {
                "mode": "offline", "per_role": {r.value: "rule_fallback"
                                                for r in Role}}
            return rule_claims

        for role, packet in packets.items():
            claims, info = self._generate_role(role, packet)
            role_audit[role.value] = info
            all_claims.extend(claims)

        self.audit[company.code] = {"mode": self.client.mode,
                                    "per_role": role_audit}
        all_claims.sort(key=lambda a: a.claim_id)
        return all_claims

    # ---- 单角色：LLM + 校验 + 重试 + 回退 ----
    def _generate_role(self, role: Role, packet: EvidencePacket):
        messages = [{"role": "system", "content": GEN_SYSTEM},
                    {"role": "user", "content": gen_user_message(packet)}]
        history: list[dict] = []

        for attempt in range(self.max_attempts + 1):
            try:
                data = self.client.complete_json(messages)
            except (OfflineMode, ReplayMiss, LLMCallError, LLMJSONError) as exc:
                history.append({"attempt": attempt, "error": str(exc)})
                break  # 不可恢复（离线/缓存缺失/调用失败），直接回退
            claims, hard_errors, soft_warnings = self._validate(role, packet, data)
            history.append({"attempt": attempt, "raw": data,
                            "hard_errors": hard_errors,
                            "soft_warnings": soft_warnings})
            if claims and not hard_errors:
                # 软警告（单源可改善）在最后一次尝试时不再阻断，直接接受。
                if not soft_warnings or attempt == self.max_attempts:
                    return claims, {"backend": "llm", "history": history}
                messages = messages + [
                    {"role": "assistant",
                     "content": json.dumps(data, ensure_ascii=False)},
                    {"role": "user",
                     "content": "请改进多源印证后重新输出完整JSON："
                                + "; ".join(soft_warnings)}]
            elif hard_errors:
                messages = messages + [
                    {"role": "assistant",
                     "content": json.dumps(data, ensure_ascii=False)},
                    {"role": "user",
                     "content": "以下问题导致论断不合法，请修正并重新输出完整"
                                f"JSON：{'; '.join(hard_errors)}"}]
        # 回退到规则后端（仅该角色），用本后端 id 序列重建。
        rule_method = {
            Role.FIN: self.rule._financial,
            Role.MKT: self.rule._market,
            Role.NEWS: self.rule._news_role,
            Role.MGMT: self.rule._management,
            Role.RISK: self.rule._risk,
        }[role]
        fallback = self._reassign(rule_method(packet.company))
        return fallback, {"backend": "rule_fallback", "history": history}

    # ---- grounded 校验（硬错误必须拒绝；单源软警告不阻断）----
    def _validate(self, role: Role, packet: EvidencePacket, data):
        tpl = TEMPLATES[role]
        claims, hard_errors, soft_warnings, seen = [], [], [], set()
        raw = data.get("claims", []) if isinstance(data, dict) else []
        all_sources = packet.allowed_sources
        for i, rc in enumerate(raw):
            try:
                topic = rc["conclusion"]["topic"]
                pol = int(rc["conclusion"]["polarity"])
                ctype = ClaimType(rc["claim_type"])
                keys = list(rc.get("evidence_keys", []))
                methods = list(rc.get("methods", []))
            except (KeyError, TypeError, ValueError) as exc:
                hard_errors.append(f"第{i+1}条结构错误({exc})")
                continue
            if topic not in tpl.allowed_topics:
                hard_errors.append(f"第{i+1}条议题'{topic}'越界")
                continue
            if ctype not in tpl.allowed_claim_types:
                hard_errors.append(f"第{i+1}条类型'{ctype.value}'越界")
                continue
            if pol not in (-1, 0, 1):
                hard_errors.append(f"第{i+1}条极性非法")
                continue
            if not keys:
                hard_errors.append(f"第{i+1}条缺少证据")
                continue
            bad = [k for k in keys if k not in packet.key_set]
            if bad:
                hard_errors.append(f"第{i+1}条引用不存在的证据键{bad}")
                continue
            dedup_key = (topic, tuple(sorted(keys)))
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            cid = self._id()
            premises = []
            for j, key in enumerate(keys):
                ev = next(e for e in packet.evidence if e.evidence_key == key)
                premises.append(Premise(f"p{cid}_{j}", ev.source,
                                        value=ev.value, evidence_key=key))
            source_ids = sorted({p.source_id for p in premises})
            clean_methods = [m for m in methods if m in tpl.methods]
            claims.append(Claim(cid, f"{role.value}_0", premises,
                                Conclusion(topic, pol), ctype, source_ids,
                                clean_methods, 0))
            # 软警告：仅单一来源，且该 packet 内确实存在其他数据源。
            used_sources = {p.source_id for p in premises}
            if len(used_sources) == 1 and len(all_sources) > 1:
                other = sorted(all_sources - used_sources)
                soft_warnings.append(
                    f"第{i+1}条仅用单一来源{source_ids}，请补充来自{other}的"
                    "证据交叉印证，避免片面")
        return claims, hard_errors, soft_warnings

    def _reassign(self, rule_claims: list[Claim]) -> list[Claim]:
        out = []
        for rc in rule_claims:
            cid = self._id()
            new_p = [Premise(f"p{cid}_{j}", p.source_id, value=p.value,
                             evidence_key=p.evidence_key)
                     for j, p in enumerate(rc.premises)]
            out.append(Claim(cid, rc.agent_id, new_p, rc.conclusion,
                             rc.claim_type, list(rc.source_ids),
                             list(rc.methods), 0))
        return out


# ---------------------------------------------------------------- 修正后端

class LLMRevisionBackend:
    """模块4 后端：LLM 产出修正候选，grounded 校验；硬约束与 argmax 由代码完成。"""

    def __init__(self, provider: LocalDataProvider,
                 client: LLMClient | None = None, max_attempts: int = 2) -> None:
        self.dp = provider
        self.client = client or get_client()
        self.max_attempts = max_attempts
        self._next_id = 5000
        self.rule = RuleBasedRevisionBackend(provider)
        self.builder = EvidencePacketBuilder(provider)
        self.audit: dict[str, list] = {}

    def _cid(self) -> int:
        cid = self._next_id
        self._next_id += 1
        return cid

    def propose_candidates(self, claim: Claim, defect: DefectType,
                           company: Company | None = None) -> list[Claim]:
        if company is None:
            raise LLMError("LLM 修正需要 company 以定位证据包")
        packet = self.builder.build(company, claim.role)
        self.audit.setdefault(company.code, [])

        if self.client.mode == "offline":
            cands = self.rule.propose_candidates(claim, defect)
            self.audit[company.code].append({"claim": claim.claim_id,
                                             "backend": "rule_fallback"})
            return cands

        messages = [{"role": "system", "content": REV_SYSTEM},
                    {"role": "user",
                     "content": rev_user_message(claim, defect, packet)}]
        for attempt in range(self.max_attempts + 1):
            try:
                data = self.client.complete_json(messages)
            except (OfflineMode, ReplayMiss, LLMCallError, LLMJSONError) as exc:
                self.audit[company.code].append(
                    {"claim": claim.claim_id, "backend": "rule_fallback",
                     "error": str(exc)})
                return self.rule.propose_candidates(claim, defect)
            cands, errors = self._validate(data, claim, packet)
            if cands and not errors:
                self.audit[company.code].append(
                    {"claim": claim.claim_id, "backend": "llm", "raw": data})
                return cands
            messages = messages + [
                {"role": "assistant",
                 "content": json.dumps(data, ensure_ascii=False)},
                {"role": "user",
                 "content": f"候选不合法，请修正后重输出完整JSON：{'; '.join(errors)}"}]
        return self.rule.propose_candidates(claim, defect)

    def _validate(self, data, claim: Claim, packet: EvidencePacket):
        errors, cands, seen = [], [], set()
        raw = data.get("candidates", []) if isinstance(data, dict) else []
        for i, rc in enumerate(raw):
            try:
                keys = list(rc["evidence_keys"])
            except (KeyError, TypeError) as exc:
                errors.append(f"候选{i+1}结构错误({exc})")
                continue
            if not keys:
                errors.append(f"候选{i+1}缺少证据")
                continue
            bad = [k for k in keys if k not in packet.key_set]
            if bad:
                errors.append(f"候选{i+1}引用不存在的证据键{bad}")
                continue
            sig = tuple(sorted(keys))
            if sig in seen:
                continue
            seen.add(sig)
            cid = self._cid()
            premises = []
            for j, key in enumerate(keys):
                ev = next(e for e in packet.evidence if e.evidence_key == key)
                premises.append(Premise(f"p{cid}_{j}", ev.source,
                                        value=ev.value, evidence_key=key))
            source_ids = sorted({p.source_id for p in premises})
            cands.append(Claim(
                cid, claim.agent_id, premises, claim.conclusion,
                claim.claim_type, source_ids, list(claim.methods),
                claim.debate_round))
        return cands, errors
