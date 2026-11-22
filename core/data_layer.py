"""数据层：信息分层 L0-L4、角色数据权限 P_r、数据获取接口。

对应：
    定义1  权限映射 P: R -> 2^S，及"互不相同、互不包含"硬约束
    数据收集方案中的五层信息分层与五角色权限表
伪代码阶段：DataProvider 为接口，MockDataProvider 返回结构化占位数据；
真实爬取（AkShare/巨潮/Tushare 等）在确认后接入，不产生实际外部请求。
"""

from __future__ import annotations

from typing import Protocol

from .types import Company, DataSource, Layer, Role


# ---------------------------------------------------------------- 数据源注册表

# 每个分层注册两个以内的代表性数据源（与任务书"每样最多两个来源"一致）。
# authority 为 au(.) 占位值：L0 最高，依次递减。
SOURCE_REGISTRY: dict[str, DataSource] = {
    "cninfo":     DataSource("cninfo",     Layer.L0, 0.95),   # 巨潮：财报/公告/MD&A
    "tushare":    DataSource("tushare",    Layer.L0, 0.85),   # 结构化财务（可选）
    "akshare":    DataSource("akshare",    Layer.L1, 0.80),   # 股价/指数/估值/申万
    "baostock":   DataSource("baostock",   Layer.L1, 0.75),
    "stats_gov":  DataSource("stats_gov",  Layer.L2, 0.90),   # 宏观指标
    "sw_industry": DataSource("sw_industry", Layer.L2, 0.78), # 行业分类/可比
    "cls":        DataSource("cls",        Layer.L3, 0.65),   # 新闻元数据
    "broker_report": DataSource("broker_report", Layer.L3, 0.70),  # 券商研报
    "qcc":        DataSource("qcc",        Layer.L4, 0.60),   # 工商
    "cnipa":      DataSource("cnipa",      Layer.L4, 0.65),   # 专利
    "supply_chain": DataSource("supply_chain", Layer.L4, 0.55),  # 产业链
}


# ---------------------------------------------------------------- 角色权限 P_r

# 严格按数据收集方案的五角色权限表。
# 注：方案中"市场分析 L0 股价"的 L0 为笔误，股价在信息分层中属 L1，此处按 L1 实现。
# 分配满足定义1：任意两角色权限互不相同且互不包含（check_permission_diversity 验收）。
# 关键区分：FIN 用 tushare 做结构化财务；NEWS 用 baostock 取事件窗口股价；
# RISK 用 akshare 算市场风险指标（波动率/beta）、supply_chain 取上下游。
PERMISSIONS: dict[Role, frozenset[str]] = {
    Role.FIN: frozenset({"cninfo", "tushare"}),                 # L0 财务/基本面/公告
    Role.MKT: frozenset({"akshare", "baostock", "sw_industry",
                         "stats_gov", "broker_report"}),        # L1 股价 + L2 可比/宏观 + L3 研报
    Role.NEWS: frozenset({"cninfo", "baostock", "cls"}),       # L0 公告 + L1 窗口股价 + L3 新闻
    Role.MGMT: frozenset({"cninfo", "broker_report", "cnipa", "qcc"}),  # L0 MD&A + L3 + L4
    Role.RISK: frozenset({"cninfo", "akshare", "cls",
                          "supply_chain"}),                      # L0 + L3 负面 + L4 上下游
}


def check_permission_diversity(permissions: dict[Role, frozenset[str]]) -> bool:
    """定义1 硬约束：forall r_i != r_j, P_ri != P_rj 且 P_ri not subset P_rj。

    返回 True 当且仅当全部角色对满足；否则返回 False（调用方应阻断实验）。
    """
    roles = list(permissions.keys())
    for i in range(len(roles)):
        for j in range(i + 1, len(roles)):
            pi, pj = permissions[roles[i]], permissions[roles[j]]
            if pi == pj:
                return False
            if pi.issubset(pj) or pj.issubset(pi):
                return False
    return True


# ---------------------------------------------------------------- 数据获取接口

class DataProvider(Protocol):
    """数据获取接口：真实实现接入 AkShare/巨潮等，mock 实现返回占位。"""

    def get_data_slice(self, company: Company,
                       source_ids: frozenset[str]) -> dict[str, object]:
        """返回角色权限内的数据子集 D_r（键为数据源 id，值为占位记录）。"""
        ...


class MockDataProvider:
    """伪代码阶段的内存实现：不发起任何网络请求，仅返回结构化占位。"""

    def get_data_slice(self, company: Company,
                       source_ids: frozenset[str]) -> dict[str, object]:
        # 占位记录：仅标识来源与公司，不含真实数值/文本。
        return {
            sid: {
                "source": sid,
                "layer": SOURCE_REGISTRY[sid].layer.value,
                "company": company.code,
                "records": [],   # 正式版填充 DataFrame / 文本
            }
            for sid in source_ids
        }
