"""LLM 客户端：仅用标准库实现 OpenAI 兼容 Chat Completions。

设计原则
    * 与业务解耦：本文件只负责"发消息 -> 拿文本/JSON"，不感知论断、角色、公式。
    * 三种运行模式（环境变量 ARGMIN_LLM_MODE）：
        live    真实调用 /chat/completions，结果按请求哈希落盘缓存；
        replay  只读缓存，不发起任何网络请求，用于离线复现与审计；
        offline 不调用，直接抛 OfflineMode，由上层后端回退到规则实现并标注。
        auto（默认）：检测到 API key 或本地无鉴权服务则 live，否则 offline。
    * 结构化输出：优先请求 response_format=json_object；对不支持该字段的服务
      做容错，并在客户端侧从文本中稳健抽取 JSON（去 code fence、截取首尾花括号）。
    * 重试：429/5xx 与网络错误指数退避，上限 ARGMIN_LLM_MAX_RETRIES。

环境变量
    ARGMIN_LLM_BASE_URL   默认 https://api.openai.com/v1
                          （DeepSeek: https://api.deepseek.com/v1；
                           本地 vLLM/Ollama: http://127.0.0.1:8000/v1 等）
    ARGMIN_LLM_API_KEY    本地无鉴权服务可留空
    ARGMIN_LLM_MODEL      默认 gpt-4o-mini
    ARGMIN_LLM_TEMPERATURE 默认 0.2
    ARGMIN_LLM_TIMEOUT    默认 60（秒）
    ARGMIN_LLM_MAX_RETRIES 默认 4
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = PROJECT_ROOT / "outputs" / "llm_cache"


# ---------------------------------------------------------------- 异常

class LLMError(Exception):
    """LLM 相关错误基类。"""


class OfflineMode(LLMError):
    """offline 模式：不允许发起调用，上层应回退。"""


class ReplayMiss(LLMError):
    """replay 模式：缓存未命中。"""


class LLMCallError(LLMError):
    """远端调用失败（重试耗尽）。"""


class LLMJSONError(LLMError):
    """模型输出无法解析为 JSON。"""


# ---------------------------------------------------------------- JSON 抽取

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def extract_json(text: str):
    """从模型文本中稳健抽取 JSON 对象；失败抛 LLMJSONError。"""
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = _FENCE_RE.sub("", candidate).strip()
    start, end = candidate.find("{"), candidate.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = candidate[start:end + 1]
    try:
        return json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise LLMJSONError(f"无法解析 JSON: {exc}") from exc


# ---------------------------------------------------------------- 客户端

class LLMClient:
    """OpenAI 兼容客户端（urllib 实现，含缓存与三模式）。"""

    def __init__(self,
                 mode: str | None = None,
                 base_url: str | None = None,
                 api_key: str | None = None,
                 model: str | None = None,
                 temperature: float | None = None,
                 timeout: float | None = None,
                 max_retries: int | None = None,
                 cache_dir: Path | None = None) -> None:
        self.base_url = (base_url or os.environ.get(
            "ARGMIN_LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.api_key = api_key if api_key is not None else os.environ.get(
            "ARGMIN_LLM_API_KEY", "")
        self.model = model or os.environ.get("ARGMIN_LLM_MODEL", "gpt-4o-mini")
        self.temperature = (temperature if temperature is not None
                            else float(os.environ.get("ARGMIN_LLM_TEMPERATURE", 0.2)))
        self.timeout = timeout or float(os.environ.get("ARGMIN_LLM_TIMEOUT", 60))
        self.max_retries = (max_retries if max_retries is not None
                            else int(os.environ.get("ARGMIN_LLM_MAX_RETRIES", 4)))
        self.cache_dir = cache_dir or CACHE_DIR
        self.mode = self._resolve_mode(mode)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_mode(self, mode: str | None) -> str:
        selected = (mode or os.environ.get("ARGMIN_LLM_MODE", "auto")).lower()
        if selected != "auto":
            return selected
        # auto：有 key，或指向本地无鉴权端点，视为 live；否则 offline。
        if self.api_key or "127.0.0.1" in self.base_url or "localhost" in self.base_url:
            return "live"
        return "offline"

    # ---- 缓存键 ----
    def _cache_path(self, messages, temperature, json_mode) -> Path:
        key_blob = json.dumps(
            {"model": self.model, "messages": messages,
             "temperature": temperature, "json_mode": json_mode},
            ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(key_blob.encode("utf-8")).hexdigest()[:20]
        return self.cache_dir / f"{digest}.json"

    # ---- 公开入口 ----
    def complete_text(self, messages, temperature: float | None = None) -> str:
        """返回助手消息文本（自动处理模式/缓存/重试）。"""
        temp = self.temperature if temperature is None else temperature
        cache = self._cache_path(messages, temp, False)

        if self.mode == "offline":
            raise OfflineMode("当前为 offline 模式，未配置 LLM")
        if cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))["content"]
        if self.mode == "replay":
            raise ReplayMiss(f"缓存未命中: {cache.name}")

        content = self._call_remote(messages, temp, json_mode=False)
        self._write_cache(cache, messages, temp, content)
        return content

    def complete_json(self, messages, temperature: float | None = None):
        """返回解析后的 JSON 对象（dict/list）。"""
        text = self.complete_text(messages, temperature)
        return extract_json(text)

    # ---- 远端调用 ----
    def _call_remote(self, messages, temperature, json_mode) -> str:
        url = f"{self.base_url}/chat/completions"
        body: dict[str, object] = {
            "model": self.model, "messages": messages,
            "temperature": temperature,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                return payload["choices"][0]["message"]["content"]
            except urllib.error.HTTPError as exc:
                last_error = exc
                retryable = exc.code == 429 or exc.code >= 500
                if not retryable or attempt == self.max_retries:
                    detail = exc.read().decode("utf-8", errors="replace")[:500]
                    raise LLMCallError(f"HTTP {exc.code}: {detail}") from exc
                self._backoff(attempt, exc.headers.get("Retry-After"))
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if attempt == self.max_retries:
                    raise LLMCallError(f"网络错误: {exc}") from exc
                self._backoff(attempt, None)
        raise LLMCallError(f"重试耗尽: {last_error}")

    @staticmethod
    def _backoff(attempt: int, retry_after: str | None) -> None:
        if retry_after:
            try:
                wait = float(retry_after)
            except ValueError:
                wait = 0.5 * (2 ** attempt)
        else:
            wait = 0.5 * (2 ** attempt)
        time.sleep(min(wait, 20.0))

    def _write_cache(self, path: Path, messages, temperature, content) -> None:
        record = {
            "model": self.model, "base_url": self.base_url,
            "temperature": temperature, "messages": messages,
            "content": content,
        }
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2),
                        encoding="utf-8")


_SINGLETON: LLMClient | None = None


def get_client() -> LLMClient:
    """进程级单例，便于缓存与连接复用。"""
    global _SINGLETON
    if _SINGLETON is None:
        _SINGLETON = LLMClient()
    return _SINGLETON
