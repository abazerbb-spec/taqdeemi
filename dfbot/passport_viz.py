"""Read the printed (visual) zone of a passport and cross-check it with the MRZ.

The MRZ gives name / number / birth / expiry with check digits. The printed zone
adds what the MRZ doesn't carry: Arabic full name, national number, place of
birth, date & place of issue. Field logic follows the country profile in
knowledge/passports.json (Sudan first).
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta

from PIL import Image

from . import arabic, kb
from .ocr import _lang, adaptive, tesseract_ok

LABEL_WORDS = {"جواز", "سفر", "السودان", "جمهورية", "جمهوريه", "الاسم", "الكامل", "رقم", "الجواز", "الجنسية", "مكان",
               "الميلاد", "تاريخ", "الاصدار", "الإصدار", "انتهاء", "الصلاحية", "توقيع", "حامل", "الجنس", "الوطني", "نوع", "رمز", "القطر"}


def _texts(img: Image.Image) -> list[str]:
    import pytesseract
    if not tesseract_ok():
        return []
    w, h = img.size
    out = []
    bin_full = adaptive(img)
    bin_right = adaptive(img.crop((int(w * 0.24), 0, w, int(h * 0.74))))
    for im, psm in ((bin_full, 6), (bin_right, 6), (bin_right, 11)):
        try:
            out.append(arabic.digits(pytesseract.image_to_string(im, lang=_lang("eng+ara"), config=f"--psm {psm}")))
        except Exception:
            pass
    return out


def _vote(values: list[str]) -> str:
    values = [v for v in values if v]
    return Counter(values).most_common(1)[0][0] if values else ""


def read_viz(img: Image.Image, mrz) -> dict:
    prof = kb.passport_profile(getattr(mrz, "nationality", "") or "")
    texts = _texts(img)
    joined = "\n".join(texts)
    res: dict = {"profile": getattr(mrz, "nationality", "") or "default"}

    # national number (Sudan: 123-4567-8901)
    if prof.get("national_no"):
        res["national_no"] = _vote(re.findall(prof["national_no"], joined))

    # dates in the printed zone (DD-MM-YYYY)
    found = []
    for d, m, y in re.findall(r"\b(\d{2})[-./](\d{2})[-./](\d{4})\b", joined):
        try:
            found.append(date(int(y), int(m), int(d)).isoformat())
        except ValueError:
            pass
    dob, exp = getattr(mrz, "birth_date", ""), getattr(mrz, "expiry_date", "")
    res["dob_matches_mrz"] = dob in found if found else None
    res["expiry_matches_mrz"] = exp in found if found else None
    others = Counter(x for x in found if x not in (dob, exp))
    yrs = prof.get("validity_years")
    expected_issue = ""
    if exp and yrs:
        e = date.fromisoformat(exp)
        try:
            expected_issue = (e.replace(year=e.year - yrs) + timedelta(days=1)).isoformat()
        except ValueError:
            expected_issue = ""
    if expected_issue and expected_issue in others:
        res["issue_date"], res["issue_date_checked"] = expected_issue, True
    elif others:
        res["issue_date"], res["issue_date_checked"] = others.most_common(1)[0][0], False
    elif expected_issue:
        res["issue_date"], res["issue_date_checked"] = expected_issue, False   # derived from 10-year validity

    # places (Place of Birth / Place of Issue): known place names, in reading order
    import difflib
    cities, issue_places = prof.get("cities", []), prof.get("issue_places", [])
    known = list(dict.fromkeys(cities + issue_places))
    seen: list[str] = []
    for t in texts:
        t = re.sub(r"[\u200e\u200f\u202a-\u202e]", "", t)
        for tok in re.findall(r"\b[A-Z]{4,}(?: [A-Z]{4,})?\b", t):
            if tok in ("THE", "REPUBLIC", "SUDAN", "PASSPORT") or "<" in tok:
                continue
            m = difflib.get_close_matches(tok, known, n=1, cutoff=0.8)
            if m and m[0] not in seen:
                seen.append(m[0])
    if seen:
        res["place_of_birth"] = seen[0]
        if len(seen) > 1:
            res["place_of_issue"] = seen[-1]

    # English full name line (must share tokens with the MRZ name)
    mrz_tokens = set((getattr(mrz, "given_names", "") + " " + getattr(mrz, "surname", "")).split())
    best_en = ""
    for t in texts:
        for line in t.splitlines():
            m = re.search(r"([A-Z]{2,}(?: [A-Z]{2,}){1,5})", line)
            if m and len(set(m.group(1).split()) & mrz_tokens) >= 2 and len(m.group(1)) > len(best_en):
                best_en = m.group(1)
    res["name_en_printed"] = best_en

    # Arabic full name: Arabic-only line of 2-6 words that isn't a label, near the English name
    cands = []
    for t in texts:
        lines = t.splitlines()
        for i, line in enumerate(lines):
            ar = " ".join(re.findall(r"[؀-ۿ]{2,}", line))
            words = ar.split()
            if not (2 <= len(words) <= 6):
                continue
            if sum(1 for w in words if arabic.normalize(w) in {arabic.normalize(x) for x in LABEL_WORDS}) >= 1:
                continue
            near = any(best_en and best_en.split()[0] in lines[j] for j in range(i, min(i + 3, len(lines))))
            cands.append((near, len(words), ar))
    if cands:
        cands.sort(key=lambda c: (c[0], c[1]), reverse=True)
        res["name_ar"] = cands[0][2]
    variants = _arabic_name_line(img, best_en)
    readings = [v for v in variants] + [c[2] for c in cands if c[0]][:3]
    ocr_vote = _vote_words(readings) if readings else ""
    # Arabic name from the English passport name + name dictionary, confirmed against OCR
    en_full = best_en or (getattr(mrz, "given_names", "") + " " + getattr(mrz, "surname", "")).strip()
    built, conf = kb.arabic_name(en_full, joined + "\n" + "\n".join(readings))
    n_tokens = len(en_full.split())
    if built and len(built.split()) == n_tokens:
        res["name_ar"], res["name_ar_confidence"] = built, round(max(conf, 0.6), 2)
    elif ocr_vote:
        res["name_ar"], res["name_ar_confidence"] = ocr_vote, 0.4
    return res


def _arabic_name_line(img: Image.Image, name_en: str) -> str:
    """Locate the printed English name, then read the Arabic line just above it
    with Arabic-only OCR on several image variants and keep the most confident."""
    import pytesseract
    from .ocr import _clean
    if not name_en or not tesseract_ok():
        return ""
    w, h = img.size
    region = img.crop((int(w * 0.24), 0, w, int(h * 0.74)))
    big = adaptive(region)
    scale = big.width / region.width
    d = pytesseract.image_to_data(big, lang=_lang("eng"), config="--psm 6", output_type=pytesseract.Output.DICT)
    first = name_en.split()[0]
    hits = [i for i, t in enumerate(d["text"]) if t.strip() == first]
    if not hits:
        return ""
    i = hits[0]
    top, height = d["top"][i], d["height"][i]
    y1 = max(0, top - int(height * 0.4))
    y0 = max(0, top - int(height * 2.6))
    line = region.crop((0, int(y0 / scale), region.width, int(y1 / scale)))
    out = []
    for im in (_clean(line), adaptive(line, width=1600, offset=10), adaptive(line, width=1600, offset=20),
               adaptive(line, width=2200, offset=15)):
        for psm in (7, 6):
            dd = pytesseract.image_to_data(im, lang=_lang("ara"), config=f"--psm {psm}", output_type=pytesseract.Output.DICT)
            ar = [t for t, c in zip(dd["text"], dd["conf"]) if t.strip() and float(c) >= 30 and re.fullmatch(r"[\u0600-\u06FF]+", t)]
            if len(ar) >= 2:
                out.append(" ".join(ar))
    return out


def _vote_words(readings: list[str]) -> str:
    """Position-wise majority vote over several OCR readings of the same Arabic name."""
    from collections import Counter
    lists = [[w for w in r.split() if len(w) > 2 or w in ("علي", "على")] for r in readings]
    lists = [l for l in lists if l]
    if not lists:
        return ""
    n = Counter(len(l) for l in lists).most_common(1)[0][0]
    same = [l for l in lists if len(l) == n] or lists
    words = []
    for i in range(n):
        c = Counter(arabic.normalize(l[i]) for l in same if i < len(l))
        top = c.most_common(1)[0][0]
        words.append(next(l[i] for l in same if i < len(l) and arabic.normalize(l[i]) == top))
    return " ".join(words)
