"""Arabic text helpers: digit/letter normalisation, Arabic dates, name comparison."""
from __future__ import annotations

import difflib
import re

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")  # harakat + tatweel
AR_CHARS = re.compile(r"[؀-ۿ]")

AR_MONTHS = {
    "يناير": 1, "كانون الثاني": 1, "فبراير": 2, "شباط": 2, "مارس": 3, "آذار": 3, "اذار": 3,
    "أبريل": 4, "ابريل": 4, "إبريل": 4, "نيسان": 4, "مايو": 5, "أيار": 5, "ايار": 5,
    "يونيو": 6, "يونيه": 6, "حزيران": 6, "يوليو": 7, "يوليه": 7, "تموز": 7,
    "أغسطس": 8, "اغسطس": 8, "آب": 8, "سبتمبر": 9, "أيلول": 9, "ايلول": 9,
    "أكتوبر": 10, "اكتوبر": 10, "تشرين الأول": 10, "نوفمبر": 11, "تشرين الثاني": 11,
    "ديسمبر": 12, "كانون الأول": 12,
}


def digits(text: str) -> str:
    """Arabic-Indic and Persian digits -> ASCII."""
    return (text or "").translate(AR_DIGITS)


def normalize(text: str) -> str:
    """Normalise Arabic for matching: strip diacritics, unify alef/ya/ta-marbuta/hamza."""
    t = DIACRITICS.sub("", digits(text or ""))
    t = re.sub("[إأآٱ]", "ا", t)
    t = t.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    t = re.sub(r"\bعبد\s+ال", "عبدال", t)           # "عبد المعز" == "عبدالمعز"
    t = re.sub(r"[^؀-ۿ0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def is_arabic(text: str, share: float = 0.5) -> bool:
    letters = re.findall(r"[A-Za-z؀-ۿ]", text or "")
    return bool(letters) and sum(1 for c in letters if AR_CHARS.match(c)) / len(letters) >= share


def name_similarity(a: str, b: str) -> float:
    """0..1 similarity of two Arabic names (order-aware, tolerant to OCR slips)."""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    return difflib.SequenceMatcher(None, na, nb).ratio()


def find_dates(text: str) -> list[str]:
    """Arabic dates: '15/10/2012', '١٥-١٠-٢٠١٢', '28 أغسطس 2012', 'الثامن والعشرين من أغسطس 2012' (number part only)."""
    t = digits(text)
    out = []
    for m in re.finditer(r"(\d{1,2})\s*(?:من\s+)?(?:شهر\s+)?(" + "|".join(sorted(AR_MONTHS, key=len, reverse=True)) + r")\s*(?:لعام|عام|سنة)?\s*(\d{4})", t):
        out.append(f"{int(m.group(3)):04d}-{AR_MONTHS[m.group(2)]:02d}-{int(m.group(1)):02d}")
    return out
