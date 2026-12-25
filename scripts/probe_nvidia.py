#!/usr/bin/env python3
"""فحص جاهزية NVIDIA Free Endpoint لطلبات الصور، دون تغيير أي حالة في المشروع.

- يرسل صورة صغيرة مولّدة إلى النماذج المحددة عبر integrate.api.nvidia.com.
- عند النجاح: exit 0 (ومعه خيار تشغيل benchmark تلقائيًا على صفحة العينة).
- عند استمرار 503: مع --loop يعيد الفحص كل --interval ثانية حتى --max-minutes.

أمثلة:
    python scripts/probe_nvidia.py --once
    python scripts/probe_nvidia.py --loop --interval 180 --max-minutes 600 --benchmark-on-recovery
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
DEFAULT_MODELS = (
    "qwen/qwen4-35b-a3b,"
    "nvidia/nemotron-3.5-super-vl-120b-a12b,"
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning,"
    "thinkingmachines/inkling-2-mini"
)


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_probe_image(path: Path | None) -> str:
    """يعيد data URL لصورة الفحص (تُنشأ إن لم تُمرّر صورة)."""
    if path is not None:
        b = path.read_bytes()
        mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        return f"data:{mime};base64," + base64.b64encode(b).decode()
    im = Image.new("RGB", (320, 100), "white")
    d = ImageDraw.Draw(im)
    d.text((16, 38), "NVIDIA PROBE 123", fill="black")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def probe_model(model: str, image_url: str, api_key: str, timeout: int) -> dict:
    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": "What is the text shown in this image? Reply with the text only."},
                {"type": "image_url", "image_url": {"url": image_url}},
            ],
        }],
        "max_tokens": 40,
        "temperature": 0.0,
    }
    t0 = time.time()
    try:
        r = requests.post(
            API_URL,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=(10, timeout),
        )
    except Exception as e:  # noqa: BLE001
        return {"model": model, "ok": False, "elapsed": round(time.time() - t0, 2), "kind": "timeout", "error": str(e)[:300]}
    elapsed = round(time.time() - t0, 2)
    if r.status_code == 200:
        try:
            data = r.json()
            msg = data["choices"][0]["message"]
            content = msg.get("content") or ""
            reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
            usage = data.get("usage", {})
            ok = bool((content or reasoning).strip())
            return {"model": model, "ok": ok, "elapsed": elapsed, "status": 200,
                    "content": content[:200], "usage": usage}
        except Exception as e:  # noqa: BLE001
            return {"model": model, "ok": False, "elapsed": elapsed, "status": 200, "kind": "parse", "error": str(e)[:300]}
    try:
        body = r.json()
        err = body.get("error", body)
        msg = err.get("message") if isinstance(err, dict) else str(err)
    except Exception:  # noqa: BLE001
        msg = r.text[:300]
    kind = "safety_503" if r.status_code == 503 and "safety" in str(msg).lower() else f"http_{r.status_code}"
    return {"model": model, "ok": False, "elapsed": elapsed, "status": r.status_code, "kind": kind, "error": str(msg)[:300]}


def run_round(models: list[str], image_url: str, api_key: str, timeout: int) -> tuple[bool, list[dict]]:
    results = []
    for m in models:
        res = probe_model(m, image_url, api_key, timeout)
        results.append(res)
        line = {k: res.get(k) for k in ("model", "ok", "status", "elapsed", "kind", "error", "content") if k in res}
        print(f"[{now()}] {json.dumps(line, ensure_ascii=False)}", flush=True)
    return any(r.get("ok") for r in results), results


def append_log(log_path: Path, record: dict) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def run_benchmark(models: list[str], timeout: int) -> int:
    cmd = [
        sys.executable, "-u", str(ROOT / "scripts" / "benchmark.py"),
        "--models", ",".join(models),
        "--prompt", "poem",
        "--run-tag", "sample101_recovery",
        "--workers", "2",
        "--read-timeout", str(max(120, timeout)),
        "--retries", "1",
    ]
    print(f"[{now()}] [benchmark] {' '.join(cmd)}", flush=True)
    return subprocess.run(cmd, cwd=str(ROOT)).returncode


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default=DEFAULT_MODELS)
    ap.add_argument("--image", help="صورة فحص بدل الصورة المولّدة")
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--interval", type=int, default=180)
    ap.add_argument("--max-minutes", type=float, default=600)
    ap.add_argument("--benchmark-on-recovery", action="store_true")
    ap.add_argument("--log", default=str(ROOT / "benchmark" / "probe.log"))
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()

    api_key = os.environ.get("NVIDIA_API_KEY", "")
    if not api_key:
        print("NVIDIA_API_KEY غير مضبوط", file=sys.stderr)
        sys.exit(2)
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    image_url = make_probe_image(Path(args.image) if args.image else None)
    log_path = Path(args.log)
    started = time.time()
    round_no = 0
    while True:
        round_no += 1
        ok, results = run_round(models, image_url, api_key, args.timeout)
        append_log(log_path, {"at": now(), "round": round_no, "any_ok": ok, "results": results})
        if ok:
            print(f"[{now()}] NVIDIA image endpoint is UP (round {round_no})", flush=True)
            if args.benchmark_on_recovery:
                ok_models = [r["model"] for r in results if r.get("ok")]
                # أضف بقية النماذج المرشحة للقياس إن أمكن
                extra = [m for m in models if m not in ok_models]
                sys.exit(run_benchmark(ok_models + extra, args.timeout))
            sys.exit(0)
        if args.once or not args.loop:
            print(f"[{now()}] NVIDIA image endpoint still DOWN", flush=True)
            sys.exit(3)
        elapsed = time.time() - started
        if elapsed >= args.max_minutes * 60:
            print(f"[{now()}] probe timeout after {args.max_minutes} minutes; still DOWN", flush=True)
            sys.exit(4)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
