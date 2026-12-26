"""Arabic-Indic digit reader (٠١٢٣٤٥٦٧٨٩).

Tesseract's Arabic model misreads Arabic-Indic digits badly (e.g. '٢٠١٨' -> 'PVA').
This module re-reads suspicious tokens glyph by glyph: it splits the token into
connected components and matches each one against digit templates rendered from
the fonts available on the machine (Windows Arabic fonts are used when present).
"""
from __future__ import annotations

import os
import re
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

DIGITS = "٠١٢٣٤٥٦٧٨٩"
SIZE = (20, 28)  # w, h of normalised glyphs

FONT_CANDIDATES = [
    # Windows
    r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\times.ttf", r"C:\Windows\Fonts\tahoma.ttf",
    r"C:\Windows\Fonts\trado.ttf", r"C:\Windows\Fonts\simpo.ttf", r"C:\Windows\Fonts\arabtype.ttf",
    r"C:\Windows\Fonts\majalla.ttf", r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\calibri.ttf",
    # macOS
    "/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf",
    # Linux
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
]


def _norm(mask: np.ndarray) -> np.ndarray:
    ys, xs = np.nonzero(mask)
    if not len(ys):
        return np.zeros(SIZE[::-1], dtype=np.float32)
    crop = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = crop.shape
    s = max(h / SIZE[1], w / SIZE[0])           # keep aspect ratio, centre in the box
    nh, nw = max(1, int(round(h / s))), max(1, int(round(w / s)))
    im = Image.fromarray((crop * 255).astype(np.uint8)).resize((nw, nh), Image.BILINEAR)
    box = Image.new("L", SIZE, 0)
    box.paste(im, ((SIZE[0] - nw) // 2, (SIZE[1] - nh) // 2))
    v = np.asarray(box, dtype=np.float32) / 255.0
    v -= v.mean()
    n = np.linalg.norm(v)
    return v / n if n else v


@lru_cache(None)
def templates() -> list[tuple[str, np.ndarray, float]]:
    out = []
    for path in FONT_CANDIDATES:
        if not os.path.exists(path):
            continue
        try:
            font = ImageFont.truetype(path, 72)
        except Exception:
            continue
        for d in DIGITS + "/-" + "0123456789":
            if d == "٠":
                continue                       # zero is a small dot: handled by size
            im = Image.new("L", (120, 140), 0)
            ImageDraw.Draw(im).text((20, 10), d, font=font, fill=255)
            a = np.asarray(im) > 128
            if a.sum() < 30:
                continue                       # font has no glyph for this digit
            ys, xs = np.nonzero(a)
            aspect = (xs.max() - xs.min() + 1) / (ys.max() - ys.min() + 1)
            out.append((d, _norm(a), aspect))
    return out


def _components(mask: np.ndarray) -> list[tuple[int, int, int, int, np.ndarray]]:
    """4-connected components -> (x0, y0, x1, y1, submask). Small images only."""
    try:
        from scipy import ndimage
        lab, n = ndimage.label(mask)
        objs = ndimage.find_objects(lab)
        return [(s[1].start, s[0].start, s[1].stop, s[0].stop, lab[s] == i + 1) for i, s in enumerate(objs)]
    except ImportError:
        pass
    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    comps = []
    for y in range(h):
        for x in range(w):
            if mask[y, x] and not seen[y, x]:
                stack, pts = [(y, x)], []
                seen[y, x] = True
                while stack:
                    cy, cx = stack.pop()
                    pts.append((cy, cx))
                    for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                        if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                            seen[ny, nx] = True
                            stack.append((ny, nx))
                ys = [p[0] for p in pts]
                xs = [p[1] for p in pts]
                x0, y0, x1, y1 = min(xs), min(ys), max(xs) + 1, max(ys) + 1
                sub = np.zeros((y1 - y0, x1 - x0), dtype=bool)
                for py, px in pts:
                    sub[py - y0, px - x0] = True
                comps.append((x0, y0, x1, y1, sub))
    return comps


def read_token(img: Image.Image, line_height: int | None = None) -> tuple[str, float]:
    """Read one token image as Arabic-Indic digits. Returns (digits, score 0..1)."""
    tpl = templates()
    if not tpl:
        return "", 0.0
    g = ImageOps.grayscale(img)
    if g.height < 60:
        f = 60 / g.height
        g = g.resize((max(1, int(g.width * f)), 60), Image.BICUBIC)
    a = np.asarray(g, dtype=np.float32)
    ink = a < (a.mean() - 0.35 * a.std() if a.std() > 10 else a.mean() * 0.8)
    comps = [c for c in _components(ink) if (c[2] - c[0]) * (c[3] - c[1]) >= 6]
    if not comps:
        return "", 0.0
    H = line_height or max(c[3] - c[1] for c in comps)
    comps.sort(key=lambda c: c[0])            # digits read left -> right
    out, scores = [], []
    for x0, y0, x1, y1, sub in comps:
        h, w = y1 - y0, x1 - x0
        if h < 0.25 * H and w > 1.6 * h:          # short horizontal bar = dash
            out.append("-")
            scores.append(0.9)
            continue
        if h < 0.38 * H and w < 0.45 * H:         # small round blob = zero (٠)
            if h < 0.08 * H:
                continue                            # speck of noise
            out.append("٠")
            scores.append(0.9)
            continue
        v = _norm(sub)
        aspect = w / h
        best, best_s = "", -1.0
        for d, t, ta in tpl:
            s = float((v * t).sum()) - 0.25 * abs(np.log((aspect + 1e-3) / (ta + 1e-3)))
            if s > best_s:
                best, best_s = d, s
        out.append(best)
        scores.append(best_s)
    if sum(1 for c in out if c in "0123456789") > sum(1 for c in out if c in DIGITS[1:]):
        return "", 0.0                       # these are Latin digits: leave Tesseract's reading
    out = [c if c not in "0123456789" else DIGITS[int(c)] for c in out]
    return "".join(out), float(np.mean(scores)) if scores else 0.0


SUSPECT = re.compile(r"[A-Za-z0-9٠-٩<>|.]")


def fix_line_tokens(page: Image.Image, data: dict) -> dict[int, str]:
    """Given Tesseract image_to_data for an Arabic page, re-read tokens that look like
    mangled Arabic-Indic numbers. Returns {word_index: corrected_text}."""
    fixes = {}
    lines: dict = {}
    for i, t in enumerate(data["text"]):
        if t.strip():
            lines.setdefault((data["block_num"][i], data["par_num"][i], data["line_num"][i]), []).append(t)
    arabic_line = {k: sum(1 for w in v if re.search(r"[\u0600-\u06FF]", w)) / len(v) >= 0.4 for k, v in lines.items()}
    heights = [h for h, t in zip(data["height"], data["text"]) if t.strip()]
    line_h = int(np.median(heights)) if heights else None
    for i, t in enumerate(data["text"]):
        t = t.strip()
        if not t or len(t) > 12 or not SUSPECT.search(t):
            continue
        if not arabic_line.get((data["block_num"][i], data["par_num"][i], data["line_num"][i])):
            continue                                # only inside Arabic lines
        if re.fullmatch(r"[A-Za-z]{3,}", t) and not re.search(r"[PVAYro]", t):
            continue                                # a real Latin word
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        pad = max(2, h // 6)
        crop = page.crop((max(0, x - pad), max(0, y - pad), x + w + pad, y + h + pad))
        digits, score = read_token(crop, line_h)
        if digits and score >= 0.55 and 1 <= len(digits) <= 10:
            fixes[i] = digits
    return fixes
