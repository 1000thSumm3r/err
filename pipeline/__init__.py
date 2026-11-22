"""数据清洗与特征构建层（pipeline）。

只读原始数据，产出统一 schema 的干净数据到 processed/：
    paths      原始/输出根、公司目录发现
    io_utils   通用读写、日期/数值/比例规范化
    meta       元数据列剥离与溯源字段提取
    windows    时间窗配置与窗口统计
    clean_*    各数据域清洗
    run_pipeline  编排入口
"""

from .paths import Paths  # noqa: F401
