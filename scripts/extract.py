#!/usr/bin/env python3
"""استخراج صفحات الكتاب إلى JSON عبر NVIDIA API، مع حالة قابلة للاستئناف ودفع دوري.

أمثلة:
    python scripts/extract.py --model qwen/qwen4-35b-a3b --pages 67-86
    python scripts/extract.py --all --workers 3
    python scripts/extract.py --all --dry-run
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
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
import render as render_mod  # noqa: E402
from benchmark import extract_json  # noqa: E402
from validate import (  # noqa: E402
    attach_meta,
    load_config,
    sanitize_model_poem,
    sanitize_model_text,
    validate_record,
)

STATE_PATH = ROOT / "data" / "state.json"
PAGES_DIR = ROOT / "data" / "pages"
WORK_PAGES = ROOT / "work" / "pages"
ASSIGNMENT_PATH = ROOT / "config" / "assignment.json"


class SafetyScreeningUnavailable(RuntimeError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_state() -> dict:
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def save_state(state: dict) -> None:
    state["updated_at"] = now()
    counts: dict[str, int] = {}
    by_model: dict[str, int] = {}
    reviewed = 0
    for e in state["pages"].values():
        counts[e.get("status", "?")] = counts.get(e.get("status", "?"), 0) + 1
        if e.get("model"):
            by_model[e["model"]] = by_model.get(e["model"], 0) + 1
        if e.get("review") in ("passed", "corrected", "human_ok"):
            reviewed += 1
    state["summary"] = {
        "by_status": counts,
        "by_model": by_model,
        "done": sum(1 for e in state["pages"].values() if e.get("done")),
        "reviewed": reviewed,
    }
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE_PATH)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def render_page(pdf_page: int, dpi: int, force: bool = False) -> Path:
    WORK_PAGES.mkdir(parents=True, exist_ok=True)
    out = WORK_PAGES / f"page_{pdf_page:04d}.jpg"
    if out.exists() and not force:
        return out
    import pymupdf

    doc = pymupdf.open(ROOT / "luzoom.pdf")
    im = render_mod.render_page(doc, pdf_page, dpi=dpi, mode="gray", sharpen=False)
    im.save(out, "JPEG", quality=92, optimize=True)
    return out


def preflight(model: str, *, read_timeout: int = 60) -> tuple[bool, dict]:
    """اختبار سريع: هل الخدمة تقبل الصور الآن؟ يعيد (ok, تفاصيل)."""
    from PIL import Image, ImageDraw

    WORK_PAGES.mkdir(parents=True, exist_ok=True)
    probe = WORK_PAGES / "_preflight.png"
    im = Image.new("RGB", (240, 80), "white")
    d = ImageDraw.Draw(im)
    d.text((12, 28), "PREFLIGHT 123", fill="black")
    im.save(probe)
    messages = nvidia_api.build_messages("اكتب الكلمة الأولى الظاهرة في الصورة فقط.", [probe])
    try:
        res = nvidia_api.chat(model, messages, max_tokens=400, temperature=0.0, timeout=(10, read_timeout), max_retries=1)
        return True, {"model": model, "elapsed": res["elapsed"], "content": res["content"][:100]}
    except Exception as e:  # noqa: BLE001
        return False, {"model": model, "error": str(e), "status": getattr(e, "status", None)}


def is_safety_outage(err: Exception | str) -> bool:
    s = str(err).lower()
    return "content safety screening" in s or ("503" in s and "safety" in s)


def build_attempt_messages(base_messages: list[dict], bad_content: str, feedback: str) -> list[dict]:
    return base_messages + [
        {"role": "assistant", "content": bad_content[:16000]},
        {
            "role": "user",
            "content": "المخرج السابق غير مقبول: " + feedback + "\nأعد الآن كائن JSON صالحًا فقط وفق المخطط والقواعد، دون أي نص قبلَه أو بعده، ودون أسوار markdown.",
        },
    ]


def extract_page(
    pdf_page: int,
    cfg_rec: dict,
    *,
    models: list[str],
    args: argparse.Namespace,
    state: dict,
    state_lock: threading.Lock,
    abort_event: threading.Event,
) -> dict:
    """استخراج صفحة واحدة مع إعادة المحاولة. يعيد ملخص النتيجة."""
    kind = cfg_rec["type"]
    is_poem = kind == "لزومية"
    prompt = prompts.POEM_PROMPT if is_poem else prompts.TEXT_PROMPT
    prompt_version = prompts.PROMPT_VERSION if is_poem else prompts.TEXT_PROMPT_VERSION
    max_tokens = args.max_tokens or (args.poem_max_tokens if is_poem else args.text_max_tokens)

    t_start = time.time()
    if abort_event.is_set():
        return {"pdf_page": pdf_page, "status": "aborted", "attempts": []}
    try:
        img_path = render_page(pdf_page, dpi=args.dpi, force=args.force_render)
    except Exception as e:  # noqa: BLE001
        return {"pdf_page": pdf_page, "status": "failed", "error": f"render: {e}", "attempts": []}
    img_sha = sha256_file(img_path)
    base_messages = nvidia_api.build_messages(prompt, [img_path])
    attempts: list[dict] = []
    total_usage: dict[str, int] = {}
    last_error = ""

    for mi, model in enumerate(models):
        messages = base_messages
        for attempt in range(1, args.attempts_per_model + 1):
            if abort_event.is_set():
                return {"pdf_page": pdf_page, "status": "aborted", "attempts": attempts}
            try:
                res = nvidia_api.chat(
                    model,
                    messages,
                    max_tokens=max_tokens,
                    temperature=args.temperature,
                    timeout=(args.connect_timeout, args.read_timeout),
                    max_retries=args.api_retries,
                    backoff=args.backoff,
                )
            except Exception as e:  # noqa: BLE001
                err = str(e)
                attempts.append({"model": model, "attempt": attempt, "error": err, "status": getattr(e, "status", None)})
                last_error = err
                if is_safety_outage(err):
                    abort_event.set()
                    return {"pdf_page": pdf_page, "status": "aborted_outage", "error": err, "attempts": attempts}
                # أخطاء النموذج غير القابلة للإصلاح: انتقل لنموذج آخر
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
            feedback = ""
            record = None
            val = None
            if parsed is None:
                feedback = f"تعذّر تحليل JSON: {perr}"
            else:
                try:
                    clean, notes = sanitize_model_poem(parsed) if is_poem else sanitize_model_text(parsed)
                    record = attach_meta(clean, pdf_page, kind)
                    val = validate_record(record, cfg_rec)
                    if val["errors"]:
                        feedback = "أخطاء في المخطط: " + "; ".join(val["errors"][:8])
                except Exception as e:  # noqa: BLE001
                    feedback = f"تعذّر تنظيف المخرج: {e}"

            attempts.append({
                "model": model,
                "attempt": attempt,
                "elapsed": res.get("elapsed"),
                "finish_reason": res.get("finish_reason"),
                "usage": usage,
                "parse_ok": parsed is not None,
                "errors": (val or {}).get("errors", []) if val else [feedback],
                "warnings": (val or {}).get("warnings", []) if val else [],
                "raw_head": content[:300],
            })

            if record is not None and val is not None and val["ok"]:
                # حفظ الصفحة والحالة
                out_path = PAGES_DIR / f"page_{pdf_page:04d}.json"
                tmp = out_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                tmp.replace(out_path)
                with state_lock:
                    entry = state["pages"][str(pdf_page)]
                    entry.update({
                        "status": "done",
                        "done": True,
                        "model": model,
                        "prompt_version": prompt_version,
                        "attempts": len(attempts),
                        "elapsed_s": round(time.time() - t_start, 2),
                        "usage": total_usage,
                        "validation": {"ok": True, "errors": [], "warnings": val["warnings"]},
                        "verses": len(record.get("الأبيات", [])) if is_poem else None,
                        "title": record.get("العنوان") if is_poem else None,
                        "sha256": img_sha,
                        "updated_at": now(),
                    })
                    if entry.get("review") not in ("passed", "corrected", "human_ok"):
                        entry["review"] = "pending"
                    save_state(state)
                status = "done_warn" if val["warnings"] else "done"
                return {
                    "pdf_page": pdf_page,
                    "status": status,
                    "model": model,
                    "elapsed": round(time.time() - t_start, 2),
                    "usage": total_usage,
                    "warnings": val["warnings"],
                    "verses": len(record.get("الأبيات", [])) if is_poem else None,
                    "attempts": attempts,
                }
            # فشل التحليل/المخطط: جهّز رسالة إصلاح
            last_error = feedback
            if attempt < args.attempts_per_model and content:
                messages = build_attempt_messages(base_messages, content, feedback)
            else:
                break

    # فشل كل المحاولات
    with state_lock:
        entry = state["pages"][str(pdf_page)]
        entry.update({
            "status": "failed",
            "done": False,
            "attempts": len(attempts),
            "elapsed_s": round(time.time() - t_start, 2),
            "usage": total_usage,
            "last_error": last_error[:1000],
            "updated_at": now(),
        })
        save_state(state)
    return {
        "pdf_page": pdf_page,
        "status": "failed",
        "error": last_error[:300],
        "elapsed": round(time.time() - t_start, 2),
        "attempts": attempts,
    }


def run_git(args: list[str], check: bool = False) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()[:500]}")
    return r


def git_commit_push(message: str, *, push: bool = True) -> dict:
    res: dict[str, Any] = {"message": message, "pushed": False}
    run_git(["add", "-A"])
    diff = run_git(["diff", "--cached", "--quiet"])
    if diff.returncode == 0:
        res["note"] = "nothing to commit"
        return res
    c = run_git(["commit", "-m", message])
    if c.returncode != 0:
        res["error"] = (c.stderr or c.stdout).strip()[:500]
        return res
    res["commit"] = run_git(["rev-parse", "--short", "HEAD"]).stdout.strip()
    if not push:
        return res
    p = run_git(["push", "origin", "HEAD:main"])
    if p.returncode != 0:
        # محاولة مزامنة بسيطة
        run_git(["pull", "--rebase", "--autostash", "origin", "main"])
        p = run_git(["push", "origin", "HEAD:main"])
    res["pushed"] = p.returncode == 0
    if p.returncode != 0:
        res["push_error"] = p.stderr.strip()[:500]
    return res


def update_status_doc(state: dict) -> None:
    try:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "update_status.py")], cwd=ROOT, check=True, capture_output=True)
    except Exception as e:  # noqa: BLE001
        print(f"[warn] update_status failed: {e}", flush=True)


def parse_pages(spec: str | None, cfg: dict) -> list[int]:
    if not spec:
        return [int(k) for k in sorted(cfg["pages"], key=lambda x: int(x))]
    pages: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            pages.extend(range(int(a), int(b) + 1))
        else:
            pages.append(int(part))
    return sorted(set(pages))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="كل الصفحات المتبقية")
    ap.add_argument("--pages", help="صفحات PDF محددة، مثل 67-86")
    ap.add_argument("--model", help="تجاوز نموذج الاستخراج (أساسي)")
    ap.add_argument("--fallbacks", help="نماذج احتياطية مفصولة بفواصل")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--batch-size", type=int)
    ap.add_argument("--dpi", type=int)
    ap.add_argument("--max-tokens", type=int)
    ap.add_argument("--poem-max-tokens", type=int)
    ap.add_argument("--text-max-tokens", type=int)
    ap.add_argument("--temperature", type=float)
    ap.add_argument("--read-timeout", type=int)
    ap.add_argument("--api-retries", type=int, default=2)
    ap.add_argument("--attempts-per-model", type=int)
    ap.add_argument("--backoff", type=float, default=4.0)
    ap.add_argument("--retry-failed", action="store_true")
    ap.add_argument("--retry-warn", action="store_true", help="إعادة الصفحات ذات التحذيرات فقط")
    ap.add_argument("--force-render", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--no-preflight", action="store_true")
    ap.add_argument("--no-git", action="store_true")
    ap.add_argument("--limit", type=int, help="حد أقصى لعدد الصفحات في هذه الجلسة")
    args = ap.parse_args()

    cfg = load_config()
    assign = json.loads(ASSIGNMENT_PATH.read_text(encoding="utf-8")) if ASSIGNMENT_PATH.exists() else {}
    params = assign.get("params", {})
    # دمج الإعدادات: CLI يتجاوز assignment
    for k, dk in [("workers", "workers"), ("batch_size", "batch_size"), ("dpi", "dpi"),
                  ("poem_max_tokens", "poem_max_tokens"), ("text_max_tokens", "text_max_tokens"),
                  ("temperature", "temperature"), ("read_timeout", "read_timeout"),
                  ("attempts_per_model", "attempts_per_model")]:
        if getattr(args, k, None) is None:
            setattr(args, k, params.get(dk))
    args.workers = args.workers or 3
    args.batch_size = args.batch_size or 20
    args.dpi = args.dpi or 150
    args.poem_max_tokens = args.poem_max_tokens or 6000
    args.text_max_tokens = args.text_max_tokens or 5000
    args.temperature = 0.0 if args.temperature is None else args.temperature
    args.read_timeout = args.read_timeout or 300
    args.attempts_per_model = args.attempts_per_model or 2
    args.connect_timeout = 15

    if not args.all and not args.pages:
        ap.error("حدد --all أو --pages")

    state = load_state()
    state_lock = threading.Lock()
    pages = parse_pages(args.pages, cfg) if args.pages else [int(k) for k in sorted(cfg["pages"], key=lambda x: int(x))]

    def is_candidate(p: int) -> bool:
        c = cfg["pages"][str(p)]
        if c["type"] == "placeholder":
            return False
        e = state["pages"][str(p)]
        st = e.get("status")
        if st == "done":
            return False
        if st == "done_warn":
            return bool(args.retry_warn)
        if st == "failed":
            return bool(args.retry_failed)
        return st in ("pending", "in_progress")

    candidates = [p for p in pages if is_candidate(p)]
    if args.limit:
        candidates = candidates[: args.limit]
    if not candidates:
        print("لا توجد صفحات بحاجة إلى استخراج.")
        return

    poem_model = args.model or assign.get("poem", {}).get("model")
    poem_fallbacks = [m.strip() for m in (args.fallbacks.split(",") if args.fallbacks else assign.get("poem", {}).get("fallbacks", [])) if m and m.strip()]
    text_model = args.model or assign.get("text", {}).get("model") or poem_model
    text_fallbacks = [m.strip() for m in (args.fallbacks.split(",") if args.fallbacks else assign.get("text", {}).get("fallbacks", [])) if m and m.strip()] or poem_fallbacks
    if not poem_model:
        ap.error("لا يوجد نموذج: مرّر --model أو اضبط config/assignment.json")

    print(f"candidates={len(candidates)} poem_model={poem_model} text_model={text_model} workers={args.workers} batch={args.batch_size}", flush=True)
    if args.dry_run:
        print("dry-run pages:", candidates)
        return

    # preflight
    probe_models = []
    for m in [poem_model, *poem_fallbacks]:
        if m not in probe_models:
            probe_models.append(m)
    if not args.no_preflight:
        any_ok = False
        for m in probe_models:
            ok, info = preflight(m, read_timeout=min(args.read_timeout, 90))
            print(f"[preflight] {m}: {'OK' if ok else 'FAIL'} {json.dumps(info, ensure_ascii=False)[:300]}", flush=True)
            if ok:
                any_ok = True
                break
        if not any_ok:
            print("PREFLIGHT FAILED: لا يوجد نموذج يستجيب لطلبات الصور حاليًا. لم تُغيَّر حالة أي صفحة.", flush=True)
            sys.exit(3)

    abort_event = threading.Event()
    run_started = time.time()
    total_done = 0
    total_failed = 0
    total_aborted = 0
    processed_in_run = 0

    for bi in range(0, len(candidates), args.batch_size):
        chunk = candidates[bi: bi + args.batch_size]
        print(f"\n=== batch {bi // args.batch_size + 1}: pages {chunk[0]}..{chunk[-1]} ({len(chunk)}) ===", flush=True)
        results: list[dict] = []
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            fut_map = {}
            for p in chunk:
                c = cfg["pages"][str(p)]
                is_poem = c["type"] == "لزومية"
                models = [poem_model, *poem_fallbacks] if is_poem else [text_model, *text_fallbacks]
                fut = ex.submit(extract_page, p, c, models=models, args=args, state=state, state_lock=state_lock, abort_event=abort_event)
                fut_map[fut] = p
            for fut in as_completed(fut_map):
                p = fut_map[fut]
                try:
                    r = fut.result()
                except Exception as e:  # noqa: BLE001
                    r = {"pdf_page": p, "status": "failed", "error": f"worker exception: {e}"}
                results.append(r)
                processed_in_run += 1
                if r["status"].startswith("done"):
                    total_done += 1
                elif r["status"].startswith("aborted"):
                    total_aborted += 1
                else:
                    total_failed += 1
                short = {k: r.get(k) for k in ("pdf_page", "status", "model", "elapsed", "verses", "error") if k in r}
                print(json.dumps(short, ensure_ascii=False), flush=True)
                if r["status"] == "done_warn":
                    print(f"   warnings p{p}: {'; '.join(r.get('warnings', [])[:3])}", flush=True)

        if not args.no_git:
            update_status_doc(state)
            done_pages = sorted(r["pdf_page"] for r in results if r["status"].startswith("done"))
            msg = f"Extract batch {bi // args.batch_size + 1}: {len(done_pages)}/{len(chunk)} pages"
            if done_pages:
                msg += f" ({done_pages[0]}–{done_pages[-1]})"
            msg += f" [model={poem_model}]"
            g = git_commit_push(msg, push=not args.no_push)
            print(f"[git] {json.dumps(g, ensure_ascii=False)[:400]}", flush=True)

        if abort_event.is_set():
            print("تم إيقاف التشغيل: خدمة فحص السلامة للصور غير متاحة مؤقتًا (503). الصفحات المكتملة محفوظة ومدفوعة.", flush=True)
            break

    elapsed = round(time.time() - run_started, 1)
    print(f"\nrun finished: processed={processed_in_run} done={total_done} failed={total_failed} aborted={total_aborted} elapsed={elapsed}s", flush=True)
    if total_failed and not total_done:
        sys.exit(2)


if __name__ == "__main__":
    main()
