#!/usr/bin/env python3
"""تحويل صفحات PDF إلى صور جاهزة للنماذج.

أمثلة:
    python scripts/render.py --pages 115 --dpi 150
    python scripts/render.py --range 67-397 --dpi 150
    python scripts/render.py --pages 115 --dpi 150 --mode gray --format png
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PDF = ROOT / "luzoom.pdf"
DEFAULT_OUT = ROOT / "work" / "pages"


def parse_pages(spec: str | None, range_spec: str | None) -> list[int]:
    pages: list[int] = []
    if spec:
        for part in spec.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                a, b = part.split("-", 1)
                pages.extend(range(int(a), int(b) + 1))
            else:
                pages.append(int(part))
    if range_spec:
        a, b = range_spec.split("-", 1)
        pages.extend(range(int(a), int(b) + 1))
    return sorted(set(pages))


def render_page(doc: pymupdf.Document, page_no: int, dpi: int = 150, mode: str = "gray", sharpen: bool = False) -> Image.Image:
    page = doc[page_no - 1]
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB)
    im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    if mode == "gray":
        im = ImageOps.grayscale(im)
        im = ImageOps.autocontrast(im, cutoff=1)
    elif mode == "auto":
        gray = ImageOps.autocontrast(ImageOps.grayscale(im), cutoff=1)
        im = gray.convert("RGB")
    if sharpen:
        from PIL import ImageFilter

        im = im.filter(ImageFilter.SHARPEN)
    return im


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdf", default=str(DEFAULT_PDF))
    ap.add_argument("--pages", help="قائمة صفحات PDF مثل: 115 أو 1,5,115-117")
    ap.add_argument("--range", dest="range_spec", help="مدى صفحات مثل: 67-397")
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--mode", choices=["raw", "gray", "auto"], default="gray")
    ap.add_argument("--format", choices=["png", "jpeg", "jpg"], default="jpg")
    ap.add_argument("--quality", type=int, default=92)
    ap.add_argument("--sharpen", action="store_true")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args()

    pages = parse_pages(args.pages, args.range_spec)
    if not pages:
        ap.error("حدد --pages أو --range")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(args.pdf)
    for n in pages:
        if not 1 <= n <= doc.page_count:
            print(f"تخطّي صفحة خارج النطاق: {n}")
            continue
        im = render_page(doc, n, dpi=args.dpi, mode=args.mode, sharpen=args.sharpen)
        ext = "png" if args.format == "png" else "jpg"
        path = out_dir / f"page_{n:04d}.{ext}"
        if ext == "png":
            im.save(path, "PNG", optimize=True)
        else:
            im.save(path, "JPEG", quality=args.quality, optimize=True)
    print(f"rendered {len(pages)} page(s) -> {out_dir}")


if __name__ == "__main__":
    main()
