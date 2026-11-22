"""全局配置：数学规约文档中的全部自由参数集中于此。

符号对照（规约文档 1.2 全局符号表 / 2.6 系统目标函数）：
    W_S, W_R, W_I   定义6 初始可信度三维度权重（文档中记 alpha, beta, gamma）
    K_MAX           定义6 完整推理所需前提数 k_max
    EPSILON         定义8 收敛容差 epsilon
    MAX_ITER        定义8 可信度迭代上限（防不收敛的工程保护）
    THETA           定义9 达标阈值 theta
    G_CAP           定义8 饱和函数 g 的上界 0.5
    LAMBDA          定义11 正则权重 lambda
    TAU_ANCHOR      定义11 议题锚定阈值 tau_anchor
    RHO_MAX         定义12 最大修正轮次 rho_max
    A1, A2, A3      系统目标函数权重 alpha_1/2/3，满足和为 1
伪代码阶段所有取值为占位默认值，正式实验前需标定（规约文档 P0 补全项）。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    # ---- 定义6：初始可信度 phi_0 = S^W_S * R^W_R * I^W_I ----
    W_S: float = 0.4               # 溯源质量权重
    W_R: float = 0.3               # 推理有效性权重
    W_I: float = 0.3               # 信息独立性权重
    K_MAX: int = 5                 # 完整推理所需前提数

    # ---- 定义8：可信度迭代与收敛 ----
    EPSILON: float = 1e-4          # 收敛容差
    MAX_ITER: int = 100            # 迭代上限
    G_CAP: float = 0.5             # g: [0,1] -> [0, 0.5]
    G_SLOPE: float = 0.5           # 占位饱和线性段斜率（具体形式 P0 补全）

    # ---- 定义7/8：攻击类型基础强度系数（P0 标定占位）----
    AS_REBUT: float = 0.7
    AS_UNDERCUT: float = 0.5
    AS_UNDERMINE: float = 0.35

    # ---- 定义9：达标分类 ----
    THETA: float = 0.6

    # ---- 定义11/12：定向修正 ----
    LAMBDA: float = 0.2            # 融合度正则权重
    TAU_ANCHOR: float = 0.7        # 议题锚定相似度阈值
    RHO_MAX: int = 3               # 单论断最大修正轮次（定义12）

    # ---- 系统级收敛：以"可采用率"而非纯数值收敛为停机判据 ----
    PASS_RATE_TARGET: float = 0.7  # 可采用率目标（passed 占比，"大部分"）
    REVISION_MAX_ROUNDS: int = 8   # 系统定向修正迭代硬上限（防不收敛）

    # ---- 系统目标函数：alpha_1 + alpha_2 + alpha_3 = 1 ----
    A1: float = 0.4                # Fact 事实准确性权重
    A2: float = 0.35               # Cons 逻辑一致性权重
    A3: float = 0.25               # Cov 内容覆盖率权重

    def __post_init__(self) -> None:
        assert abs(self.W_S + self.W_R + self.W_I - 1.0) < 1e-9
        assert abs(self.A1 + self.A2 + self.A3 - 1.0) < 1e-9
        assert 0.0 <= self.THETA <= 1.0
        assert 0.0 < self.EPSILON < 1.0
        assert 0.0 <= self.AS_UNDERMINE <= self.AS_UNDERCUT <= self.AS_REBUT <= 1.0
        assert 0.0 < self.PASS_RATE_TARGET <= 1.0
        assert self.REVISION_MAX_ROUNDS >= 1


DEFAULT_CONFIG = Config()
