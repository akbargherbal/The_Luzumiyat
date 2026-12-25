#!/usr/bin/env python3
"""توليد docs/STATUS.md من data/state.json و config/pages.json."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT / "data" / "state.json"
CFG_PATH = ROOT / "config" / "pages.json"
ASSIGNMENT_PATH = ROOT / "config" / "assignment.json"
OUT = ROOT / "docs" / "STATUS.md"

SECTIONS = [
    ("placeholder", "Placeholders (أغلفة/فارغة/مكتبة/عناوين)", lambda c: c["type"] == "placeholder"),
    ("editor_intro", "مقدمة المحقق (PDF 11–17)", lambda c: c["type"] == "مقدمة_المحقق"),
    ("author_intro", "مقدمة أبي العلاء (PDF 19–66)", lambda c: c["type"] == "مقدمة_المؤلف"),
    ("poem", "اللزوميات (PDF 67–397)", lambda c: c["type"] == "لزومية"),
    ("index", "فهرس القصائد (PDF 399–404)", lambda c: c["type"] == "فهرس"),
    ("publisher", "نشرة الناشر (PDF 408)", lambda c: c["type"] == "نشرة_ناشر"),
]


def bar(done: int, total: int, width: int = 22) -> str:
    if total == 0:
        return "—"
    n = round(width * done / total)
    return "█" * n + "░" * (width - n) + f" {done}/{total} ({done / total * 100:.1f}%)"


def ranges(nums: list[int]) -> str:
    if not nums:
        return "—"
    nums = sorted(nums)
    out = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
        else:
            out.append(f"{start}" if start == prev else f"{start}–{prev}")
            start = prev = n
    out.append(f"{start}" if start == prev else f"{start}–{prev}")
    return ", ".join(out)


def main() -> None:
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
    assign = json.loads(ASSIGNMENT_PATH.read_text(encoding="utf-8")) if ASSIGNMENT_PATH.exists() else {}
    pages = state["pages"]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines: list[str] = []
    lines.append("# حالة المشروع — The_Luzumiyat")
    lines.append("")
    lines.append(f"_آخر تحديث: {now}_")
    lines.append("")
    if assign.get("paused"):
        lines.append("> **⏸️ متوقف مؤقتًا:** " + assign.get("pause_reason", "الاستخراج متوقف مؤقتًا.") + " راجع `docs/DECISIONS.md`.")
        lines.append("")
    lines.append("## ملخص")
    lines.append("")
    status_counts = Counter(e.get("status", "?") for e in pages.values())
    lines.append(f"- إجمالي صفحات PDF: **{len(pages)}**")
    lines.append(f"- منجزة: **{state['summary'].get('done', 0)}**")
    lines.append(f"- حالات: " + "، ".join(f"`{k}`: {v}" for k, v in sorted(status_counts.items())))
    lines.append(f"- مراجَعة: **{state['summary'].get('reviewed', 0)}**")
    if assign.get("poem", {}).get("model"):
        lines.append(f"- نموذج الاستخراج (شعر): `{assign['poem']['model']}`؛ (نثر): `{assign.get('text', {}).get('model')}`؛ (مراجعة): `{assign.get('review', {}).get('model')}`")
    by_model = state["summary"].get("by_model") or {}
    if by_model:
        lines.append("- حسب النموذج: " + "، ".join(f"`{k}`: {v}" for k, v in sorted(by_model.items(), key=lambda x: -x[1])))
    lines.append("")
    lines.append("## التقدم حسب القسم")
    lines.append("")
    lines.append("| القسم | التقدم |")
    lines.append("|---|---|")
    for key, label, pred in SECTIONS:
        sel = [int(k) for k, c in cfg["pages"].items() if pred(c)]
        done = sum(1 for p in sel if pages[str(p)].get("done"))
        lines.append(f"| {label} | {bar(done, len(sel))} |")
    lines.append("")
    lines.append("## الصفحات غير المكتملة")
    lines.append("")
    for status in ("failed", "pending", "in_progress"):
        sel = sorted(int(k) for k, e in pages.items() if e.get("status") == status)
        if sel:
            lines.append(f"- `{status}` ({len(sel)}): {ranges(sel)}")
    if not any(e.get("status") in ("failed", "pending", "in_progress") for e in pages.values()):
        lines.append("- لا توجد صفحات متبقية 🎉")
    lines.append("")
    warn_pages = sorted(int(k) for k, e in pages.items() if (e.get("validation") or {}).get("warnings"))
    lines.append("## صفحات عليها تحذيرات آلية")
    lines.append("")
    if warn_pages:
        lines.append(f"- ({len(warn_pages)}): {ranges(warn_pages)}")
        lines.append("")
        lines.append("| صفحة PDF | النوع | النموذج | التحذيرات |")
        lines.append("|---|---|---|---|")
        for p in warn_pages:
            e = pages[str(p)]
            ws = "; ".join((e.get("validation") or {}).get("warnings", [])[:3]).replace("|", "/")
            lines.append(f"| {p} | {e.get('type')} | `{e.get('model')}` | {ws} |")
    else:
        lines.append("- لا توجد تحذيرات مسجلة.")
    lines.append("")
    lines.append("## نماذج مستخدمة")
    lines.append("")
    if by_model:
        for m, n in sorted(by_model.items(), key=lambda x: -x[1]):
            lines.append(f"- `{m}`: {n} صفحة")
    else:
        lines.append("- لم يُستخدم أي نموذج بعد.")
    lines.append("")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
