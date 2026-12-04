# 扫描图像型 PDF 的 OCR 解析与结构化方案

## 1. 背景与现状

- 原始数据根（只读红线）：`D:\微信\xwechat_files\wxid_qaahc80cehbz22_dbc5\msg\file\2026-11\data\data`；本方案与代码不修改、不删除、不移动、不重命名其中任何文件。
- 既有清洗层：项目根 `pipeline\`，纯标准库 + PyMuPDF；派生产物写入 `processed\`。
- 本次检测结果（`outputs/inventory_image_pdf.json`）：公告 PDF 共 1287 个，其中 **35 个无文本层**，分布与已核实事实一致：

| 公司 | image_only | 既有 parse_status | 空 TXT（去空白 0 字符） |
| --- | --- | --- | --- |
| 300750 宁德时代 | 26 | parsed 11 / metadata_only 15 | 11 |
| 600309 万华化学 | 2 | metadata_only 2 | 0 |
| 600519 贵州茅台 | 3 | metadata_only 3 | 0 |
| 688981 中芯国际 | 4 | parsed 2 / metadata_only 2 | 2 |
| 600036 招商银行 | 0 | — | — |
| **合计** | **35** | **parsed 13 / metadata_only 22** | **13** |

> 13 个被误标 `parsed` 的 TXT 只含换行/空白，去空白后 0 字符；OCR 前正文实际缺失。检测口径：`page.get_text()` 全文 0 字符；页面内嵌图缺失时标注为 `drawing_or_unknown`（矢量扫描/整页 Form XObject），渲染成位图后仍可 OCR。

## 2. 技术选型对比

本机约束：Windows、Python 3.13.18、CPU 优先、离线优先、不引入系统级安装；表格与数字/金额是金融公告的关键识别对象。

| 维度 | RapidOCR（onnxruntime）**本方案主选** | PaddleOCR / PP-Structure | Tesseract + pytesseract | 商用云 OCR（对照） |
| --- | --- | --- | --- | --- |
| 中文识别 | PP-OCR 检测+方向分类+识别，中英混合；样本模型置信度均值 0.8685–0.8817（置信度≠人工准确率） | PP-OCRv5 系列，开源中文识别与版面能力强 | chi_sim 语言包；盖章、倾斜、小字、噪点下明显弱于前两者 | 通常识别率最高，但依赖联网与厂商服务 |
| 表格 / 数字金额 | 文本框坐标启发式重建表格；金额/百分比/裸数字规则抽取；无原生版面表格模型 | PP-Structure 表格线/单元格重建最强，适合财务报表 | 基本无表格结构能力；数字需后处理 | 表格 OCR 成熟，常返回结构化单元格 |
| 盖章扫描件 / 倾斜 / 噪点 | 内置方向分类；当前实现未做去斜/去噪预处理，重度倾斜或噪点需增强 | 检测与版面模型鲁棒性更好 | 依赖二值化、去噪、去斜等外部预处理 | 服务端预处理通常较完善 |
| 安装难度 / Py3.13 | 纯 pip；本机实测安装成功，无需系统二进制 | 依赖 paddlepaddle，体积大；Python 3.13 wheel 与 Windows 安装状态本机未验证 | pip 仅装 wrapper；**必须系统安装 Tesseract 二进制与 chi_sim 训练数据** | SDK 可 pip；另需 API Key、网络与商业授权 |
| 速度 / 资源 | CPU + onnxruntime；样本 200 DPI 约 7.5–8.6 秒/页（不含引擎初始化），内存中等 | Paddle 推理 heavier，CPU/GPU 均可 | 单页快，但识别质量短板抵消速度 | 速度受网络排队与限流影响 |
| 许可证 | 开源，Apache-2.0（以仓库 LICENSE 为准） | 开源，Apache-2.0（以仓库 LICENSE 为准） | Tesseract Apache-2.0；pytesseract wrapper 许可证见其仓库 LICENSE | 商业服务条款与数据授权 |

**结论**：默认落地 RapidOCR + onnxruntime（离线、pip-only、Python 3.13 实测可装可跑）；若后续审计报告/年报中的财务表格成为瓶颈，再引入 PaddleOCR PP-Structure 做版面与表格识别；Tesseract 仅作为 RapidOCR 不可用时的兜底；云 OCR 只作为精度对照，不进入默认离线管道。

### 2.1 官方来源 URL

- RapidOCR 主仓库：https://github.com/RapidAI/RapidOCR
- RapidOCR onnxruntime 1.x PyPI：https://pypi.org/project/rapidocr-onnxruntime/
- RapidOCR 2.x PyPI：https://pypi.org/project/rapidocr/
- ONNX Runtime 官网：https://onnxruntime.ai/ ；PyPI：https://pypi.org/project/onnxruntime/
- PaddleOCR 仓库：https://github.com/PaddlePaddle/PaddleOCR ；PyPI：https://pypi.org/project/paddleocr/ ；PP-Structure：https://github.com/PaddlePaddle/PaddleOCR/tree/main/ppstructure
- Tesseract 仓库：https://github.com/tesseract-ocr/tesseract ；训练数据：https://github.com/tesseract-ocr/tessdata
- pytesseract 仓库：https://github.com/madmaze/pytesseract ；PyPI：https://pypi.org/project/pytesseract/
- 百度智能云 OCR：https://cloud.baidu.com/doc/OCR/index.html
- 腾讯云 OCR：https://cloud.tencent.com/document/product/866
- 阿里云 OCR：https://help.aliyun.com/zh/ocr/
- PyMuPDF 文档：https://pymupdf.readthedocs.io/ ；仓库：https://github.com/pymupdf/PyMuPDF
- psutil（进程 RSS/CPU 采样）：https://pypi.org/project/psutil/ ；仓库：https://github.com/giampaolo/psutil

## 3. 结构化输出 schema

形式化定义见 `schema/ocr_result.schema.json`（JSON Schema 2020-12）。顶层结构：

- `document`：文档级元数据与关联键
  - `doc_id`：PDF 文件 stem，与既有 `pdf_manifest.jsonl`、公告清单 CSV 关联；
  - `announcement_id`：公告ID；`sha256`：清单 CSV 完整性哈希；
  - `announce_date`：防前视可见性日期；`title / gist / url`：清单元数据；
  - `source_file / source_path`：只读溯源路径；`page_count / detected_as / image_evidence`。
- `ocr`：引擎、版本、运行状态、耗时、置信度统计、区块/字符/表格/金额/数字计数与警告。
- `pages[]`：逐页
  - `blocks[]`：文本框 + `bbox` + `confidence` + `reading_order` + `block_type`；
  - `tables[]`：坐标启发式重建的行/列/单元格，标注 `reconstruction=ocr_box_heuristic`；
  - `amounts[]`：带币种或单位的金额/百分比，含原始串、归一化数值、单位、上下文、框；
  - `numeric_tokens[]`：裸数字与百分比（财务报表单元格数字，避免被金额规则漏掉）；
  - `page_text`：按阅读顺序拼接的整页文本。
- `tables / amounts / numeric_tokens`：文档级扁平汇总，便于下游检索与复核。
- `full_text`：分页文本拼接；`manifest_patch`：可回写既有清单的状态补丁（状态、引擎、置信度、OCR 文本/JSON 路径）。

### 3.1 与既有元数据的关联键

1. `doc_id = PDF 文件 stem`，对齐 `clean_pdf._load_announcement_index` 与既有 manifest；
2. `announcement_id` 来自公告清单 CSV `公告ID`；
3. `sha256` 来自 CSV `sha256`，用于校验 OCR 底本未被替换；
4. `announce_date` 沿用既有防前视字段，不重新推断日期。

## 4. 与现有 pipeline 的接入

### 4.1 复用与职责边界

| 既有文件 | 复用方式 | OCR 侧新增职责 |
| --- | --- | --- |
| `pipeline/paths.py` | 复用 `Paths.raw_root / out_root / out_dir`，保持公司目录同构 | 新增派生目录 `processed/ocr/<slug>/`（OCR 侧车）与 `processed/ocr_status/<slug>/`（状态修正清单），不覆盖 `processed/pdf/` |
| `pipeline/io_utils.py` | 复用 CSV/JSONL 读写、日期规范化、空值约定 | 不另造日期/数值规范；OCR 缺失统一为 `null` |
| `pipeline/pdf_utils.py` | 文本型 PDF 继续复用 `extract_pages / chunk_text / split_sections` | OCR 只负责“渲染位图 → OCR → 结构化”；OCR 文本进入管道后再用既有 `chunk_text` 分块 |
| `pipeline/clean_pdf.py` | 文本型公告路径不变 | 公告循环改为调用 `src/pipeline_hook.py::process_announcement` 做文本/图像分流；图像型默认不产证据 chunk，OCR 侧车落地后再由证据规则判定 |
| `pipeline/data_quality.py` | 资产盘点口径不变 | 后续可把 OCR 状态、OCR 字符数纳入质量报告；当前 OCR 状态独立落在 `processed/ocr_status/` |

### 4.2 文本型 / 图像型分流逻辑

- `src/detect.py::classify_pdf`：逐页统计 `get_text()` 字符数与内嵌图片数；
  - `text`：存在可抽取文本；
  - `image_only`：全文 0 文本字符（含内嵌图缺失的矢量扫描页）；
  - `mixed`：部分页有文本、部分页为图片，后续可逐页分流；
- `src/pipeline_hook.py::process_announcement`：与 `clean_pdf._process_announcement` 同为 `(chunks, manifest)` 契约；文本型委托既有逻辑，图像型登记 OCR 状态并可选现场 OCR，OCR 失败不阻断文本型 PDF 步骤。

### 4.3 parse_status 修正与空 TXT 处理

新增状态（只作用于派生清单，不改原始文件）：

| 状态 | 含义 |
| --- | --- |
| `needs_ocr` | 无文本层且曾被误标 `parsed`、TXT 为空；优先 OCR |
| `image_only` | 无文本层，OCR 待处理；多为原 `metadata_only` |
| `ocr_parsed` | OCR 成功并产出可用文本 |
| `ocr_failed` | OCR 尝试失败或无可信文本 |
| `ocr_skipped` | 明确不 OCR，仅保留清单元数据 |

修正流程（默认 dry-run，先预览后执行）：

1. `python -m ocr_image_pdf.src.detect` 生成检测清单；
2. `python -m ocr_image_pdf.src.reconcile`（默认 dry-run）在 `outputs/reconcile_preview/` 预览修正清单与状态映射；
3. 确认后 `python -m ocr_image_pdf.src.reconcile --apply`，写入 `processed/ocr_status/<slug>/pdf_manifest.jsonl` 与 `status_map.jsonl`；**不覆盖** `processed/pdf/` 既有 manifest。本次交付已执行 `--apply`：13 个误标 `parsed` 的空 TXT 文档为 `needs_ocr`，22 个原 `metadata_only` 文档为 `image_only`，13 个空 TXT 全部保留未删。

**13 个空 TXT 的处理**：原 TXT 保留不删、不改；OCR 成功后正文写入 `processed/ocr/<slug>/docs/<doc_id>.ocr.txt`，结构化结果写入 `processed/ocr/<slug>/ocr/<doc_id>.json`；修正清单用 `ocr_txt_path / ocr_json_path` 指向侧车，而不是覆盖空 TXT。OCR 文本进入证据包前建议设置置信度门控（如均值 ≥ 0.70、最低 ≥ 0.50，阈值可配置），门控与 `is_evidence` 仍由既有公告证据规则决定。

## 5. 可运行代码与命令

目录：`ocr_image_pdf/`

```
ocr_image_pdf/
├── requirements.txt
├── schema/ocr_result.schema.json
├── docs/PLAN.md                      # 本方案
├── src/
│   ├── common.py                    # 路径、状态常量、清单索引、I/O
│   ├── detect.py                     # 文本/图像/混合版式检测，生成 inventory
│   ├── ocr_engine.py                 # RapidOCR 后端抽象与结果归一化
│   ├── structure.py                  # 阅读顺序、表格启发式、金额/数字抽取、置信度
│   ├── ocr_pipeline.py              # 渲染页面 -> OCR -> 结构化 JSON
│   ├── pipeline_hook.py             # 接入既有 clean_pdf 的分流钩子
│   ├── run_single.py                # 单文件 OCR（支持起始页/页数/DPI）
│   ├── run_batch.py                 # 批量 OCR；默认 dry-run 只出计划
│   ├── run_parallel.py              # 多进程页组并行 OCR 与文档级合并
│   ├── qa_parallel.py               # 并行产物 schema 自检、质量抽查与报告落地
│   ├── reconcile.py                 # 状态修正；默认 dry-run，--apply 才写派生清单
│   └── verify_samples.py            # 样例 schema 自检与指标汇总
├── tests/test_ocr_modules.py         # 无 OCR 引擎依赖的单元测试
└── outputs/                         # 检测清单、批量计划、样例 JSON/TXT、验证汇总
```

常用命令（项目根目录执行）：

```powershell
# 0) 安装依赖（必须用当前运行解释器的 python -m pip，避免 pip 指向另一个 Python）
python -m pip install -r ocr_image_pdf/requirements.txt

# 1) 检测无文本层 PDF（只读原始数据）
python -m ocr_image_pdf.src.detect

# 2) 状态修正预览（dry-run，不写 processed/）
python -m ocr_image_pdf.src.reconcile

# 3) 批量 OCR 计划预览
python -m ocr_image_pdf.src.run_batch --dry-run

# 4) 单文件试跑（小页数）
python -m ocr_image_pdf.src.run_single --company-code 600519 --doc-id 1223934492 --max-pages 1

# 5) 批量 OCR（先小批量验证，再全量；结果写 processed/ocr/<slug>/）
python -m ocr_image_pdf.src.run_batch --max-docs 3 --max-pages 2

# 5b) 全量并行 OCR：12 worker、10 页/组、200 DPI；默认断点续跑，--force 覆盖成功产物
python -m ocr_image_pdf.src.run_parallel --workers 12 --group-size 10 --dpi 200
python -m ocr_image_pdf.src.qa_parallel

# 6) 确认 OCR 结果后再写状态修正清单
python -m ocr_image_pdf.src.reconcile --apply

# 7) 单元测试与样例自检
python ocr_image_pdf/tests/test_ocr_modules.py
python -m ocr_image_pdf.src.verify_samples
```

## 6. 真实样本验证结果

验证汇总：`outputs/verification_summary.json`；样例 JSON/TXT：`outputs/sample_ocr/`。3 个真实扫描公告均跑通“渲染页面 → RapidOCR → 结构化 JSON”，schema 必填字段自检 0 错误。

| doc_id | 公司 | 文档 | OCR 页 | 耗时(s) | 置信度均值/最低 | 区块 | 字符 | 表格 | 金额 | 数字 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1223934492 | 600519 | 差异化权益分派法律意见书 | 1/5 | 7.451 | 0.8817 / 0.7718 | 38 | 937 | 0 | 0 | 19 |
| 1222806987 | 300750 | 2024 年度内部控制审计报告 | 2/8 | 7.738 | 0.8685 / 0.6017 | 35 | 687 | 0 | 0 | 11 |
| 1225373020 | 300750 | 主体长期信用评级报告 | 2/25 | 17.263 | 0.8763 / 0.5811 | 78 | 2167 | 6 | 8 | 15 |

识别样例（1223934492 首页节选）：

> 北京市金杜律师事务所 / 关于贵州茅台酒股份有限公司 / 差异化权益分派事项的法律意见书 / 致：贵州茅台酒股份有限公司 / 根据《中华人民共和国公司法》…

金额/数字样例（1225373020 第 3–4 页）：识别到 `45.64亿元`、`895.27亿元`、`1332.20亿元`、`3655亿元`、`28.86%`、`13.35%`、`20.70%` 等；金额归一化按“万/亿”折算到元，百分比保留为 `percent`。

### 6.1 识别效果与诚实边界

- 模型置信度为 OCR 模型自评分，未做人工底本的 CER/WER 评测；金额与数字未逐项对照审计报表复核。
- 表格为文本框坐标启发式重建：评级报告页识别出 6 个行组，但多为“标签—值”两列对，不等同于财务报表的规范网格；合并单元格、无线条财务表、跨列对齐仍可能错位。正式财务表格建议接 PP-Structure。
- 当前未实现去倾斜、二值化去噪、印章滤除；重度倾斜或低噪点扫描件可能需要预处理增强。
- 金额规则偏保守：无币种/单位的报表单元格数字进入 `numeric_tokens`，不进入 `amounts`，避免把年份、页码、比率误判为金额。
- 35 个文档未在本机全量 OCR（CPU 时间与页数较大，含 123/163 页审计报告与年报）；批量计划已生成，`run_batch` 可按 `--max-docs / --max-pages` 分批落地。

## 7. 已知缺口与后续建议

1. **表格精度**：财务报表优先评估 PaddleOCR PP-Structure；输出列/单元格可与本方案 `tables[]` 结构对齐。
2. **预处理**：按需加入灰度、自适应二值化、Hough/轮廓去斜、印章红色通道抑制；预处理结果不回写原始 PDF。
3. **置信度门控与复核**：低置信度 block/页面进入人工复核队列；金额与报表科目建议二次规则或 LLM 复核，但证据隔离规则不变。
4. **质量报告衔接**：把 `ocr_parsed / ocr_failed / needs_ocr`、OCR 字符数、平均置信度补入 `processed/quality/` 数据质量报告。
5. **全量 OCR 排期**：长文档（123 页审计报告、163 页港股年报）建议分页缓存、失败重试与断点续跑；当前批量脚本已按文档落盘，可扩展为页级缓存。
