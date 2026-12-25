#!/usr/bin/env python3
"""عميل NVIDIA API (chat/completions) مع إعادة المحاولة والمهلات.

الاستخدام:
    from nvidia_api import chat
    res = chat(model, messages, max_tokens=4096, temperature=0.0)
    res["content"], res["reasoning"], res["usage"], res["elapsed"]
"""
from __future__ import annotations

import base64
import io
import json
import os
import random
import time
from pathlib import Path
from typing import Any

import requests

API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODELS_URL = "https://integrate.api.nvidia.com/v1/models"

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class NvidiaError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, body: Any = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.body = body
        self.retryable = retryable


def api_key() -> str:
    key = os.environ.get("NVIDIA_API_KEY")
    if not key:
        raise RuntimeError("NVIDIA_API_KEY غير مضبوط في البيئة")
    return key


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key()}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def list_models(timeout: int = 30) -> list[dict]:
    r = requests.get(MODELS_URL, headers=_headers(), timeout=timeout)
    r.raise_for_status()
    return r.json().get("data", [])


def image_data_url(path: str | Path, max_side: int | None = None, quality: int = 88, grayscale: bool = False) -> str:
    """تحويل صورة إلى data URL. إن مُرّر max_side يُصغّر الصورة مع الحفاظ على النسبة."""
    from PIL import Image

    p = Path(path)
    suffix = p.suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    if max_side is None and not grayscale:
        data = p.read_bytes()
    else:
        im = Image.open(p)
        if grayscale:
            im = im.convert("L")
        else:
            im = im.convert("RGB")
        if max_side and max(im.size) > max_side:
            im.thumbnail((max_side, max_side), Image.LANCZOS)
        buf = io.BytesIO()
        if suffix == ".png" and not grayscale:
            im.save(buf, "PNG", optimize=True)
            mime = "image/png"
        else:
            im.save(buf, "JPEG", quality=quality, optimize=True)
            mime = "image/jpeg"
        data = buf.getvalue()
    return f"data:{mime};base64," + base64.b64encode(data).decode()


def build_messages(prompt: str, images: list[str | Path] | None = None, image_kwargs: dict | None = None) -> list[dict]:
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for img in images or []:
        content.append({"type": "image_url", "image_url": {"url": image_data_url(img, **(image_kwargs or {}))}})
    return [{"role": "user", "content": content}]


def chat(
    model: str,
    messages: list[dict],
    *,
    max_tokens: int = 4096,
    temperature: float = 0.0,
    top_p: float | None = None,
    timeout: tuple[int, int] = (15, 240),
    max_retries: int = 3,
    backoff: float = 4.0,
    extra: dict | None = None,
) -> dict:
    """استدعاء chat/completions مع إعادة المحاولة على الأخطاء العابرة.

    يعيد dict: content (نص), reasoning, usage, elapsed, model, raw.
    """
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if top_p is not None:
        payload["top_p"] = top_p
    if extra:
        payload.update(extra)

    last_err: NvidiaError | None = None
    for attempt in range(1, max_retries + 1):
        t0 = time.time()
        try:
            r = requests.post(API_URL, headers=_headers(), json=payload, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError) as e:
            elapsed = time.time() - t0
            last_err = NvidiaError(f"timeout/connection after {elapsed:.1f}s: {e}", retryable=True)
        else:
            elapsed = time.time() - t0
            if r.status_code == 200:
                data = r.json()
                try:
                    msg = data["choices"][0]["message"]
                except (KeyError, IndexError) as e:
                    raise NvidiaError(f"استجابة غير متوقعة: {str(data)[:500]}", status=200, body=data) from e
                content = msg.get("content") or ""
                if isinstance(content, list):
                    content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
                return {
                    "model": model,
                    "content": content,
                    "reasoning": msg.get("reasoning_content") or msg.get("reasoning") or "",
                    "usage": data.get("usage", {}),
                    "elapsed": round(elapsed, 2),
                    "finish_reason": data["choices"][0].get("finish_reason"),
                    "raw": data,
                }
            body: Any
            try:
                body = r.json()
            except ValueError:
                body = r.text[:1000]
            err_msg = ""
            if isinstance(body, dict):
                err = body.get("error", body)
                if isinstance(err, dict):
                    err_msg = err.get("message") or err.get("detail") or json.dumps(err, ensure_ascii=False)
                else:
                    err_msg = str(err)
            else:
                err_msg = str(body)
            retryable = r.status_code in RETRYABLE_STATUS
            last_err = NvidiaError(f"HTTP {r.status_code}: {err_msg}", status=r.status_code, body=body, retryable=retryable)
            if not retryable:
                raise last_err
        if attempt < max_retries:
            delay = backoff * (2 ** (attempt - 1)) + random.uniform(0, 1.5)
            retry_after = None
            try:
                retry_after = float(r.headers.get("Retry-After", ""))
            except Exception:
                pass
            if retry_after:
                delay = max(delay, min(retry_after, 90))
            time.sleep(delay)
    assert last_err is not None
    raise last_err
