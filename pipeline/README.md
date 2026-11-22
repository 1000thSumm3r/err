# 数据清洗管道（pipeline）

只读原始数据，产出统一 schema 的干净数据到 `processed/`；不修改、不移动任何原始文件。

## 目录层级与职责

```
pipeline/
├── paths.py            # 原始根/输出根、公司目录发现（环境变量可覆盖）
├── io_utils.py         # CSV/JSONL 读写、多格式日期统一、数值/比例规范化
├── meta.py             # 各表元数据列边界与剥离、溯源字段提取
├── windows.py          # 时间窗（1/3/6月、1/3/5年、上市以来）与窗口统计
├── pdf_utils.py        # PDF 基础设施：PyMuPDF 文本/表格提取、章节识别、分块
├── clean_price.py      # 行情：前复权/不复权日线、复权因子、停牌
├── clean_valuation.py  # 估值日频 PE/PB/PS、市值、股息率
├── clean_financial.py  # 财务三表：宽表转长表、聚合全部报告期
├── clean_corporate.py  # 基本面：主营构成/分红/股本/十大股东
├── clean_events.py     # 公告清单、新闻元数据
├── clean_macro.py      # 宏观五指标（保留防前视可见性标记）
├── clean_industry.py   # 申万行业与可比公司
├── clean_benchmark.py  # 沪深300 大盘基准
├── clean_text.py       # MD&A 文本规范化（不做语义解析）
├── clean_pdf.py        # 财报/公告/研报三类 PDF 差异化清洗
├── data_quality.py     # 字段画像、资产盘点、异常检测、缺失源登记
└── run_pipeline.py     # 编排入口（dry-run / 步骤 / 公司筛选）
```

## 数据流

```
原始 CSV / TXT（utf-8-sig / utf-8）
   │  读：paths + io_utils
   ├─ 剥离元数据列（meta），保留来源/公告日/URL/可见性
   ├─ 日期统一 ISO、数值转 float、比例统一小数
   └─ 写出 processed/<domain>/[<公司slug>/]

原始 PDF（数字原生文本型，无需 OCR）
   │  读：pdf_utils（pymupdf）
   ├─ 原始财报：按“第X节”章节切分，取附注/会计政策/风险/重要事项
   ├─ 原始公告：高价值事件类型才解析正文，其余以清单“要点”为准
   └─ 券商研报：提取章节骨架，隔离为非证据写作模板
```

## 产物结构（运行后生成）

```
processed/
├── price/<公司>/daily_qfq.csv, daily_raw.csv, adjust_factor.csv, suspension.csv
├── valuation/<公司>/valuation_daily.csv
├── financial/<公司>/income_statement.csv, balance_sheet.csv,
│                cashflow.csv, financial_long.csv
├── corporate/<公司>/composition.csv, dividend.csv, share_change.csv, top_holders.csv
├── events/<公司>/announcements.csv, news.csv
├── text/<公司>/mda_<year>.txt, mda_index.jsonl
├── pdf/<公司>/docs/*.txt, pdf_chunk_index.jsonl, pdf_manifest.jsonl        # 事实证据
├── pdf_template/<公司>/docs/*.txt, report_outline.jsonl,
│                    template_chunk_index.jsonl, template_manifest.jsonl   # 非证据模板
├── macro/GDP.csv, CPI.csv, M2.csv, PMI.csv, 社融.csv
├── industry/<申万各表>.csv
├── benchmark/csi300_daily.csv
└── quality/field_profile.jsonl, file_coverage.csv, asset_inventory.jsonl,
              anomalies.jsonl, missing_sources.jsonl, data_quality_report.md
```

## 关键约定

* 结构化数据纯标准库（csv/json/pathlib/datetime/re/statistics），无 pandas；PDF 层仅依赖 PyMuPDF（`pip install pymupdf`），缺失时该步骤延迟报错，不影响其余步骤。

* 日期统一 `YYYY-MM-DD`；比例统一为小数（如十大股东 54.5% → 0.545）。

* 财务保留 `announce_date`、宏观保留 `visible_before_cutoff`，PDF 每个 chunk 带 `announce_date`，共同用于防前视偏差；财报披露日缺失时保守回退到报告期末。

* 券商研报全部 chunk 标记 `is_evidence=False`、`usage=writing_template_only`，与事实证据物理隔离，防止锚定与抄袭。

* 缺失即空（None），不造数、不补全；物理上不存在的数据域在 `quality/missing_sources.jsonl` 登记。

## 运行方式

```
python -m pipeline.run_pipeline --dry-run                # 预览计划
python -m pipeline.run_pipeline                         # 执行全部
python -m pipeline.run_pipeline --steps price,financial # 选步骤
python -m pipeline.run_pipeline --steps pdf --companies 600519  # 单公司跑 PDF
python -m pipeline.run_pipeline --steps quality         # 只做质量校验
```
