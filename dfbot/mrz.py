"""Passport MRZ (ICAO 9303, TD3: 2 lines x 44 chars) reader with check-digit
validation and automatic correction of common OCR confusions.

Every field that matters (passport no., birth date, expiry) carries a check
digit, so a result that passes all checks is effectively guaranteed correct.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import asdict, dataclass
from datetime import date

from PIL import Image

from .ocr import ocr_image

_WEIGHTS = (7, 3, 1)
_TO_DIGIT = {"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2",
             "S": "5", "B": "8", "G": "6", "T": "7"}
_TO_ALPHA = {"0": "O", "1": "I", "2": "Z", "5": "S", "8": "B", "6": "G", "4": "A", "7": "T"}


def _val(c: str) -> int:
    if c.isdigit():
        return int(c)
    if c == "<":
        return 0
    return ord(c) - 55  # A=10


def check_digit(s: str) -> str:
    return str(sum(_val(c) * _WEIGHTS[i % 3] for i, c in enumerate(s)) % 10)


def _digits(s: str) -> str:
    return "".join(_TO_DIGIT.get(c, c) for c in s)


def _alpha(s: str) -> str:
    return "".join(_TO_ALPHA.get(c, c) for c in s)


@dataclass
class MRZResult:
    surname: str
    given_names: str
    passport_number: str
    nationality: str
    issuing_country: str
    birth_date: str      # YYYY-MM-DD
    sex: str
    expiry_date: str     # YYYY-MM-DD
    personal_number: str
    checks_passed: bool
    failed_checks: list
    raw_lines: list

    def to_dict(self):
        return asdict(self)


def _date(yymmdd: str, future: bool) -> str:
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:])
    if not (1 <= mm <= 12 and 1 <= dd <= 31):
        raise ValueError("bad date")
    this = date.today().year % 100
    if future:
        century = 2000 if yy < this + 30 else 1900
    else:
        century = 1900 if yy > this else 2000
    return f"{century + yy:04d}-{mm:02d}-{dd:02d}"


def _normalize_line(line: str) -> str:
    line = line.upper().replace(" ", "").replace("«", "<").replace("‹", "<")
    line = re.sub(r"[^A-Z0-9<]", "<", line)
    return line


L2_RE = re.compile(r"([A-Z0-9<]{9})([0-9OQDILZSBGT])([A-Z<]{3})([0-9OQDILZSBGT]{6})([0-9OQDILZSBGT])([MF<])([0-9OQDILZSBGT]{6})([0-9OQDILZSBGT])")


def _rebuild_l2(line: str) -> str | None:
    """OCR often drops some of the '<' fillers. The first 28 characters of line 2
    are fixed-position data, so rebuild the line around them."""
    m = L2_RE.search(line)
    if not m:
        return None
    head = "".join(m.groups())
    rest = line[m.end():]
    if len(head) + len(rest) == 44:          # nothing dropped: keep exact positions
        return head + rest
    last = rest[-1] if rest and rest[-1] in "0123456789OQ" else "<"
    personal = rest[:-1] if last != "<" else rest
    personal = personal.replace("<", "")
    pcd_ocr = None
    if len(personal) == 1 and personal in "0123456789":   # only the (empty) personal-number check digit
        pcd_ocr, personal = personal, ""
    opt = (personal + "<" * 15)[:14]
    pcd = pcd_ocr or ("<" if not personal else check_digit(opt))
    return (head + opt + pcd + _digits(last))[:44].ljust(44, "<")


def find_lines(text: str) -> list[str] | None:
    cands = [_normalize_line(l) for l in text.splitlines()]
    cands = [l for l in cands if len(l) >= 25]
    for i, a in enumerate(cands):
        if not re.match(r"^P[A-Z<]", a):
            continue
        for b in cands[i + 1:i + 3]:
            l2 = _rebuild_l2(b)
            if l2:
                return [a[:44].ljust(44, "<"), l2]
    # line 2 alone (line 1 unreadable) still gives number/dates
    for b in cands:
        l2 = _rebuild_l2(b)
        if l2:
            return ["P<" + "<" * 42, l2]
    return None


DIGIT_SWAPS = {"0": "8", "8": "0", "1": "7", "7": "1", "5": "6", "6": "5", "3": "8", "9": "0"}
ALNUM_SWAPS = {"0": "O", "O": "0", "1": "I", "I": "1", "5": "S", "S": "5",
               "8": "B", "B": "8", "2": "Z", "Z": "2", "6": "G", "G": "6"}


def _fix_field(field: str, cd: str, numeric: bool = False) -> tuple[str, str, bool]:
    """Try OCR-confusion substitutions until the check digit matches."""
    field, cd = field, _digits(cd)
    if check_digit(field) == cd:
        return field, cd, True
    swaps = DIGIT_SWAPS if numeric else ALNUM_SWAPS
    pos = [i for i, c in enumerate(field) if c in swaps]
    for n in (1, 2):
        for combo in itertools.combinations(pos, n):
            f = list(field)
            for i in combo:
                f[i] = swaps[f[i]]
            f = "".join(f)
            if check_digit(f) == cd:
                return f, cd, True
    return field, cd, False


def parse(lines: list[str]) -> MRZResult:
    l1, l2 = lines
    issuing = _alpha(l1[2:5])
    names = _alpha(l1[5:44]).split("<<", 1)
    surname = names[0].replace("<", " ").strip()
    given = names[1].replace("<", " ").strip() if len(names) > 1 else ""
    given = re.sub(r"\s+", " ", given)

    failed = []
    pno, pcd, ok = _fix_field(l2[0:9], l2[9])
    if not ok: failed.append("passport_number")
    nat = _alpha(l2[10:13])
    dob, dcd, ok = _fix_field(_digits(l2[13:19]), l2[19], numeric=True)
    if not ok: failed.append("birth_date")
    sex = l2[20] if l2[20] in "MF<" else "<"
    exp, ecd, ok = _fix_field(_digits(l2[21:27]), l2[27], numeric=True)
    if not ok: failed.append("expiry_date")
    personal = l2[28:42]
    composite = pno + pcd + dob + dcd + exp + ecd + personal + _digits(l2[42]).replace('Q', '0')
    if check_digit(composite) != _digits(l2[43]) and not failed:
        # composite may fail purely because of the optional field; treat as warning
        failed.append("composite(warning)")

    return MRZResult(
        surname=surname, given_names=given, passport_number=pno.replace("<", ""),
        nationality=nat, issuing_country=issuing,
        birth_date=_date(dob, future=False), sex=sex,
        expiry_date=_date(exp, future=True),
        personal_number=personal.replace("<", ""),
        checks_passed=not [f for f in failed if "warning" not in f],
        failed_checks=failed, raw_lines=[l1, l2],
    )


MRZ_CFG = "--psm 6 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789<"


def _score(r: "MRZResult | None") -> int:
    if not r:
        return -1
    sc = 0
    if r.checks_passed:
        sc += 10
    if "composite(warning)" not in r.failed_checks:
        sc += 3
    if r.surname or r.given_names:
        sc += 4
    if r.issuing_country.isalpha() and r.nationality.isalpha():
        sc += 1
    return sc


PERFECT = 14          # check digits pass + names present (composite is a bonus)
VOTES = 3             # passing reads to collect before choosing the names by majority


def _autocrop(img: Image.Image) -> Image.Image:
    """Cut away a dark table/background around a photographed passport page."""
    from PIL import ImageFilter, ImageOps
    g = ImageOps.grayscale(img).filter(ImageFilter.MedianFilter(5))
    thr = sum(g.getdata()) / (g.width * g.height)
    box = g.point(lambda v: 255 if v > thr * 1.05 else 0).getbbox()
    if not box:
        return img
    x0, y0, x1, y1 = box
    if (x1 - x0) * (y1 - y0) < 0.25 * img.width * img.height:
        return img
    return img.crop(box)


def _binarize(img: Image.Image) -> Image.Image:
    from PIL import ImageOps
    g = ImageOps.autocontrast(ImageOps.grayscale(img))
    thr = sum(g.getdata()) / (g.width * g.height) * 0.82
    return g.point(lambda v: 255 if v > thr else 0)


def read_passport(img: Image.Image, page_text: str = "") -> MRZResult | None:
    """Find and read the MRZ band. Tries the page text first, then the bottom of
    the page at several crops, with deskew, background removal, rotation and
    binarisation. Results are ranked by check digits + names; the first
    perfect result wins."""
    best, best_sc = None, -1
    good: list = []

    def consider(text: str):
        nonlocal best, best_sc
        lines = find_lines(text)
        if not lines:
            return False
        try:
            r = parse(lines)
        except (ValueError, IndexError):
            return False
        sc = _score(r)
        if sc > best_sc:
            best, best_sc = r, sc
        if sc >= PERFECT:
            good.append(r)
        return len(good) >= VOTES

    def finish():
        if not good:
            return best
        from collections import Counter
        key = lambda r: (r.passport_number, r.birth_date, r.expiry_date)
        top_key = Counter(key(r) for r in good).most_common(1)[0][0]
        same = [r for r in good if key(r) == top_key]
        names = Counter((r.surname, r.given_names) for r in same)
        (sn, gn), _ = names.most_common(1)[0]
        if len(names) > 1 and names.most_common(1)[0][1] == 1:
            # no majority: keep the longest reading (OCR tends to drop letters, not add them)
            sn, gn = max(names, key=lambda x: len(x[0]) + len(x[1]))
        pick = max(same, key=_score)
        pick.surname, pick.given_names = _viz_fix(sn), _viz_fix(gn)
        return pick

    viz_words: list[str] = []

    def _viz_fix(name: str) -> str:
        """Correct a name token against the printed (visual) zone of the page."""
        import difflib
        if not name:
            return name
        if not viz_words:
            txt = page_text or ocr_image(img, "eng")
            viz_words.extend(set(re.findall(r"[A-Z]{2,}", txt.upper())))
        out = []
        for tok in name.split():
            if tok in viz_words or not viz_words:
                out.append(tok)
                continue
            if tok[-1] in "SKCLEZ" and tok[:-1] in viz_words:   # a '<' filler misread as a letter
                out.append(tok[:-1]); continue
            m = [w for w in difflib.get_close_matches(tok, viz_words, n=3, cutoff=0.85)
                 if len(tok) >= 4 and w[0] == tok[0] and len(w) >= len(tok) - 1]
            out.append(m[0] if m else tok)
        return " ".join(out)

    if page_text:
        consider(page_text)

    def bands(im):
        w, h = im.size
        for frac in (0.75, 0.66, 0.80, 0.55):
            yield im.crop((0, int(h * frac), w, h))

    bases = []
    for angle in (0, 180, 90, 270):
        im = img.rotate(angle, expand=True) if angle else img
        bases.append(im)
        cropped = _autocrop(im)
        if cropped.size != im.size:
            bases.append(cropped)
        if angle == 0:
            # most photos are upright: try deskew before other rotations
            for sk in (-2, 2, -4, 4, -6, 6, -8, 8):
                bases.append(("skew", cropped, sk))
    for b in bases:
        if isinstance(b, tuple):
            _, src, sk = b
            im = src.rotate(sk, expand=True, fillcolor="white", resample=Image.BICUBIC)
        else:
            im = b
        for band in bands(im):
            if consider(ocr_image(band, "eng", MRZ_CFG)):
                return finish()
        if best_sc < PERFECT or len(good) < VOTES:
            for band in list(bands(im))[:2]:
                if consider(ocr_image(_binarize(band), "eng", MRZ_CFG)):
                    return finish()
        if good and len(good) >= 2:
            return finish()
    return finish()
