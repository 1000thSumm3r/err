# 扫描图像型 PDF 的 OCR 工作

## 方法

- 引擎：RapidOCR（ONNX Runtime，本地离线）
- 并行：多进程 12 worker，单线程会话，DPI 200，长文档按页分组
- 对象：35 个无文本层扫描 PDF，共 976 页，拆为 115 个页组
- 结果：35/35 成功，墙钟约 88.9 分钟

## 产物

- 结构化结果 JSON：35 个
- OCR 纯文本 TXT：35 个
- 清单 ocr_manifest.jsonl：4 个
- 检验产物：抽查 QA、跑批报告、复核汇总
- 工程代码：源码、JSON Schema、测试、依赖
- 日志：跑批日志、安装日志
- 产出总量：738,757 字、51,123 个文本块、3,139 个表格行组、2,103 个金额、27,576 个数字 token

公司分布：

| 公司 slug | JSON | TXT |
|---|---|---|
| 300750_宁德时代 | 26 | 26 |
| 600309_万华化学 | 2 | 2 |
| 600519_贵州茅台 | 3 | 3 |
| 688981_中芯国际 | 4 | 4 |
| 合计 | 35 | 35 |

## 目录

```
ocr_delivery/
├── 01_final/                              最终产物
│   └── <公司slug>/
│       ├── json/                          结构化 JSON
│       ├── text/                          OCR 纯文本
│       └── ocr_manifest.jsonl             清单
├── 02_qa/                                 检验产物
│   ├── qa/                                抽查 QA
│   ├── parallel_ocr_report.md/.json       跑批报告
│   └── verification_summary.json          复核汇总
├── 03_code/                               工程代码
│   ├── src/                               源码
│   ├── schema/                            JSON Schema
│   ├── tests/                             测试
│   ├── docs/                              方案与环境文档
│   └── requirements.txt                   依赖
└── 04_intermediate/                       中间产物
    └── logs/                              日志
```
