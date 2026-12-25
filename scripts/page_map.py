#!/usr/bin/env python3
"""توليد خريطة صفحات الكتاب: config/pages.json

البنية مبنية على الفحص البصري لكل الفواصل في luzoom.pdf:
- 1..10   : غلاف/لاصقة مكتبة/فارغ/صفحة عنوان/نصف عنوان/علامات مكتبة  -> placeholder
- 11..17  : مقدمة المحقق (ترقيم بالحروف أ..ز)
- 18      : فارغة
- 19..66  : مقدمة أبي العلاء (المطبوع 5..52)
- 67..397 : اللزوميات (المطبوع 53..383)
- 398     : فارغة
- 399..404: فهرس القصائد (المطبوع 385..390؛ الأولى بلا رقم ظاهر)
- 405..407: فارغة
- 408     : نشرة الناشر (دار المعارف)
- 409..410: فارغة
- 411     : بطاقة/جيب مكتبة
- 412     : الغلاف الخلفي
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOTAL_PAGES = 412
OFFSET = 14

PLACEHOLDERS = {
    1: ("غلاف_أمامي", "غلاف الكتاب الأمامي (كرتون) بلا نص ذي معنى"),
    2: ("لاصقة_مكتبة", "لاصقة مكتبة جامعة كولومبيا (نص إنجليزي قصير)"),
    3: ("فارغة", "ورقة بيضاء ممسوحة"),
    4: ("فارغة", "ورقة بيضاء ممسوحة"),
    5: ("صفحة_عنوان", "صفحة العنوان: شرح لزوم ما لا يلزم، الجزء الأول، دار المعارف بمصر"),
    6: ("فارغة", "ورقة نهاية/بطانة كرتونية"),
    7: ("صفحة_عنوان_نصفية", "عنوان نصفّي: شرح لزوم ما لا يلزم — الجزء الأول"),
    8: ("فارغة", "ورقة بيضاء ممسوحة"),
    9: ("صفحة_عنوان", "صفحة العنوان (نسخة أخرى): شرح لزوم ما لا يلزم، الجزء الأول"),
    10: ("علامات_مكتبة", "علامات رصيد مكتبة مكتوبة بالقلم الرصاص (892.78 D635 13)"),
    18: ("فارغة", "ورقة بيضاء في نهاية المقدمات"),
    398: ("فارغة", "ورقة بيضاء بعد نهاية الجزء الأول"),
    405: ("فارغة", "ورقة بيضاء بعد الفهرس"),
    406: ("فارغة", "ورقة بيضاء بعد الفهرس"),
    407: ("فارغة", "ورقة بيضاء قبل صفحة الناشر"),
    409: ("فارغة", "ورقة بيضاء قبل بطاقة المكتبة"),
    410: ("فارغة", "ورقة بيضاء قبل بطاقة المكتبة"),
    411: ("بطاقة_مكتبة", "جيب/بطاقة استعارة مكتبة مع باركود وختم تاريخ"),
    412: ("غلاف_خلفي", "الغلاف الخلفي (كرتون)"),
}


def classify(pdf_page: int) -> dict:
    rec = {"pdf_page": pdf_page}
    if pdf_page in PLACEHOLDERS:
        subtype, note = PLACEHOLDERS[pdf_page]
        rec.update({
            "type": "placeholder",
            "subtype": subtype,
            "placeholder": True,
            "printed_page": None,
            "note": note,
        })
        return rec
    if 11 <= pdf_page <= 17:
        # ترقيم مقدمة المحقق بالحروف: الأول بلا حرف ظاهر ثم ب، ج، د، هـ، و، ز
        labels = {11: None, 12: "ب", 13: "ج", 14: "د", 15: "هـ", 16: "و", 17: "ز"}
        rec.update({
            "type": "مقدمة_المحقق",
            "placeholder": False,
            "printed_page": None,
            "printed_label": labels[pdf_page],
        })
        return rec
    if 19 <= pdf_page <= 66:
        rec.update({"type": "مقدمة_المؤلف", "placeholder": False, "printed_page": pdf_page - OFFSET})
        return rec
    if 67 <= pdf_page <= 397:
        rec.update({"type": "لزومية", "placeholder": False, "printed_page": pdf_page - OFFSET})
        return rec
    if 399 <= pdf_page <= 404:
        printed = pdf_page - OFFSET
        rec.update({"type": "فهرس", "placeholder": False, "printed_page": printed})
        if pdf_page == 399:
            rec["note"] = "أول صفحة فهرس بلا رقم صفحة مطبوع ظاهر (التقدير 385)"
        return rec
    if pdf_page == 408:
        rec.update({"type": "نشرة_ناشر", "placeholder": False, "printed_page": None})
        return rec
    raise ValueError(f"صفحة غير مصنفة: {pdf_page}")


def main() -> None:
    pages = {str(p): classify(p) for p in range(1, TOTAL_PAGES + 1)}
    out = {
        "metadata": {
            "source": "luzoom.pdf",
            "title": "شرح لزوم ما لا يلزم (الجزء الأول)",
            "author": "أبو العلاء المعري",
            "edition": "دار المعارف بمصر — تحقيق إبراهيم الإبياري ومحمد إبراهيم سليم",
            "total_pdf_pages": TOTAL_PAGES,
            "pdf_to_printed_offset": OFFSET,
            "counts": {},
        },
        "pages": pages,
    }
    counts: dict[str, int] = {}
    for rec in pages.values():
        key = rec["type"] if rec["type"] != "placeholder" else f"placeholder:{rec['subtype']}"
        counts[key] = counts.get(key, 0) + 1
    out["metadata"]["counts"] = counts
    path = ROOT / "config" / "pages.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {path}")
    print(json.dumps(counts, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
