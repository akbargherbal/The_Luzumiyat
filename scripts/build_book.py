#!/usr/bin/env python3
"""تجميع data/book.json (الملف الكامل للكتاب) من data/pages وفق ترتيب صفحات PDF.

- يتحقق من كل صفحة مقابل المخطط قبل التجميع (يمكن تعطيله بـ --no-validate).
- يفشل إن كانت هناك صفحات محتوى ناقصة أو أخطاء تحقق، إلا مع --allow-incomplete.
- يتضمن كل الصفحات (بما فيها placeholder) مع فهرس مختصر للتنقل والمراجعة.

أمثلة:
    python scripts/build_book.py
    python scripts/build_book.py --allow-incomplete --out data/book.partial.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from validate import load_config, validate_record  # noqa: E402

PAGES_DIR = ROOT / "data" / "pages"
STATE_PATH = ROOT / "data" / "state.json"


def compact_entry(rec: dict) -> dict:
    typ = rec.get("نوع_الصفحة")
    e: dict[str, Any] = {
        "رقم_صفحة_PDF": rec.get("رقم_صفحة_PDF"),
        "نوع_الصفحة": typ,
        "رقم_الصفحة": rec.get("رقم_الصفحة"),
    }
    if typ == "placeholder":
        e["التصنيف"] = rec.get("التصنيف")
    else:
        if rec.get("العنوان") is not None:
            e["العنوان"] = rec.get("العنوان")
        if isinstance(rec.get("الأبيات"), list):
            e["عدد_الأبيات"] = len(rec["الأبيات"])
        if isinstance(rec.get("النص"), str):
            e["طول_النص"] = len(rec["النص"])
    return e


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(ROOT / "data" / "book.json"))
    ap.add_argument("--allow-incomplete", action="store_true")
    ap.add_argument("--no-validate", action="store_true")
    args = ap.parse_args()

    cfg = load_config()
    state = json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.exists() else {}
    pages: list[dict] = []
    index: list[dict] = []
    errors: list[str] = []
    missing: list[int] = []
    keys = sorted(int(k) for k in cfg["pages"])

    for pdf_page in keys:
        cfg_rec = cfg["pages"][str(pdf_page)]
        path = PAGES_DIR / f"page_{pdf_page:04d}.json"
        if not path.exists():
            missing.append(pdf_page)
            continue
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            errors.append(f"PDF {pdf_page}: JSON غير صالح: {e}")
            continue
        if not args.no_validate:
            val = validate_record(rec, cfg_rec)
            if not val["ok"]:
                errors.append(f"PDF {pdf_page}: " + "; ".join(val["errors"][:5]))
        pages.append(rec)
        index.append(compact_entry(rec))

    missing_required = [p for p in missing if cfg["pages"][str(p)]["type"] != "placeholder"]
    if errors or (missing_required and not args.allow_incomplete):
        print("تعذّر التجميع:")
        for e in errors[:30]:
            print(" -", e)
        if missing_required and not args.allow_incomplete:
            print(f" - صفحات محتوى ناقصة ({len(missing_required)}): {missing_required[:40]}")
        sys.exit(1)

    s_pages = state.get("pages", {})
    by_type = Counter(rec.get("نوع_الصفحة") for rec in pages)
    by_status = Counter(e.get("status") for e in s_pages.values())
    review_counts = Counter(e.get("review", "pending") for e in s_pages.values())
    warned = sorted(int(k) for k, e in s_pages.items() if (e.get("validation") or {}).get("warnings"))
    stats = {
        "عدد_صفحات_PDF": len(keys),
        "عدد_الصفحات_المضمّنة": len(pages),
        "حسب_النوع": dict(by_type),
        "حسب_الحالة": dict(by_status),
        "حسب_المراجعة": dict(review_counts),
        "صفحات_بتحذيرات_آلية": len(warned),
        "صفحات_ناقصة": missing,
        "صفحات_ناقصة_من_المحتوى": missing_required,
        "أخطاء_تحقق": len(errors),
    }
    book = {
        "الكتاب": "شرح لزوم ما لا يلزم",
        "الجزء": "الأول",
        "المؤلف": "أبو العلاء المعري",
        "المحققان": ["إبراهيم الإبياري", "محمد إبراهيم سليم"],
        "الناشر": "دار المعارف — مصر",
        "المصدر": "luzoom.pdf",
        "عدد_صفحات_PDF": len(keys),
        "تاريخ_البناء": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "إحصاءات": stats,
        "ملاحظة_الترقيم": "رقم_صفحة_PDF = ترتيب الصفحة في ملف PDF (1–412)؛ رقم_الصفحة = الرقم المطبوع في الكتاب.",
        "الفهرس": index,
        "الصفحات": pages,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(json.dumps(book, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out_path)
    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"book -> {out_path} ({size_mb:.2f} MB)")
    brief = {k: v for k, v in stats.items() if k not in ("صفحات_ناقصة", "صفحات_ناقصة_من_المحتوى")}
    brief["عدد_الصفحات_الناقصة"] = len(missing)
    brief["عدد_صفحات_المحتوى_الناقصة"] = len(missing_required)
    if missing_required:
        brief["أول_الصفحات_الناقصة"] = missing_required[:15]
    print(json.dumps(brief, ensure_ascii=False))


if __name__ == "__main__":
    main()
