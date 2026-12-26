"""Turn source files into upload-ready files:
- every document becomes a single PDF (images are wrapped)
- a translation is appended after its original in the same PDF
- files are shrunk until they are under the size limit (default 5 MB)
"""
from __future__ import annotations

import io
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

from .ocr import IMAGE_EXT, pdf_pages


def _images_to_pdf(images: list[Image.Image], out: Path, quality: int, max_side: int) -> None:
    doc = pymupdf.open()
    for img in images:
        im = img.convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=quality, optimize=True)
        page = doc.new_page(width=im.width * 72 / 150, height=im.height * 72 / 150)
        page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(out, garbage=4, deflate=True)
    doc.close()


def _source_images(path: Path) -> list[Image.Image]:
    if path.suffix.lower() in IMAGE_EXT:
        return [ImageOps.exif_transpose(Image.open(path)).convert("RGB")]
    return pdf_pages(path, dpi=200)


def build_pdf(sources: list[Path], out: Path, max_mb: float = 5.0) -> dict:
    """Merge sources (original first, then translation) into one PDF <= max_mb."""
    out.parent.mkdir(parents=True, exist_ok=True)
    limit = max_mb * 1024 * 1024 * 0.97

    # 1) If everything is already PDF and small, merge losslessly
    if all(s.suffix.lower() == ".pdf" for s in sources):
        merged = pymupdf.open()
        for s in sources:
            with pymupdf.open(s) as d:
                merged.insert_pdf(d)
        merged.save(out, garbage=4, deflate=True)
        merged.close()
        if out.stat().st_size <= limit:
            return {"file": str(out), "bytes": out.stat().st_size, "method": "lossless"}

    # 2) Rasterise and recompress, stepping quality down until it fits
    images = [img for s in sources for img in _source_images(s)]
    for max_side, q in [(2400, 85), (2000, 80), (1800, 72), (1600, 65), (1400, 58), (1200, 50)]:
        _images_to_pdf(images, out, q, max_side)
        if out.stat().st_size <= limit:
            return {"file": str(out), "bytes": out.stat().st_size, "method": f"jpeg q{q} {max_side}px"}
    return {"file": str(out), "bytes": out.stat().st_size, "method": "TOO_LARGE",
            "warning": f"Still over {max_mb} MB — rescan at lower resolution"}


def build_jpg(source: Path, out: Path, max_mb: float = 5.0) -> dict:
    """Passport photo pages are sometimes requested as an image."""
    img = _source_images(source)[0]
    for max_side, q in [(2400, 90), (2000, 85), (1600, 80), (1200, 75)]:
        im = img.copy()
        im.thumbnail((max_side, max_side))
        im.save(out, "JPEG", quality=q, optimize=True)
        if out.stat().st_size <= max_mb * 1024 * 1024 * 0.97:
            break
    return {"file": str(out), "bytes": out.stat().st_size}
