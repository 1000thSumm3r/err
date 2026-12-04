# 环境与安装记录（2026-12-03，Windows 本机）

## 运行解释器

- 执行脚本的 Python：`C:\Users\Nagis\AppData\Local\Doubao\User Data\sandbox_runtime\bases\fa694f517e5995233c80a9a8db5212c2\python\python.exe`
- 版本：Python 3.13.18
- 注意：本机存在另一个 `pip`（指向 `C:\Users\Nagis\AppData\Local\Programs\Python\Python313`）。为保证安装到“实际运行脚本的解释器”，依赖必须用 `python -m pip install ...`，不要直接用 `pip install ...`。

## 实测安装结果

| 包 | 运行解释器实测版本 | 安装结果 | 说明 |
| --- | --- | --- | --- |
| pymupdf | 2.1 | 已存在/可用 | PDF 打开、文本层检测、页面渲染 |
| numpy | 2.5.5 | 已存在/可用 | 位图数组 |
| pillow | 13.0.0 | rapidocr 依赖安装 | 位图转换 |
| onnxruntime | 1.32.0 | 已存在/可用 | 离线 OCR 推理运行时 |
| rapidocr-onnxruntime | 1.2.3 | **安装成功** | RapidOCR 1.x，模型随包离线加载，未联网下载模型 |
| opencv-python | 5.1.0.95 | rapidocr 依赖安装 | RapidOCR 图像处理依赖 |
| shapely | 2.2.0 | rapidocr 依赖安装 | 框/多边形几何 |
| pyclipper | 1.4.0 | rapidocr 依赖安装 | 多边形裁剪 |
| PyYAML | 6.0.3 | rapidocr 依赖安装 | RapidOCR 配置 |
| six | 1.17.0 | rapidocr 依赖安装 | 兼容依赖 |
| psutil | 7.2.2 | 已存在/可用 | worker 进程 RSS 与 CPU 采样、内存峰值监控 |

安装日志：`outputs/pip_install_rapidocr_sandbox.log`（运行解释器）；`outputs/pip_install_rapidocr.log` 为误指向另一 Python 的首次记录，仅留档，不作为实际运行环境依据。

## 未安装的备选方案与缺口

- **PaddleOCR / PP-Structure**：本机未安装。原因：依赖 `paddlepaddle`，体积与安装链较重；Python 3.13 / Windows wheel 兼容性未在本次环境验证。若财务表格重建成为瓶颈，再按 `docs/PLAN.md` 第 2、7 节评估引入。
- **Tesseract + pytesseract**：本机未安装，且需要系统级 Tesseract 二进制与 `chi_sim` 训练数据；未把它作为默认路径。
- **商用云 OCR**：未安装 SDK、未配置 API Key；本方案默认离线，不向外部发送扫描页。

## 验证状态

- 单元测试：9 项通过（`tests/test_ocr_modules.py`）。
- 真实样本：3 个扫描公告 OCR 成功，schema 必填字段 0 错误；指标见 `outputs/verification_summary.json` 与 `docs/PLAN.md` 第 6 节。
- 全量并行跑批：35 份 / 976 页全部 `ocr_parsed`，115 个页组；报告见 `outputs/parallel_ocr_report.json` 与 `outputs/parallel_ocr_report.md`。并行驱动为 `src/run_parallel.py`，QA 与报告落地为 `src/qa_parallel.py`；worker 内 onnxruntime `SessionOptions` 固定 `intra_op_num_threads=1`、`inter_op_num_threads=1`，并关闭 OpenCV 线程池。
