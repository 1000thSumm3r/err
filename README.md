# 多智能体 LLM 研报生成 · 研究实验项目

依据《形式化规约》构建的研究闭环：**原问题数学公式 → 句级生成 → 攻击论辩 → 可信度迭代 → 定向修正 → 拓扑成文 → baseline 对比**。
当前为**真实 LLM 接入版**：生成/修正由 DeepSeek（可替换任意 OpenAI 兼容端点）完成，数学与防造数逻辑由确定性代码保证。

## 快速开始

```powershell
$env:ARGMIN_LLM_BASE_URL="https://api.deepseek.com/v1"
$env:ARGMIN_LLM_API_KEY="<你的key>"
$env:ARGMIN_LLM_MODEL="deepseek-chat"
python run_deepseek.py        # 全量 pipeline + 导出 CSV/SVG + 重建可视化
```

运行模式（`ARGMIN_LLM_MODE`）：`live` 真调并按请求哈希缓存；`replay` 只读缓存零费用复现；`offline` 回退规则后端并诚实标注。无 key 时 `auto` 自动走 offline。

## 目录结构

```
argmin_research_project/
├── config.py                 全部自由参数（含攻击强度、可采用率目标、收敛轮上限）
├── run_deepseek.py           真实 LLM 全量入口
├── core/                     确定性核心（与生成后端解耦）
│   ├── types.py              八元组 Claim/Premise、论辩图、结论
│   ├── data_layer.py         L0–L4 分层、权限 P_r、定义1 校验
│   ├── local_data.py         本地真实数据适配（读 CSV/TXT，不联网）
│   ├── evidence_packet.py    证据包构建器（grounded 白名单 + 唯一 evidence_key）
│   ├── llm_client.py         OpenAI 兼容客户端（urllib/缓存/重试/三模式）
│   ├── module1_agents.py     f1 角色指派、模板、边界
│   ├── module2_generation.py f2 句级生成、定义6 S/R/I、φ₀
│   ├── module3_argumentation.py f3 攻击、定义8 迭代、定义9 分类
│   ├── module4_revision.py   f4 定义10–12 缺陷诊断、三硬约束、argmax
│   ├── module5_layout.py     f5 定义13–15 拓扑序、争议、缺口
│   ├── metrics.py / svg_chart.py  目标函数指标 / 折线图
├── experiments/
│   ├── mock_data.py          5 家公司定义
│   ├── rule_backend.py       规则生成/修正后端（LLM 失败时的回退基础）
│   ├── llm_backend.py        LLM 生成/修正后端 + grounded 校验
│   ├── llm_pipeline.py       LLM 版 instrumented pipeline（含可采用率收敛）
│   ├── export_artifacts.py   产物 CSV/SVG 导出
│   ├── compare*.py / run_*.py    【legacy】规则/伪代码对比实验簇
├── visualization/
│   ├── llm_template.html     LLM 9 步可视化模板（可采用率演进/系统收敛）
│   ├── render_text.py        论断 → 自然语言句子（真实数值 + 兜底）
│   ├── build_llm_html.py     注入快照生成自包含 HTML
│   ├── snapshot.py / build_html.py / template.html  【legacy】规则版可视化
├── baselines/                【legacy】B1 单智能体 / B2 无修正消融
├── tests/                    冒烟测试（test_smoke / test_local）
└── outputs/
    ├── llm_visualization.html    主交付：9 步自包含可视化
    ├── llm_run/                 最新 CSV/SVG 产物
    ├── llm_cache/               活缓存（当前流程引用的 104 个响应）
    └── legacy/                  归档：旧规则路径产物
```

## 文档导航（各有分工，不重复内容）

| 文档 | 职责 |
|---|---|
| **README.md（本文）** | 项目总览、目录、运行方式、产物索引 |
| `LLM智能体设计说明.md` | 架构与工程细节：多源机制、grounded 防造数、系统收敛判据、真实运行结果、待决策项 |
| `data_inventory.md` | 真实数据资产清单、数据源→抽象源映射、适配验证与局限 |

## 公式 → 代码映射（精简）

| 定义 | 内容 | 代码 |
|---|---|---|
| 定义1–3 | 权限 P_r、模板 T_r、边界 B_r | `data_layer` / `module1_agents` |
| 定义6 | φ₀ = S^W_S · R^W_R · I^W_I | `module2_generation` |
| 定义7–8 | 攻击三类、可信度同步迭代至收敛 | `module3_argumentation` |
| 定义9 | A_pass / A_fix（阈值 θ） | `module3_argumentation.classify_claims` |
| 定义10–12 | 缺陷诊断、三硬约束、argmax 修正闭环 | `module4_revision` |
| 定义13–15 | 拓扑序、争议、信息缺口 | `module5_layout` |
| 系统收敛 | 数值收敛且 pass_rate ≥ PASS_RATE_TARGET | `llm_pipeline` |

## 产物索引（`outputs/llm_run/`）

- `llm_claims_summary.csv`：论断汇总（含句子与来源）
- `llm_scores.csv`：每条 S/R/I/φ₀/φ∞/passed/缺陷/修正轮
- `llm_pass_rate.csv`：可采用率逐轮演进
- `llm_system_convergence.csv`：系统收敛汇总（是否收敛、停止原因）
- `llm_convergence.csv`：逐轮 φ 长表；`convergence_curve_*.svg`：收敛曲线

## 关于 legacy 模块

`baselines/`、`experiments/{compare,compare_local,run_experiment,run_local}.py`、`visualization/{snapshot,build_html,template.html}` 与 `tests/` 构成**规则/伪代码对比簇**，与 LLM 主路径解耦，用于论文 baseline 消融；其历史产物已归档至 `outputs/legacy/`。如确认不再需要，可整体删除而不影响 LLM 主流程。
