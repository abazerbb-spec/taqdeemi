"""Load any document (PDF / image) into page images + text.

PDFs with a text layer are read directly (100% accurate); scanned pages
and images go through Tesseract (Arabic + English) after light cleanup.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
import pytesseract
from PIL import Image, ImageFilter, ImageOps

import os
import shutil

def locate_tesseract() -> None:
    """Windows: find Tesseract in its default install folders even if it's not on PATH."""
    if shutil.which("tesseract"):
        return
    for _p in (r"C:\Program Files\Tesseract-OCR\tesseract.exe",
               r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
               os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
               os.path.expandvars(r"%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe")):
        if os.path.exists(_p):
            pytesseract.pytesseract.tesseract_cmd = _p
            return


locate_tesseract()

_STATE: dict = {}


def tesseract_ok(recheck: bool = False) -> bool:
    """True if the Tesseract program can be run."""
    if recheck:
        _STATE.clear()
        locate_tesseract()
    if "ok" not in _STATE:
        try:
            pytesseract.get_tesseract_version()
            _STATE["ok"] = True
            try:
                _STATE["langs"] = set(pytesseract.get_languages(config=""))
            except Exception:
                _STATE["langs"] = {"eng"}
        except Exception:
            _STATE["ok"] = False
            _STATE["langs"] = set()
    return _STATE["ok"]


def _lang(lang: str) -> str:
    have = _STATE.get("langs") or {"eng"}
    parts = [l for l in lang.split("+") if l in have]
    return "+".join(parts) or "eng"


IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
PDF_EXT = {".pdf"}
SUPPORTED = IMAGE_EXT | PDF_EXT


@dataclass
class LoadedDoc:
    path: Path
    pages: list[Image.Image] = field(default_factory=list)
    text: str = ""
    text_source: str = ""  # "pdf-text" | "ocr"


def _clean(img: Image.Image) -> Image.Image:
    img = ImageOps.exif_transpose(img).convert("L")
    # upscale small scans: tesseract likes ~300 dpi
    if img.width < 1600:
        f = 1600 / img.width
        img = img.resize((int(img.width * f), int(img.height * f)), Image.LANCZOS)
    img = ImageOps.autocontrast(img)
    return img.filter(ImageFilter.SHARPEN)


def ocr_image(img: Image.Image, lang: str = "eng+ara", config: str = "") -> str:
    if not tesseract_ok():
        return ""
    return pytesseract.image_to_string(_clean(img), lang=_lang(lang), config=config)


# ---------------- stronger reading ----------------
def orient(img: Image.Image) -> Image.Image:
    """Turn a sideways/upside-down scan upright using Tesseract's OSD (if installed)."""
    if not tesseract_ok() or "osd" not in _STATE.get("langs", set()):
        return img
    try:
        g = ImageOps.grayscale(img)
        if g.width > 1800:
            g = g.resize((1800, int(g.height * 1800 / g.width)))
        osd = pytesseract.image_to_osd(g, config="--psm 0 -c min_characters_to_try=10")
        import re as _re
        rot = int(_re.search(r"Rotate: (\d+)", osd).group(1))
        conf = float(_re.search(r"Orientation confidence: ([\d.]+)", osd).group(1))
        if rot and conf >= 1.5:
            return img.rotate(-rot, expand=True)
    except Exception:
        pass
    return img


def deskew(img: Image.Image, max_angle: float = 6.0) -> Image.Image:
    """Straighten small tilts (phone photos) with a projection-profile search."""
    try:
        import numpy as np
    except ImportError:
        return img
    g = ImageOps.grayscale(img)
    scale = 900 / max(g.size)
    if scale < 1:
        g = g.resize((int(g.width * scale), int(g.height * scale)))
    a = np.asarray(ImageOps.autocontrast(g), dtype=np.float32)
    ink = Image.fromarray(((a < a.mean() * 0.75) * 255).astype(np.uint8))
    best, best_sc = 0.0, -1.0
    for ang in [x / 2 for x in range(int(-max_angle * 2), int(max_angle * 2) + 1)]:
        rows = np.asarray(ink.rotate(ang, fillcolor=0), dtype=np.float32).sum(axis=1)
        sc = float(np.var(rows))
        if sc > best_sc:
            best, best_sc = ang, sc
    if abs(best) < 0.5:
        return img
    return img.rotate(best, expand=True, fillcolor="white", resample=Image.BICUBIC)


def adaptive(img: Image.Image, width: int = 2000, offset: int = 12) -> Image.Image:
    """Local-threshold binarisation: removes coloured security backgrounds, stamps and shadows."""
    import numpy as np
    g = ImageOps.grayscale(img)
    if g.width < width:
        g = g.resize((width, int(g.height * width / g.width)), Image.LANCZOS)
    a = np.asarray(g, dtype=np.float32)
    blur = np.asarray(g.filter(ImageFilter.BoxBlur(25)), dtype=np.float32)
    return Image.fromarray(np.where(a < blur - offset, 0, 255).astype(np.uint8))


def _conf_text(img: Image.Image, lang: str, config: str) -> tuple[str, float]:
    d = pytesseract.image_to_data(img, lang=_lang(lang), config=config, output_type=pytesseract.Output.DICT)
    if "ara" in _lang(lang) and sum(1 for w in d["text"] if re.search(r"[\u0600-\u06FF]", w)) >= 5:
        try:
            from .arabic_digits import fix_line_tokens
            for i, v in fix_line_tokens(img, d).items():
                d["text"][i] = v
        except Exception:
            pass
    confs = [float(c) for c, w in zip(d["conf"], d["text"]) if w.strip() and float(c) >= 0]
    lines: dict = {}
    for i, w in enumerate(d["text"]):
        if w.strip():
            lines.setdefault((d["block_num"][i], d["par_num"][i], d["line_num"][i]), []).append(w)
    text = "\n".join(" ".join(v) for v in lines.values())
    return text, (sum(confs) / len(confs) if confs else 0.0) * min(1.0, len(confs) / 25)


def ocr_strong(img: Image.Image, lang: str = "eng+ara") -> str:
    """Two complementary passes (clean grayscale page + background-removed text block);
    the higher-confidence pass comes first, the other is appended for extra recall."""
    if not tesseract_ok():
        return ""
    img = deskew(orient(img))
    try:
        t1, c1 = _conf_text(_clean(img), lang, "--psm 3")
        t2, c2 = _conf_text(adaptive(img), lang, "--psm 6")
    except Exception:
        return ocr_image(img, lang)
    first, second = (t1, t2) if c1 >= c2 else (t2, t1)
    return first + "\n\n" + second


def pdf_pages(path: Path, dpi: int = 300) -> list[Image.Image]:
    out = []
    with pymupdf.open(path) as doc:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi)
            out.append(Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB"))
    return out


def load(path: str | Path, lang: str = "eng+ara") -> LoadedDoc:
    path = Path(path)
    ext = path.suffix.lower()
    doc = LoadedDoc(path=path)
    if ext in PDF_EXT:
        with pymupdf.open(path) as pdf:
            native = "\n".join(p.get_text() for p in pdf)
        doc.pages = pdf_pages(path)
        if len(re.sub(r"\s+", "", native)) > 80:
            doc.text, doc.text_source = native, "pdf-text"
            return doc
    elif ext in IMAGE_EXT:
        doc.pages = [ImageOps.exif_transpose(Image.open(path)).convert("RGB")]
    else:
        raise ValueError(f"Unsupported file type: {path.name}")
    if tesseract_ok():
        doc.text = "\n".join(ocr_strong(p, lang) for p in doc.pages[:4])
        doc.text_source = "ocr"
    else:
        doc.text, doc.text_source = "", "none"
    return doc
