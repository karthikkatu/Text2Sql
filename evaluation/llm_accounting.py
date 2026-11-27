"""Count LLM calls and tokens per question, and cache every call on disk.

``install()`` wraps the single provider entry point every query-time agent
uses (``api.agents.utils.completion``). The wrapper:

* returns a cached response when the same (model, messages, decoding args)
  was seen before; the key is the SHA-256 of that request (proposal §4.2);
* records call count, prompt/completion tokens and provider seconds into the
  ``Usage`` object bound to the current context, so concurrent questions are
  accounted separately (``asyncio.to_thread`` copies the context into the
  worker thread, so pipeline agents running off-loop are counted too).
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import threading
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from evaluation.spider import EVAL_DIR

CACHE_DIR = EVAL_DIR / "cache" / "llm"

_current: contextvars.ContextVar["Usage | None"] = contextvars.ContextVar("usage", default=None)
_installed = False  # pylint: disable=invalid-name


@dataclass
class Usage:
    calls: int = 0
    cached_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    llm_seconds: float = 0.0
    labels: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, prompt: int, completion: int, seconds: float, cached: bool) -> None:
        with self._lock:
            self.calls += 1
            self.cached_calls += int(cached)
            self.prompt_tokens += prompt
            self.completion_tokens += completion
            self.llm_seconds += seconds

    def as_dict(self) -> dict[str, Any]:
        return {
            "llm_calls": self.calls,
            "cached_calls": self.cached_calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "llm_seconds": round(self.llm_seconds, 3),
        }


def bind(usage: Usage) -> contextvars.Token:
    return _current.set(usage)


def unbind(token: contextvars.Token) -> None:
    _current.reset(token)


def _cache_key(kwargs: dict[str, Any]) -> str:
    keep = {k: v for k, v in kwargs.items() if k not in ("timeout", "max_retries", "num_retries", "api_key")}
    rf = keep.get("response_format")
    if isinstance(rf, type):  # pydantic model class
        keep["response_format"] = f"{rf.__module__}.{rf.__qualname__}"
    blob = json.dumps(keep, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def _response(content: str) -> SimpleNamespace:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def install(use_cache: bool = True) -> None:
    """Wrap ``api.agents.utils.completion``. Idempotent."""
    global _installed  # pylint: disable=global-statement
    if _installed:
        return
    import api.core  # noqa: F401  pylint: disable=import-outside-toplevel,unused-import
    from api.agents import utils as agent_utils  # pylint: disable=import-outside-toplevel

    real = agent_utils.completion
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    def wrapped(**kwargs):
        usage = _current.get()
        key = _cache_key(kwargs)
        path = CACHE_DIR / f"{key}.json"
        if use_cache and path.exists():
            entry = json.loads(path.read_text())
            if usage is not None:
                usage.add(entry["prompt_tokens"], entry["completion_tokens"], entry["seconds"], cached=True)
            return _response(entry["content"])

        started = time.monotonic()
        result = real(**kwargs)
        seconds = time.monotonic() - started
        content = result.choices[0].message.content or ""
        u = getattr(result, "usage", None)
        prompt = int(getattr(u, "prompt_tokens", 0) or 0)
        completion = int(getattr(u, "completion_tokens", 0) or 0)
        if usage is not None:
            usage.add(prompt, completion, seconds, cached=False)
        if use_cache:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({
                "model": kwargs.get("model"), "content": content, "prompt_tokens": prompt,
                "completion_tokens": completion, "seconds": round(seconds, 3),
            }))
            tmp.replace(path)
        return result

    agent_utils.completion = wrapped
    _installed = True
