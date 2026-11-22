"""DeepSeek 真实调用入口：全量 LLM pipeline + 产物导出 + 重建可视化。

环境变量（PowerShell 启动前设置）：
    ARGMIN_LLM_BASE_URL=https://api.deepseek.com/v1
    ARGMIN_LLM_API_KEY=***
    ARGMIN_LLM_MODEL=deepseek-chat
LLM 响应按请求哈希自动缓存到 outputs/llm_cache，重复运行不重复计费。
"""

from experiments.export_artifacts import export_all
from experiments.llm_pipeline import build_all_llm_snapshots
from visualization.build_llm_html import build as build_html


def main() -> None:
    snaps = build_all_llm_snapshots()
    for code, s in snaps.items():
        backend_count: dict[str, int] = {}
        for c in s["claims"]:
            backend_count[c["backend"]] = backend_count.get(c["backend"], 0) + 1
        print(f"{code} claims={len(s['claims'])} backends={backend_count} "
              f"attacks={len(s['attacks'])} conv={s['iteration']['converged_round']}",
              flush=True)
    out = export_all(snaps)
    print("exported:", out, flush=True)
    build_html()
    print("DONE", flush=True)


if __name__ == "__main__":
    main()

