#!/usr/bin/env python3
"""مراجعة آلية لصفحات مستخرجة عبر نموذج NVIDIA أقوى (يقارن الصورة بالـ JSON).

- يختار صفحات عشوائية أو محددة أو التي عليها تحذيرات.
- يحفظ نتيجة المراجعة الكاملة في data/reviews/page_XXXX.json (مع النسخة الأصلية).
- يطبّق النسخة المصححة فقط إذا اجتازت التنظيف والمخطط، وإلا يتركها للمراجعة البشرية.
- يحدّث data/state.json (review: passed/corrected/needs_human/error).

أمثلة:
    python scripts/review.py --random 10 --seed 101
    python scripts/review.py --pages 67-70,80
    python scripts/review.py --warned --limit 20
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import nvidia_api  # noqa: E402
import prompts  # noqa: E402
from benchmark import extract_json  # noqa: E402
from extract import (  # noqa: E402
    WORK_PAGES,
    git_commit_push,
    is_safety_outage,
    load_state,
    now,
    parse_pages,
    render_page,
    save_state,
    update_status_doc,
)
from validate import (  # noqa: E402
    attach_meta,
    load_config,
    sanitize_model_poem,
    sanitize_model_text,
    validate_record,
)

ASSIGNMENT_PATH = ROOT / "config" / "assignment.json"
REVIEWS_DIR = ROOT / "data" / "reviews"
PAGES_DIR = ROOT / "data" / "pages"
REVIEW_ONLY_KEYS = ("رقم_صفحة_PDF", "نوع_الصفحة")


def atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def preflight(model: str, *, timeout: int = 60) -> tuple[bool, dict]:
    """اختبار سريع: هل الخدمة تقبل الصور الآن؟ (صورة مصغّرة مولّدة)"""
    from PIL import Image, ImageDraw

    WORK_PAGES.mkdir(parents=True, exist_ok=True)
    probe = WORK_PAGES / "_preflight.png"
    if not probe.exists():
        im = Image.new("RGB", (240, 80), "white")
        d = ImageDraw.Draw(im)
        d.text((12, 28), "PREFLIGHT 123", fill="black")
        im.save(probe)
    messages = nvidia_api.build_messages("اكتب الكلمة الأولى الظاهرة في الصورة فقط.", [probe])
    try:
        res = nvidia_api.chat(model, messages, max_tokens=400, temperature=0.0, timeout=(10, timeout), max_retries=1)
        return True, {"model": model, "elapsed": res["elapsed"], "content": res["content"][:100]}
    except Exception as e:  # noqa: BLE001
        return False, {"model": model, "error": str(e)[:300], "status": getattr(e, "status", None)}


def normalize_review(parsed: Any) -> dict | None:
    """تحويل مخرج المدقّق إلى بنية موحدة، أو None إذا لم يكن صالحًا."""
    if not isinstance(parsed, dict):
        return None
    errors = parsed.get("الأخطاء", parsed.get("أخطاء"))
    corrected = parsed.get("النسخة_المصححة", parsed.get("النسخة المصححة", parsed.get("الصفحة_المصححة")))
    evaluation = parsed.get("تقييم_عام", parsed.get("التقييم_العام"))
    if errors is None and corrected is None:
        return None
    if errors is None:
        errors = []
    if isinstance(errors, str):
        errors = [errors]
    if not isinstance(errors, list):
        return None
    if isinstance(corrected, str):
        if corrected.strip().lower() in ("", "null", "none", "لا", "لا يوجد"):
            corrected = None
        else:
            p, _ = extract_json(corrected)
            corrected = p if isinstance(p, dict) else None
    if corrected is not None and not isinstance(corrected, dict):
        return None
    if isinstance(corrected, dict) and not corrected:
        corrected = None
    return {"تقييم_عام": evaluation, "الأخطاء": errors, "النسخة_المصححة": corrected}


def error_brief(err: Any) -> str:
    if isinstance(err, dict):
        f = err.get("الحقل") or err.get("الحقل_المتأثر") or ""
        d = err.get("الخطأ") or err.get("الخطأ_الوصف") or ""
        return (f"{f}: {d}" if f else str(d))[:300]
    return str(err)[:300]


def review_messages(prompt: str, original: dict, img_path: Path) -> list[dict]:
    given = {k: v for k, v in original.items() if k not in REVIEW_ONLY_KEYS}
    full_prompt = (
        prompt
        + "\n\nالاستخراج المبدئي المطلوب تدقيقه (JSON):\n"
        + json.dumps(given, ensure_ascii=False, indent=1)
        + "\n\nأعد الآن كائن JSON واحدًا فقط بالبنية المطلوبة أعلاه."
    )
    return nvidia_api.build_messages(full_prompt, [img_path])


def repair_messages(base_messages: list[dict], bad_content: str, feedback: str) -> list[dict]:
    return base_messages + [
        {"role": "assistant", "content": bad_content[:12000]},
        {
            "role": "user",
            "content": "مخرجك السابق غير مقبول: " + feedback + "\nأعد الآن كائن JSON صالحًا فقط وفق البنية والقواعد، دون أي نص إضافي.",
        },
    ]


def update_entry_after_review(state: dict, pdf_page: int, entry_updates: dict) -> None:
    entry = state["pages"][str(pdf_page)]
    entry.update(entry_updates)
    entry["updated_at"] = now()


def apply_review(
    pdf_page: int,
    cfg_rec: dict,
    original: dict,
    review: dict,
    model: str,
    *,
    elapsed: float,
    usage: dict,
    attempts: int,
    state: dict,
    state_lock: threading.Lock,
) -> dict:
    """يطبّق نتيجة مراجعة صالحة ويحدّث الملف والحالة. يعيد ملخصًا."""
    kind = cfg_rec["type"]
    is_poem = kind == "لزومية"
    errors = review["الأخطاء"]
    corrected_in = review["النسخة_المصححة"]
    review_path = REVIEWS_DIR / f"page_{pdf_page:04d}.json"
    review_doc: dict[str, Any] = {
        "pdf_page": pdf_page,
        "reviewed_at": now(),
        "model": model,
        "prompt_version": prompts.REVIEW_PROMPT_VERSION,
        "elapsed": elapsed,
        "usage": usage,
        "attempts": attempts,
        "original": original,
        "review": review,
    }

    def finish(entry_updates: dict, result: dict, page_record: dict | None = None) -> dict:
        review_doc["result"] = result["status"]
        if page_record is not None:
            review_doc["applied"] = page_record
        atomic_write(review_path, review_doc)
        with state_lock:
            update_entry_after_review(state, pdf_page, entry_updates)
            save_state(state)
        result.update({"pdf_page": pdf_page, "model": model, "errors_count": len(errors), "elapsed": elapsed})
        return result

    common = {
        "review_model": model,
        "reviewed_at": now(),
        "review_errors": [error_brief(e) for e in errors[:20]],
        "review_evaluation": review.get("تقييم_عام"),
        "review_file": str(review_path.relative_to(ROOT)),
    }

    if corrected_in is not None:
        feedback = ""
        try:
            clean, notes = sanitize_model_poem(corrected_in) if is_poem else sanitize_model_text(corrected_in)
            new_record = attach_meta(clean, pdf_page, kind)
            val = validate_record(new_record, cfg_rec)
        except Exception as e:  # noqa: BLE001
            val = {"ok": False, "errors": [f"تعذّر تنظيف النسخة المصححة: {e}"], "warnings": []}
            new_record = None
        if new_record is not None and val["ok"]:
            out_path = PAGES_DIR / f"page_{pdf_page:04d}.json"
            changed = json.dumps(new_record, ensure_ascii=False, sort_keys=True) != json.dumps(original, ensure_ascii=False, sort_keys=True)
            if changed:
                atomic_write(out_path, new_record)
            updates = dict(common)
            updates.update({
                "review": "corrected" if changed else "passed",
                "validation": {"ok": True, "errors": [], "warnings": val["warnings"]},
                "status": "done_warn" if val["warnings"] else "done",
                "done": True,
            })
            if is_poem:
                updates["verses"] = len(new_record.get("الأبيات", []))
                updates["title"] = new_record.get("العنوان")
            status = "corrected" if changed else "passed"
            return finish(updates, {"status": status, "warnings": val["warnings"]})
        # النسخة المصححة لم تجتز التحقق: لا نغيّر الصفحة
        review_doc["corrected_validation"] = val
        updates = dict(common)
        updates["review"] = "needs_human"
        updates["review_note"] = "النسخة المصححة لم تجتز المخطط: " + "; ".join(val["errors"][:3])
        return finish(updates, {"status": "needs_human", "error": updates["review_note"]})

    if errors:
        # يوجد أخطاء لكن المدقّق لم يقدّم نسخة مصححة
        updates = dict(common)
        updates["review"] = "needs_human"
        updates["review_note"] = "رصد المدقّق أخطاء دون نسخة مصححة"
        return finish(updates, {"status": "needs_human"})

    updates = dict(common)
    updates["review"] = "passed"
    return finish(updates, {"status": "passed"})


def review_page(
    pdf_page: int,
    cfg_rec: dict,
    *,
    models: list[str],
    args: argparse.Namespace,
    state: dict,
    state_lock: threading.Lock,
    abort_event: threading.Event,
) -> dict:
    t_start = time.time()
    if abort_event.is_set():
        return {"pdf_page": pdf_page, "status": "aborted"}
    path = PAGES_DIR / f"page_{pdf_page:04d}.json"
    if not path.exists():
        return {"pdf_page": pdf_page, "status": "error", "error": "ملف الصفحة غير موجود"}
    try:
        original = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"pdf_page": pdf_page, "status": "error", "error": f"JSON غير صالح: {e}"}
    try:
        img_path = render_page(pdf_page, dpi=args.dpi, force=args.force_render)
    except Exception as e:  # noqa: BLE001
        return {"pdf_page": pdf_page, "status": "error", "error": f"render: {e}"}
    base_messages = review_messages(prompts.REVIEW_PROMPT, original, img_path)
    attempts_log: list[dict] = []
    last_error = ""
    total_usage: dict[str, int] = {}
    model_used = ""

    for model in models:
        messages = base_messages
        for attempt in range(1, args.attempts_per_model + 1):
            if abort_event.is_set():
                return {"pdf_page": pdf_page, "status": "aborted"}
            try:
                res = nvidia_api.chat(
                    model,
                    messages,
                    max_tokens=args.max_tokens,
                    temperature=args.temperature,
                    timeout=(args.connect_timeout, args.read_timeout),
                    max_retries=args.api_retries,
                    backoff=args.backoff,
                )
            except Exception as e:  # noqa: BLE001
                err = str(e)
                attempts_log.append({"model": model, "attempt": attempt, "error": err[:500], "status": getattr(e, "status", None)})
                last_error = err
                if is_safety_outage(err):
                    abort_event.set()
                    return {"pdf_page": pdf_page, "status": "aborted_outage", "error": err[:300]}
                if getattr(e, "status", None) in (400, 404):
                    break
                time.sleep(min(2.0 * attempt, 6.0))
                continue

            usage = res.get("usage", {}) or {}
            for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                if isinstance(usage.get(k), int):
                    total_usage[k] = total_usage.get(k, 0) + usage[k]
            content = res.get("content", "")
            parsed, perr = extract_json(content)
            review = normalize_review(parsed) if parsed is not None else None
            feedback = ""
            if parsed is None:
                feedback = f"تعذّر تحليل JSON: {perr}"
            elif review is None:
                feedback = "البنية غير مطابقة: يجب أن يحتوي الكائن على «الأخطاء» (مصفوفة) و«النسخة_المصححة» (كائن أو null) و«تقييم_عام»."
            attempts_log.append({
                "model": model, "attempt": attempt, "elapsed": res.get("elapsed"),
                "usage": usage, "parse_ok": parsed is not None, "valid_structure": review is not None,
                "errors_count": len(review["الأخطاء"]) if review else None,
                "raw_head": content[:300],
            })
            model_used = model
            if review is not None:
                return apply_review(
                    pdf_page, cfg_rec, original, review, model,
                    elapsed=round(time.time() - t_start, 2), usage=total_usage,
                    attempts=len(attempts_log), state=state, state_lock=state_lock,
                )
            last_error = feedback
            if attempt < args.attempts_per_model and content:
                messages = repair_messages(base_messages, content, feedback)
            else:
                break

    # فشل كل المحاولات: حفظ المخرج الخام إن وُجد في attempts_log
    review_path = REVIEWS_DIR / f"page_{pdf_page:04d}.json"
    raw_doc = {
        "pdf_page": pdf_page, "reviewed_at": now(), "model": model_used or models[0],
        "prompt_version": prompts.REVIEW_PROMPT_VERSION, "result": "error",
        "error": last_error[:1000], "attempts": attempts_log, "original": original,
    }
    atomic_write(review_path, raw_doc)
    with state_lock:
        update_entry_after_review(state, pdf_page, {
            "review": "error", "review_model": model_used or models[0], "reviewed_at": now(),
            "review_note": last_error[:300], "review_file": str(review_path.relative_to(ROOT)),
        })
        save_state(state)
    return {"pdf_page": pdf_page, "status": "error", "error": last_error[:300], "elapsed": round(time.time() - t_start, 2)}


def build_candidates(args: argparse.Namespace, cfg: dict, state: dict) -> list[int]:
    pages_cfg = cfg["pages"]
    if args.pages:
        selected = parse_pages(args.pages, cfg)
        return [p for p in selected if pages_cfg[str(p)]["type"] != "placeholder" and (PAGES_DIR / f"page_{p:04d}.json").exists()]
    pool: list[int] = []
    for key, sc in state["pages"].items():
        p = int(key)
        if pages_cfg[str(p)]["type"] == "placeholder":
            continue
        if sc.get("status") not in ("done", "done_warn") or not sc.get("done"):
            continue
        if not (PAGES_DIR / f"page_{p:04d}.json").exists():
            continue
        review_state = sc.get("review", "pending")
        if not args.include_reviewed and review_state in ("passed", "corrected", "human_ok", "needs_human"):
            continue
        if args.warned and not (sc.get("validation") or {}).get("warnings"):
            continue
        if args.continuations:
            try:
                rec = json.loads((PAGES_DIR / f"page_{p:04d}.json").read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if not (rec.get("استكمال_من_السابقة") or rec.get("يتبع")):
                continue
        pool.append(p)
    pool.sort()
    if args.all:
        return pool
    if args.random:
        if args.random >= len(pool):
            return pool
        rng = random.Random(args.seed)
        return sorted(rng.sample(pool, args.random))
    return []


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pages", help="صفحات PDF محددة، مثل 67-70,80")
    ap.add_argument("--random", type=int, help="عدد صفحات عشوائية من المكتملة غير المراجَعة")
    ap.add_argument("--all", action="store_true", help="كل الصفحات المكتملة غير المراجَعة (أو كلها مع --include-reviewed)")
    ap.add_argument("--warned", action="store_true", help="اقتصار على الصفحات التي عليها تحذيرات آلية")
    ap.add_argument("--continuations", action="store_true", help="اقتصار على صفحات الاستكمال/يتبع")
    ap.add_argument("--include-reviewed", action="store_true", help="السماح باختيار صفحات سبقت مراجعتها")
    ap.add_argument("--seed", type=int, default=101)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--model", help="تجاوز نموذج المراجعة الأساسي")
    ap.add_argument("--fallbacks", help="نماذج احتياطية مفصولة بفواصل")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--dpi", type=int)
    ap.add_argument("--max-tokens", type=int)
    ap.add_argument("--temperature", type=float)
    ap.add_argument("--read-timeout", type=int)
    ap.add_argument("--api-retries", type=int, default=2)
    ap.add_argument("--attempts-per-model", type=int)
    ap.add_argument("--backoff", type=float, default=4.0)
    ap.add_argument("--force-render", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-preflight", action="store_true")
    ap.add_argument("--no-git", action="store_true")
    ap.add_argument("--no-push", action="store_true")
    args = ap.parse_args()

    cfg = load_config()
    state = load_state()
    assign = json.loads(ASSIGNMENT_PATH.read_text(encoding="utf-8")) if ASSIGNMENT_PATH.exists() else {}
    params = assign.get("params", {})
    for k in ("workers", "dpi", "read_timeout", "attempts_per_model"):
        if getattr(args, k, None) is None:
            setattr(args, k, params.get(k))
    if args.max_tokens is None:
        args.max_tokens = params.get("review_max_tokens", 6000)
    if args.temperature is None:
        args.temperature = params.get("temperature", 0.0)
    args.workers = args.workers or 1
    args.dpi = args.dpi or 150
    args.read_timeout = args.read_timeout or 300
    args.attempts_per_model = args.attempts_per_model or 2
    args.connect_timeout = 15

    review_model = args.model or assign.get("review", {}).get("model")
    fallbacks = [m.strip() for m in (args.fallbacks.split(",") if args.fallbacks else assign.get("review", {}).get("fallbacks", [])) if m and m.strip()]
    models = [m for m in [review_model, *fallbacks] if m]
    if not models:
        ap.error("لا يوجد نموذج مراجعة: مرّر --model أو اضبط config/assignment.json")

    selected = build_candidates(args, cfg, state)
    if args.limit:
        selected = selected[: args.limit]
    if not selected:
        print("لا توجد صفحات مطابقة للمراجعة (تأكد من وجود صفحات مكتملة أو استخدم --pages/--random/--all).")
        return
    print(f"selected={len(selected)} pages={selected[:30]}{'...' if len(selected) > 30 else ''}", flush=True)
    print(f"review_models={models} workers={args.workers} max_tokens={args.max_tokens}", flush=True)
    if args.dry_run:
        return

    if not args.no_preflight:
        any_ok = False
        for m in models:
            ok, info = preflight(m, read_timeout=min(args.read_timeout, 90))
            print(f"[preflight] {m}: {'OK' if ok else 'FAIL'} {json.dumps(info, ensure_ascii=False)[:300]}", flush=True)
            if ok:
                any_ok = True
                break
        if not any_ok:
            print("PREFLIGHT FAILED: خدمة الصور غير متاحة حاليًا. لم تُغيَّر حالة أي صفحة.", flush=True)
            sys.exit(3)

    abort_event = threading.Event()
    state_lock = threading.Lock()
    results: list[dict] = []
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {
            ex.submit(
                review_page, p, cfg["pages"][str(p)], models=models, args=args,
                state=state, state_lock=state_lock, abort_event=abort_event,
            ): p
            for p in selected
        }
        for fut in as_completed(futs):
            try:
                r = fut.result()
            except Exception as e:  # noqa: BLE001
                r = {"pdf_page": futs[fut], "status": "error", "error": f"worker exception: {e}"}
            results.append(r)
            short = {k: r.get(k) for k in ("pdf_page", "status", "model", "errors_count", "warnings", "error") if k in r}
            print(json.dumps(short, ensure_ascii=False), flush=True)

    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    elapsed = round(time.time() - t0, 1)
    print(f"\nreview finished: {json.dumps(counts, ensure_ascii=False)} elapsed={elapsed}s", flush=True)
    if abort_event.is_set():
        print("تم الإيقاف مبكرًا: خدمة فحص السلامة للصور غير متاحة مؤقتًا (503). الصفحات التي رُوجعت محفوظة.", flush=True)

    if not args.no_git and any(r["status"] in ("passed", "corrected", "needs_human", "error") for r in results):
        update_status_doc(state)
        msg = (
            f"Review: {len(results)} pages (passed={counts.get('passed', 0)}, corrected={counts.get('corrected', 0)}, "
            f"needs_human={counts.get('needs_human', 0)}, error={counts.get('error', 0)}) [model={review_model}]"
        )
        g = git_commit_push(msg, push=not args.no_push)
        print(f"[git] {json.dumps(g, ensure_ascii=False)[:400]}", flush=True)


if __name__ == "__main__":
    main()
