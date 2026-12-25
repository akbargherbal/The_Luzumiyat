#!/usr/bin/env python3
"""إنشاء ملفات placeholder وتهيئة data/state.json من config/pages.json.

- placeholder: no OCR. يُحفظ رقم صفحة PDF وتصنيف الصفحة فقط.
- الصفحات الأخرى تبدأ بحالة pending في state.json.
- إعادة التشغيل آمنة: لا تستبدل صفحات أُنجزت ولا حالة قائمة.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "pages.json"
PAGES_DIR = ROOT / "data" / "pages"
STATE = ROOT / "data" / "state.json"


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def placeholder_record(pdf_page: int, rec: dict) -> dict:
    out = {
        "رقم_صفحة_PDF": pdf_page,
        "رقم_الصفحة": None,
        "نوع_الصفحة": "placeholder",
        "placeholder": True,
        "التصنيف": rec.get("subtype", "غير_مصنف"),
    }
    if rec.get("note"):
        out["ملاحظة"] = rec["note"]
    return out


def main() -> None:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    pages: dict = cfg["pages"]
    PAGES_DIR.mkdir(parents=True, exist_ok=True)
    state: dict = {}
    if STATE.exists():
        state = json.loads(STATE.read_text(encoding="utf-8"))
    prev = state.get("pages", {})
    new_pages: dict = {}
    wrote = 0
    for key, rec in pages.items():
        pdf_page = int(key)
        if rec["type"] == "placeholder":
            path = PAGES_DIR / f"page_{pdf_page:04d}.json"
            if not path.exists():
                path.write_text(json.dumps(placeholder_record(pdf_page, rec), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                wrote += 1
            entry = {
                "pdf_page": pdf_page,
                "type": "placeholder",
                "subtype": rec.get("subtype"),
                "printed_page": None,
                "status": "placeholder",
                "review": "not_applicable",
                "done": True,
            }
        else:
            entry = prev.get(str(pdf_page)) or {
                "pdf_page": pdf_page,
                "type": rec["type"],
                "printed_page": rec.get("printed_page"),
                "status": "pending",
                "review": "pending",
                "done": False,
            }
            if rec.get("note"):
                entry.setdefault("note", rec["note"])
        new_pages[str(pdf_page)] = entry
    state = {
        "updated_at": now(),
        "total_pages": len(pages),
        "pages": new_pages,
        "summary": {},
    }
    counts: dict[str, int] = {}
    for e in new_pages.values():
        counts[e["status"]] = counts.get(e["status"], 0) + 1
    state["summary"] = {"by_status": counts, "done": sum(1 for e in new_pages.values() if e.get("done"))}
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"placeholders written: {wrote}; state -> {STATE.relative_to(ROOT)}")
    print(json.dumps(counts, ensure_ascii=False))


if __name__ == "__main__":
    main()
