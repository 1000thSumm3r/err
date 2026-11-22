# LLM 多智能体研报生成：智能体设计与工程说明

## 1. 目标与核心结论

把"数据→论断"（f2）与"定向修正候选"（f4）两步都交给大模型完成，同时保证：
- **模型不造数**：所有进入系统的数值均来自真实数据，经白名单校验；
- **数学不漂移**：S/R/I、φ₀、攻击、迭代、三硬约束、Ψ、argmax 全部由确定性代码完成；
- **无 key 可跑、配 key 可真调**：live / replay / offline 三模式。**已用 DeepSeek（deepseek-chat）真实跑通 5 家全流程，全部 backend=llm、无回退**；无 key 时 offline 回退规则后端并诚实标注。

**本轮四项改造（最终目标：大部分句子可采用，而非仅数值稳定）**
- **多源交叉印证、避免片面**：生成/修正 prompt 加铁律，每条论断至少 2 条证据且优先选择不同数据源相互交叉验证；单源仅在该议题确无第二数据源时允许。校验拆为硬错误（拒绝重试）与软警告（单源可改善，最后一次尝试不阻断、不触发回退）。
- **缩小攻击力度**：AS_REBUT/UNDERCUT/UNDERMINE 由 1.0/0.8/0.6 下调至 0.7/0.5/0.35，减少对可信度的过度压制。
- **收敛判据重构**：系统收敛 = 数值迭代已收敛且句级可采用率 pass_rate ≥ PASS_RATE_TARGET(0.7)；不达标即继续定向修正，系统硬上限 REVISION_MAX_ROUNDS(8)、单论断修正上限 RHO_MAX(3)；达上限仍不达标诚实标记未完全收敛。
- **句级可采用率**：pass_rate = 高可信（φ≥θ）论断数 / 论断总数，逐轮记录并在可视化中展示演进。

## 2. 总体架构（计算与生成分离，模块解耦）

```
LocalDataProvider（真实 CSV/TXT，只读）
        │ 构造
EvidencePacketBuilder → 证据包（每条事实带唯一 evidence_key + 真实 value）
        │ 注入 prompt
LLM 生成/修正后端 → 模型只输出"议题 + 极性 + evidence_key 组合"
        │ 后置 grounded 校验（白名单/边界/权限，错误反馈重试）
五模块确定性数学（module2–5：φ₀、攻击、迭代、三硬约束、argmax、拓扑成文）
        │ 快照
增强 HTML（只展示，不重算）+ CSV/SVG 产物
```

## 3. 智能体设计

### 3.1 五角色与证据包（`core/evidence_packet.py`）
每个角色只装配其权限内、与议题相关的真实证据，每条证据形如
`{evidence_key, source, label, value, unit}`。金额保持"元"、比例保持小数、价格"元/股"，换算在 prompt 中告知，由模型负责表达。

### 3.2 生成智能体（`experiments/llm_backend.py: LLMGenerationBackend`）
模型只做三个决策，输出严格 JSON：
```json
{"claims":[{"claim_type":"fact",
  "conclusion":{"topic":"REVENUE_GROWTH","polarity":1},
  "methods":["vertical_compare"],
  "evidence_keys":["cninfo:营业收入:2024","cninfo:营业收入:2025"]}]}
```
- 选议题（topic 须在白名单）、定极性（-1/0/1，由模型基于数据判断）、挑证据（key 须真实存在）；
- 后端据 key 从证据包**权威注入 source 与 value**，不采信模型回填值，再构造 `Claim`。
- prompt 含多源铁律：每条至少 2 证据、优先异源交叉印证。`_validate` 区分**硬错误**（结构/议题白名单/类型/极性/缺键，必须拒绝并重试）与**软警告**（仅单一来源且 packet 内确有其他数据源时提示补异源；最后一次尝试不阻断；fin 证据包仅单源故不触发）。

### 3.3 修正智能体（`LLMRevisionBackend`）
输入原论断、缺陷类型（`diagnose_defect`：src/infer/unver/rebut_missed）、未引用证据清单与三硬约束，模型输出 2–3 个不同 evidence_key 组合的候选；议题与极性强制不变（C1 锚定）。候选合法性、Ψ、argmax 仍由代码完成。

## 4. Grounded 防造数机制（四重保障）

1. **证据封闭**：prompt 明确"只能用清单内 evidence_key，禁止清单外数字/事实"；
2. **权威注入**：前提 value 一律取证据包真实值，模型不提供数值；
3. **后置校验**：key 白名单、议题/类型边界、数据源权限，任一不满足即拒绝；
4. **错误反馈重试**：把具体错误回灌模型重输出（默认 2 次）；仍失败则该角色回退规则后端并标注 `rule_fallback`。

## 5. 分工边界（哪些交给 LLM，哪些确定性）

| 环节 | 承担方 | 位置 |
|---|---|---|
| 选议题、定极性、挑证据组合、修正思路 | LLM | llm_backend.py |
| 前提数值/来源注入 | 确定性（证据包） | evidence_packet.py |
| S/R/I、φ₀（定义6） | 确定性 | module2_generation.py |
| 攻击判定/强度、φ 迭代至收敛（定义7–8） | 确定性 | module3_argumentation.py |
| 三硬约束 C1/C2/C3、Ψ、argmax（定义11） | 确定性 | module4_revision.py |
| 拓扑序、争议、缺口、审计链（定义13–15） | 确定性 | module5_layout.py |

## 6. 三模式、缓存与模型接入（`core/llm_client.py`，标准库 urllib）

环境变量：`ARGMIN_LLM_MODE / BASE_URL / API_KEY / MODEL / TEMPERATURE`。
- **live**：真实调用，按请求哈希落盘 `outputs/llm_cache/`；**replay**：只读缓存离线复现；**offline**：不调用，回退规则后端。`auto`（默认）有 key 即 live，无 key 即 offline。
- 响应 429/5xx 指数退避重试；JSON 模式不被支持时客户端稳健抽取。

OpenAI 兼容端点（同一套代码切换）：

| 服务 | BASE_URL | MODEL 示例 |
|---|---|---|
| OpenAI | https://api.openai.com/v1 | gpt-4o-mini |
| DeepSeek | https://api.deepseek.com/v1 | deepseek-chat |
| 通义千问 | https://dashscope.aliyuncs.com/compatible-mode/v1 | qwen-plus |
| 本地 vLLM | http://127.0.0.1:8000/v1 | 自定 |
| Ollama | http://127.0.0.1:11434/v1 | llama3.1 |

PowerShell 真实调用示例：
```powershell
$env:ARGMIN_LLM_BASE_URL="https://api.deepseek.com/v1"
$env:ARGMIN_LLM_API_KEY="你的key"
$env:ARGMIN_LLM_MODEL="deepseek-chat"
python -m visualization.build_llm_html
```

## 7. 理论依据（设计非凭空设定）

- **检索增强生成（RAG）**：生成以外部真实证据为条件，降低幻觉、可溯源。Lewis et al., 2020, NeurIPS，https://arxiv.org/abs/2005.11401
- **结构化/约束式生成**：以固定 JSON schema 约束输出并做程序化校验，是 grounded 落地的标准工程范式；OpenAI 结构化输出文档，https://platform.openai.com/docs/guides/structured-outputs
- **论辩框架与可信度传播**：攻击关系与可接受性传播沿用 Dung 抽象论辩框架。Dung, 1995, Artificial Intelligence 77(2):321–357，https://doi.org/10.1016/0004-3702(94)00041-X
- **自我反馈迭代**：错误反馈—修正—复测的闭环对应 Self-Refine。Madaan et al., 2023，https://arxiv.org/abs/2303.17651

## 8. 运行方式与产物清单

```powershell
python -m visualization.build_llm_html   # 生成 outputs/llm_visualization.html（9步）
```
`outputs/llm_run/` 内（真实 LLM 运行）：
- `llm_claims_summary.csv`：论断汇总（公司/角色/backend/议题/极性/前提/来源/方法/句子，75 行）
- `llm_scores.csv`：S/R/I/φ₀/φ∞/达标/缺陷/修正轮
- `llm_convergence.csv`：逐轮 φ 长表（395 行）
- `convergence_curve_{code}.svg` + `convergence_index.html`：五家收敛曲线
- `llm_pass_rate.csv`：可采用率逐轮演进长表（company/rho/pass_rate/n_passed/n_total）
- `llm_system_convergence.csv`：系统收敛汇总（每公司 final_pass_rate、目标、是否收敛、停止原因、替换轮数）

真实运行入口：`python run_deepseek.py`（设置环境变量后跑全量 + 导出 + 重建 HTML）。

## 9. 真实运行结果与自检

### 9.1 DeepSeek 真实结果（5 家，全部 backend=llm）

| 公司 | 论断数 | 攻击数 | 数值收敛轮 | 最终可采用率 | 系统收敛 | 停止原因 |
|---|---|---|---|---|---|---|
| 600519 贵州茅台 | 16 | 14 | 8 | 0.5000 | 否 | no_repairable |
| 300750 宁德时代 | 16 | 12 | 8 | 0.6250 | 否 | no_repairable |
| 600036 招商银行 | 13 | 2 | 5 | 0.8462 | 是 | pass_rate_target_met |
| 600309 万华化学 | 16 | 10 | 7 | 0.7500 | 是 | pass_rate_target_met |
| 688981 中芯国际 | 15 | 2 | 5 | 1.0000 | 是 | pass_rate_target_met |

3 家（招行/万华/中芯）句级可采用率越过 0.70 目标、系统收敛；茅台、宁德未达标且诚实标记。可采用率演进：茅台 0.31→0.50 后停滞，宁德 0.31→0.625 后停滞，其余 3 家均在首轮修正即达标。

### 9.2 grounded 与一致性校验（replay 模式，零网络零费用）

独立脚本核对 76 条论断：每条前提数值与证据包真实值**完全相等**（无造数）、S/R/I/φ₀∈[0,1]、句子无 None 泄漏、生成审计覆盖 5 角色、审计链闭合、成文与 order 对齐——**共 757 项，0 失败**（含新增的系统收敛判据自洽性核对：pass_rate 演进、收敛布尔与停止原因逻辑一致）；浏览器逐页验证 9 步、5 家切换、控制台无错误。

### 9.3 过程中修复的两处健壮性问题

- **render_text 缺键**：LLM 自由组合证据使固定多键假设（如风险矩阵需两个波动率）缺键，`_pct(None)` 崩溃。修复：专门渲染加证据缺失防御 + 基于真实前提的通用兜底，任何合法论断均可出句。
- **fmtNum 字符串崩溃**：LLM 引用文本型证据（如新闻标题 `cls:news:title`），对字符串调 `toFixed` 崩溃。修复：`fmtNum` 对非数字/NaN 原样返回字符串。

## 10. 已知局限与后续优化

- **【待决策·核心瓶颈】** fin 角色证据包仅 cninfo 单源，I 恒为 0.25，φ₀=0.5808 系统性低于 θ=0.6；且财务议题（营收增长/盈利质量/现金流）在其他角色无同议题论断，跨角色背书当前不可行。这是茅台(0.50)、宁德(0.625)未收敛的根因。量化：I 需升至 0.375（φ₀=0.656，一个异角色背书）或 0.5（φ₀=0.715，补第二数据源）才过线。四个候选方向：①证据层补财务第二数据源；②让异角色产出同议题背书；③调整 I 计分/权重或 θ；④接受 fin 不达标。

- 真实 LLM 响应已按请求哈希缓存（140 个），replay 模式可零费用离线复现；replay 需设对 `ARGMIN_LLM_MODEL`，否则缓存键不匹配会误报 miss；
- 部分论断（16/76）因证据组合特殊走通用兜底渲染（带【】），数字仍真实，后续可扩充专门渲染覆盖；
- 真实数据无同议题反极性，攻击仅 undermine；放开多智能体同议题对立可产生真实 rebut/undercut；
- 修正候选的"新证据"须来自已采集证据包；若要引入新事实，先扩充证据包再生成，不可让模型直接造数；
- 自由参数（W、θ、λ、AS 等）仍为 P0 占位，需用数值级 ground truth 标定。
