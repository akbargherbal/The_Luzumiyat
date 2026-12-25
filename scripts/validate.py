#!/usr/bin/env python3
"""تنظيف والتحقق من صفحات JSON مقابل المخطط وقواعد الاتساق.

CLI:
    python scripts/validate.py --all
    python scripts/validate.py --pages 67-86
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "schema" / "page.schema.json"
CONFIG_PATH = ROOT / "config" / "pages.json"
PAGES_DIR = ROOT / "data" / "pages"

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

POEM_KEYS = {"رقم_الصفحة", "العنوان", "أقسام", "مدخل", "استكمال_من_السابقة", "الأبيات", "خاتمة", "يتبع"}
VERSE_KEYS = {"رقم_البيت", "البيت", "يشمل_الأبيات", "الشرح_اللغوي", "الشاهد_الشعري", "الشواهد_الشعرية", "المعنى"}
TEXT_KEYS = {"رقم_الصفحة", "العنوان", "النص", "الحواشي"}

_schema: dict | None = None
_validator: Draft202012Validator | None = None


def get_validator() -> Draft202012Validator:
    global _schema, _validator
    if _validator is None:
        _schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        _validator = Draft202012Validator(_schema)
    return _validator


def to_int(value: Any) -> int | None:
    """تحويل الأرقام العربية/الهندية أو النصية إلى int."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        s = value.strip().translate(_ARABIC_DIGITS)
        s = re.sub(r"[()\[\]{}،,.\s]", "", s)
        m = re.fullmatch(r"-?\d+", s)
        if m:
            return int(m.group(0))
    return None


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    s = str(value).replace("\r\n", "\n").replace("\r", "\n")
    s = "\n".join(line.strip() for line in s.split("\n"))
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def clean_witness(w: Any) -> dict | None:
    if not isinstance(w, dict):
        return None
    out: dict[str, Any] = {}
    q = clean_text(w.get("القائل") or w.get("قائل") or "")
    if q:
        out["القائل"] = q
    a = clean_text(w.get("الشطر_الأول") or w.get("الشطر_الأول_للشاهد") or "")
    b = clean_text(w.get("الشطر_الثاني") or w.get("الشطر_الثاني_للشاهد") or "")
    if not a and not b:
        return None
    out["الشطر_الأول"] = a
    out["الشطر_الثاني"] = b
    return out


def sanitize_model_poem(parsed: Any) -> tuple[dict, list[str]]:
    """تنظيف مخرجات النموذج لصفحة لزومية (قبل إضافة حقول الترويسة)."""
    notes: list[str] = []
    if not isinstance(parsed, dict):
        raise ValueError("المخرج ليس كائن JSON")
    src = dict(parsed)
    # ترتيب المفاتيح
    out: dict[str, Any] = {}
    out["رقم_الصفحة"] = to_int(src.get("رقم_الصفحة", src.get("رقم_صفحة")))
    title = src.get("العنوان", src.get("عنوان"))
    if isinstance(title, list):
        title = " ".join(str(t) for t in title)
    out["العنوان"] = clean_text(title) or None

    sections = src.get("أقسام")
    if isinstance(sections, str):
        sections = [sections]
    if isinstance(sections, list):
        secs = [clean_text(s) for s in sections if clean_text(s)]
        if secs:
            out["أقسام"] = secs

    intro = clean_text(src.get("مدخل"))
    if intro:
        out["مدخل"] = intro

    cont = src.get("استكمال_من_السابقة")
    if isinstance(cont, str):
        cont = {"الشرح_اللغوي": cont}
    if isinstance(cont, dict):
        c: dict[str, Any] = {}
        for k in ("الشرح_اللغوي", "المعنى"):
            v = clean_text(cont.get(k))
            if v:
                c[k] = v
        w = clean_witness(cont.get("الشاهد_الشعري"))
        if w:
            c["الشاهد_الشعري"] = w
        if c:
            out["استكمال_من_السابقة"] = c

    verses_in = src.get("الأبيات")
    if not isinstance(verses_in, list):
        raise ValueError("الأبيات ليست مصفوفة")
    verses_out: list[dict] = []
    for i, v in enumerate(verses_in):
        if not isinstance(v, dict):
            notes.append(f"الأبيات[{i}] ليس كائنًا")
            continue
        vv: dict[str, Any] = {}
        num = to_int(v.get("رقم_البيت", v.get("رقم")))
        vv["رقم_البيت"] = num
        bayt = v.get("البيت")
        if isinstance(bayt, list) and len(bayt) == 2:
            bayt = {"الشطر_الأول": bayt[0], "الشطر_الثاني": bayt[1]}
        if isinstance(bayt, str):
            bayt = {"الشطر_الأول": bayt, "الشطر_الثاني": ""}
        if not isinstance(bayt, dict):
            bayt = {}
        a = clean_text(bayt.get("الشطر_الأول", bayt.get("الصدر", "")))
        b = clean_text(bayt.get("الشطر_الثاني", bayt.get("العجز", "")))
        vv["البيت"] = {"الشطر_الأول": a, "الشطر_الثاني": b}
        incl = v.get("يشمل_الأبيات")
        if isinstance(incl, (int, str)):
            incl = [incl]
        if isinstance(incl, list):
            nums = [to_int(x) for x in incl]
            nums = [x for x in nums if x is not None]
            if len(nums) > 1:
                vv["يشمل_الأبيات"] = nums
        sharh = clean_text(v.get("الشرح_اللغوي", v.get("الشرح", "")))
        if sharh:
            vv["الشرح_اللغوي"] = sharh
        w = clean_witness(v.get("الشاهد_الشعري"))
        if w:
            vv["الشاهد_الشعري"] = w
        ws = v.get("الشواهد_الشعرية")
        if isinstance(ws, list):
            cleaned = [cw for cw in (clean_witness(x) for x in ws) if cw]
            if cleaned:
                vv["الشواهد_الشعرية"] = cleaned
        maana = clean_text(v.get("المعنى"))
        if maana:
            vv["المعنى"] = maana
        # حذف الحقول الاختيارية الفارغة
        for k in ("يشمل_الأبيات",):
            if k in vv and not vv[k]:
                vv.pop(k)
        verses_out.append(vv)
    out["الأبيات"] = verses_out

    khatima = clean_text(src.get("خاتمة"))
    if khatima:
        out["خاتمة"] = khatima
    if src.get("يتبع") is True:
        out["يتبع"] = True
    # التقاط أي مفاتيح غير متوقعة للتنبيه فقط
    extra = set(src) - POEM_KEYS - {"رقم_صفحة", "عنوان", "الشرح", "الصدر", "العجز"}
    if extra:
        notes.append("مفاتيح زائدة أُهملت: " + ", ".join(sorted(map(str, extra))))
    return out, notes


def sanitize_model_text(parsed: Any) -> tuple[dict, list[str]]:
    notes: list[str] = []
    if not isinstance(parsed, dict):
        raise ValueError("المخرج ليس كائن JSON")
    src = dict(parsed)
    out: dict[str, Any] = {}
    out["رقم_الصفحة"] = to_int(src.get("رقم_الصفحة"))
    title = clean_text(src.get("العنوان"))
    out["العنوان"] = title or None
    text = clean_text(src.get("النص", src.get("النص_الكامل", "")))
    out["النص"] = text
    notes_in = src.get("الحواشي")
    if isinstance(notes_in, str):
        notes_in = [notes_in]
    if isinstance(notes_in, list):
        notes_out = [clean_text(n) for n in notes_in if clean_text(n)]
        if notes_out:
            out["الحواشي"] = notes_out
    extra = set(src) - TEXT_KEYS
    if extra:
        notes.append("مفاتيح زائدة أُهملت: " + ", ".join(sorted(map(str, extra))))
    return out, notes


def attach_meta(record: dict, pdf_page: int, kind: str) -> dict:
    """إضافة حقول الترويسة وترتيب المفاتيح."""
    out: dict[str, Any] = {"رقم_صفحة_PDF": pdf_page}
    if kind == "placeholder":
        out.update(record)
        return out
    out["رقم_الصفحة"] = record.get("رقم_الصفحة")
    out["نوع_الصفحة"] = kind
    for k, v in record.items():
        if k == "رقم_الصفحة":
            continue
        out[k] = v
    return out


def validate_record(rec: dict, cfg_rec: dict | None = None, *, model_stage: bool = False) -> dict:
    """يجمع أخطاء المخطط (errors) والتحذيرات (warnings)."""
    errors: list[str] = []
    warnings: list[str] = []
    v = get_validator()
    for err in sorted(v.iter_errors(rec), key=lambda e: list(e.path)):
        path = ".".join(str(p) for p in err.path) or "(root)"
        errors.append(f"{path}: {err.message}")
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings}

    typ = rec.get("نوع_الصفحة")
    pdf_page = rec.get("رقم_صفحة_PDF")
    if cfg_rec:
        expected_type = cfg_rec.get("type")
        if typ != expected_type:
            errors.append(f"نوع_الصفحة={typ!r} لا يطابق الخريطة {expected_type!r}")
        exp_printed = cfg_rec.get("printed_page")
        if exp_printed is not None and typ != "placeholder":
            if rec.get("رقم_الصفحة") != exp_printed:
                warnings.append(f"رقم_الصفحة={rec.get('رقم_الصفحة')} والمتوقع {exp_printed}")
    if typ == "لزومية":
        verses = rec.get("الأبيات", [])
        numbers = [v.get("رقم_البيت") for v in verses]
        if any(n is None for n in numbers):
            errors.append("رقم بيت غير صالح (None) في الأبيات")
        else:
            for a, b in zip(numbers, numbers[1:]):
                if b != a + 1:
                    warnings.append(f"تسلسل أرقام الأبيات غير متتابع: {a} ثم {b}")
            if len(set(numbers)) != len(numbers):
                errors.append("أرقام أبيات مكررة داخل الصفحة")
        # الأبيات المشمولة بشرح مجموعة سابقة (يشمل_الأبيات) لا يُشترط أن يكون لها شرح مستقل.
        page_nums = {n for n in numbers if n is not None}
        group_covered: set[int] = set()
        last_covered = False
        for i, v in enumerate(verses):
            num = v.get("رقم_البيت")
            b = v.get("البيت", {})
            if not b.get("الشطر_الأول") or not b.get("الشطر_الثاني"):
                errors.append(f"الأبيات[{i}]: شطر فارغ")
            incl_here = v.get("يشمل_الأبيات") or []
            own_group = bool(incl_here) and num in incl_here
            covered = num in group_covered or own_group
            if not covered and not any(k in v for k in ("الشرح_اللغوي", "المعنى", "الشاهد_الشعري", "الشواهد_الشعرية")):
                warnings.append(f"الأبيات[{i}]: لا شرح ولا معنى (قد يكون بيتًا بلا شرح؟)")
            # تسجيل التغطية للبيت الحالي وما يليه من مجموعة
            if incl_here:
                if num != incl_here[0]:
                    warnings.append(f"الأبيات[{i}]: يشمل_الأبيات {incl_here} لا يبدأ برقم البيت {num}")
                if incl_here[-1] - incl_here[0] + 1 != len(incl_here):
                    warnings.append(f"الأبيات[{i}]: يشمل_الأبيات غير متتابع {incl_here}")
                missing = [x for x in incl_here if x not in page_nums]
                if missing:
                    warnings.append(f"الأبيات[{i}]: يشمل_الأبيات يشير إلى أرقام غير ظاهرة في الصفحة: {missing}")
                group_covered.update(incl_here)
            last_covered = covered
        if verses and not last_covered and not any(k in verses[-1] for k in ("الشرح_اللغوي", "المعنى")):
            warnings.append("البيت الأخير بلا شرح ولا معنى")
        if not verses and not rec.get("استكمال_من_السابقة"):
            warnings.append("صفحة لزومية بلا أبيات وبلا استكمال")
    elif typ in ("مقدمة_المحقق", "مقدمة_المؤلف", "فهرس", "نشرة_ناشر"):
        txt = rec.get("النص", "")
        if len(txt.strip()) < 10:
            warnings.append("النص قصير جدًا")
    elif typ == "placeholder":
        if not rec.get("placeholder"):
            errors.append("placeholder يجب أن يكون true")
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def validate_page_file(pdf_page: int, cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    path = PAGES_DIR / f"page_{pdf_page:04d}.json"
    if not path.exists():
        return {"ok": False, "errors": ["ملف الصفحة غير موجود"], "warnings": []}
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "errors": [f"JSON غير صالح: {e}"], "warnings": []}
    return validate_record(rec, cfg["pages"].get(str(pdf_page)))


def parse_page_spec(spec: str) -> list[int]:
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
    ap.add_argument("--pages", help="مثال: 67-86 أو 115,116")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    if args.all:
        pages = [int(k) for k in cfg["pages"]]
    elif args.pages:
        pages = parse_page_spec(args.pages)
    else:
        ap.error("حدد --pages أو --all")
    bad = 0
    warn = 0
    missing = 0
    for p in pages:
        typ = cfg["pages"][str(p)]["type"]
        if typ == "placeholder":
            continue
        res = validate_page_file(p, cfg)
        if res["errors"]:
            bad += 1
            print(f"[INVALID] PDF {p}: {'; '.join(res['errors'][:4])}")
        if res["warnings"]:
            warn += 1
            if args.verbose or res["errors"]:
                print(f"[warn] PDF {p}: {'; '.join(res['warnings'][:4])}")
        if not res["ok"] and res["errors"] == ["ملف الصفحة غير موجود"]:
            missing += 1
    print(f"checked={len([p for p in pages if cfg['pages'][str(p)]['type'] != 'placeholder'])} invalid={bad} warnings={warn} missing={missing}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
