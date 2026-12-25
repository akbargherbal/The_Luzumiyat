#!/usr/bin/env python3
"""اختبار النماذج على صفحة العينة ومقارنتها بالمرجع sample/ground_truth.json.

أمثلة:
    python scripts/benchmark.py --models qwen/qwen4-35b-a3b,moonshotai/kimi-k3.1-pro
    python scripts/benchmark.py --models ALL --prompt poem --workers 2
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import nvidia_api  # noqa: E402
import prompts  # noqa: E402

GROUND_TRUTH = ROOT / "sample" / "ground_truth.json"
SAMPLE_IMAGE = ROOT / "sample" / "page_115_(101).png"
RUNS_DIR = ROOT / "benchmark" / "runs"
SUMMARY = ROOT / "benchmark" / "summary.json"

DIACRITICS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
TATWEEL_RE = re.compile(r"\u0640+")
NON_WORD_RE = re.compile(r"[^\w\u0600-\u06FF]+", re.UNICODE)


def normalize_ar(text: str, strip_diacritics: bool = True, normalize_letters: bool = True) -> str:
    s = unicodedata.normalize("NFC", str(text))
    if strip_diacritics:
        s = DIACRITICS_RE.sub("", s)
    s = TATWEEL_RE.sub("", s)
    s = NON_WORD_RE.sub(" ", s)
    if normalize_letters:
        s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا")
        s = s.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    return re.sub(r"\s+", " ", s).strip()


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", str(text)).strip()


def similarity(a: str, b: str, *, diacritics: bool = False) -> float:
    if not isinstance(a, str) or not isinstance(b, str):
        return 0.0
    if diacritics:
        na, nb = normalize_ws(unicodedata.normalize("NFC", a)), normalize_ws(unicodedata.normalize("NFC", b))
    else:
        na, nb = normalize_ar(a), normalize_ar(b)
    if not na and not nb:
        return 1.0
    if not na or not nb:
        return 0.0
    return round(difflib.SequenceMatcher(None, na, nb).ratio(), 4)


def extract_json(content: str) -> tuple[Any | None, str | None]:
    """محاولة استخراج كائن JSON من نص النموذج (مع أو بدون أسوار markdown)."""
    if not content or not content.strip():
        return None, "empty response"
    s = content.strip()
    # إزالة أسوار markdown إن وجدت
    fence = re.search(r"```(?:json)?\s*(.*?)```", s, re.S)
    candidates = []
    if fence:
        candidates.append(fence.group(1).strip())
    candidates.append(s)
    # استخراج من أول { إلى آخر }
    first, last = s.find("{"), s.rfind("}")
    if first != -1 and last > first:
        candidates.append(s[first:last + 1])
    last_err = None
    for cand in candidates:
        try:
            return json.loads(cand), None
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
        # إزالة الفواصل الزائدة قبل الإغلاق
        fixed = re.sub(r",\s*([}\]])", r"\1", cand)
        try:
            return json.loads(fixed), None
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
    return None, last_err


def flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(flatten(v, f"{prefix}[{i}]"))
    else:
        out[prefix] = obj
    return out


def score_predictions(gt: Any, pred: Any) -> dict:
    gt_flat, pr_flat = flatten(gt), flatten(pred)
    fields: dict[str, dict] = {}
    for key, gv in gt_flat.items():
        pv = pr_flat.get(key, None)
        present = key in pr_flat
        if isinstance(gv, (int, float)) and not isinstance(gv, bool):
            s = 1.0 if present and pv == gv else 0.0
            raw_s = s
        else:
            s = similarity(str(gv), "" if pv is None else str(pv)) if present else 0.0
            raw_s = similarity(str(gv), "" if pv is None else str(pv), diacritics=True) if present else 0.0
        fields[key] = {"score": round(s, 4), "raw_score": round(raw_s, 4), "present": present}
    for key in pr_flat:
        if key not in gt_flat:
            fields[key] = {"score": None, "raw_score": None, "present": True, "extra": True}
    scored = [v for v in fields.values() if v["score"] is not None]
    overall = round(sum(v["score"] for v in scored) / len(scored), 4) if scored else 0.0
    raw_overall = round(sum(v["raw_score"] for v in scored) / len(scored), 4) if scored else 0.0
    return {"overall": overall, "raw_overall": raw_overall, "fields": fields}


def structural_checks(gt: Any, pred: Any) -> dict:
    checks: dict[str, Any] = {}
    if not isinstance(pred, dict):
        return {"is_dict": False}
    checks["is_dict"] = True
    checks["has_page_number"] = "رقم_الصفحة" in pred
    checks["page_number_match"] = pred.get("رقم_الصفحة") == gt.get("رقم_الصفحة")
    checks["has_title"] = "العنوان" in pred
    title_pred = pred.get("العنوان")
    checks["title_match"] = normalize_ar(str(title_pred)) == normalize_ar(gt["العنوان"]) if title_pred else False
    pv = pred.get("الأبيات")
    gv = gt["الأبيات"]
    checks["verse_count_expected"] = len(gv)
    checks["verse_count_pred"] = len(pv) if isinstance(pv, list) else None
    checks["verse_count_ok"] = isinstance(pv, list) and len(pv) == len(gv)
    if isinstance(pv, list):
        checks["verse_numbers_pred"] = [v.get("رقم_البيت") if isinstance(v, dict) else None for v in pv]
        checks["verse_numbers_ok"] = checks["verse_numbers_pred"] == [v["رقم_البيت"] for v in gv]
    else:
        checks["verse_numbers_ok"] = False
    return checks


def model_slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "__", model)


def run_one(model: str, image: Path, prompt_name: str, args: argparse.Namespace, gt: Any) -> dict:
    prompt = prompts.POEM_PROMPT if prompt_name == "poem" else prompts.TEXT_PROMPT
    prompt_version = prompts.PROMPT_VERSION if prompt_name == "poem" else prompts.TEXT_PROMPT_VERSION
    img_kwargs = {"max_side": args.max_side} if args.max_side else None
    messages = nvidia_api.build_messages(prompt, [image], image_kwargs=img_kwargs)
    started = datetime.now(timezone.utc).isoformat()
    result: dict[str, Any] = {
        "model": model,
        "image": str(image.relative_to(ROOT)) if image.is_relative_to(ROOT) else str(image),
        "prompt": prompt_name,
        "prompt_version": prompt_version,
        "run_tag": args.run_tag,
        "started_at": started,
    }
    try:
        res = nvidia_api.chat(
            model,
            messages,
            max_tokens=args.max_tokens,
            temperature=args.temperature,
            timeout=(args.connect_timeout, args.read_timeout),
            max_retries=args.retries,
            backoff=args.backoff,
        )
    except Exception as e:  # noqa: BLE001
        result.update({"status": "error", "error": str(e), "status_code": getattr(e, "status", None)})
        return result

    parsed, parse_err = extract_json(res["content"])
    result.update({
        "status": "ok" if parsed is not None else "parse_error",
        "elapsed": res["elapsed"],
        "usage": res["usage"],
        "finish_reason": res["finish_reason"],
        "content": res["content"],
        "reasoning": res["reasoning"],
        "parse_error": parse_err,
        "parsed": parsed,
    })
    if parsed is not None:
        result["structure"] = structural_checks(gt, parsed)
        if prompt_name == "poem":
            result["scores"] = score_predictions(gt, parsed)
        else:
            result["scores"] = score_predictions(gt, parsed)
    return result


def load_all_models() -> list[str]:
    cats = json.loads((ROOT / "config" / "models_catalog.json").read_text(encoding="utf-8"))
    return [m["id"] for m in cats["models"]]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", required=True, help="قائمة معرّفات مفصولة بفواصل، أو ALL")
    ap.add_argument("--image", default=str(SAMPLE_IMAGE))
    ap.add_argument("--gt", default=str(GROUND_TRUTH))
    ap.add_argument("--prompt", choices=["poem", "text"], default="poem")
    ap.add_argument("--run-tag", default="sample101")
    ap.add_argument("--max-tokens", type=int, default=6000)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-side", type=int, default=None, help="تصغير الصورة إلى هذا البعد الأقصى قبل الإرسال")
    ap.add_argument("--connect-timeout", type=int, default=15)
    ap.add_argument("--read-timeout", type=int, default=300)
    ap.add_argument("--retries", type=int, default=2)
    ap.add_argument("--backoff", type=float, default=3.0)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--resume", action="store_true", help="تخطّي النماذج التي لها نتيجة ناجحة بنفس الإعدادات")
    args = ap.parse_args()

    gt = json.loads(Path(args.gt).read_text(encoding="utf-8"))
    image = Path(args.image)
    models = load_all_models() if args.models.strip().upper() == "ALL" else [m.strip() for m in args.models.split(",") if m.strip()]
    prompt_version = prompts.PROMPT_VERSION if args.prompt == "poem" else prompts.TEXT_PROMPT_VERSION
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    summary = json.loads(SUMMARY.read_text(encoding="utf-8")) if SUMMARY.exists() else []

    def key_of(model: str) -> str:
        return f"{args.run_tag}__{model_slug(model)}__{prompt_version}"

    existing_ok: set[str] = set()
    if args.resume:
        for item in summary:
            if item.get("status") in ("ok", "parse_error") and item.get("key"):
                existing_ok.add(item["key"])

    todo = [m for m in models if not (args.resume and key_of(m) in existing_ok)]
    print(f"models: {len(models)}, todo: {len(todo)}, prompt={prompt_version}, max_tokens={args.max_tokens}", flush=True)

    results: list[dict] = []
    if args.workers <= 1:
        for m in todo:
            print(f"[run] {m} ...", flush=True)
            r = run_one(m, image, args.prompt, args, gt)
            results.append(r)
            print(format_result(r), flush=True)
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(run_one, m, image, args.prompt, args, gt): m for m in todo}
            for fut in as_completed(futs):
                r = fut.result()
                results.append(r)
                print(format_result(r), flush=True)

    for r in results:
        key = f"{args.run_tag}__{model_slug(r['model'])}__{prompt_version}"
        r["key"] = key
        run_path = RUNS_DIR / f"{key}.json"
        run_path.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
        compact = {k: v for k, v in r.items() if k not in ("content", "reasoning", "parsed")}
        compact["run_file"] = str(run_path.relative_to(ROOT))
        summary = [s for s in summary if s.get("key") != key]
        summary.append(compact)
        SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\nsummary -> {SUMMARY.relative_to(ROOT)}")


def format_result(r: dict) -> str:
    head = f"[{r['status']}] {r['model']}"
    if r["status"] in ("error", "parse_error"):
        return f"{head} :: {r.get('error') or r.get('parse_error')}"
    s = r.get("scores", {})
    st = r.get("structure", {})
    return (f"{head} :: overall={s.get('overall')} raw={s.get('raw_overall')} "
            f"elapsed={r.get('elapsed')}s usage={r.get('usage')} verse_count_ok={st.get('verse_count_ok')} "
            f"numbers_ok={st.get('verse_numbers_ok')} title={st.get('title_match')}")


if __name__ == "__main__":
    main()
