"""Sort uploaded files into DataFlow document categories.

Order of precedence:
1. A filename prefix you set yourself, e.g. "license__card.jpg" (always wins)
2. Passport MRZ detected
3. Keyword scoring on the document text (English + Arabic + French)
The AI extractor can later correct the type if it disagrees (see extract.py).
"""
from __future__ import annotations

import re

DOC_TYPES = {
    "passport": "جواز السفر",
    "degree": "شهادة التخرج",
    "internship": "شهادة الامتياز",
    "postgraduate": "دراسات عليا (ماجستير/دكتوراه/بورد/زمالة)",
    "license": "ترخيص مزاولة المهنة",
    "experience": "شهادة خبرة",
    "good_standing": "شهادة حسن السير المهني",
    "name_change": "إثبات تغيير الاسم / شهادة ميلاد",
    "translation": "ترجمة معتمدة",
    "other": "غير معروف",
}

KEYWORDS = {
    "passport": [r"\bpassport\b", r"جواز سفر", r"passeport", r"^P<"],
    "internship": [r"internship", r"internat", r"stage", r"interne", r"house ?officer", r"rotating intern", r"امتياز", r"سنة التدريب"],
    "postgraduate": [r"master", r"m\.?sc", r"doctor of philosophy", r"ph\.?d", r"fellowship",
                     r"\bboard\b", r"residency", r"ماجستير", r"دكتوراه", r"زمالة", r"البورد", r"دبلوم عال"],
    "degree": [r"bachelor", r"diplôme", r"licence en", r"doctorat en médecine", r"b\.?sc", r"\bm\.?b\.?b\.?ch", r"\bmbbs\b", r"pharm\.?d", r"diploma in",
               r"degree of", r"conferred", r"graduat", r"بكالوريوس", r"ليسانس", r"شهادة تخرج", r"درجة"],
    "license": [r"licen[cs]e", r"registration (no|number|certificate)", r"permit to practi",
                r"syndicate", r"council", r"ترخيص", r"مزاولة", r"نقابة", r"قيد", r"سجل المهن"],
    "experience": [r"experience", r"to whom it may concern", r"employment certificate",
                   r"worked (with|at|for) us", r"has been working", r"شهادة خبرة",
                   r"يعمل لدينا", r"عمل لدينا", r"إلى من يهمه الأمر", r"الى من يهمه الامر"],
    "good_standing": [r"good standing", r"certificate of good", r"no disciplinary", r"حسن السير",
                      r"حسن سير وسلوك", r"سلوك مهني"],
    "name_change": [r"birth certificate", r"change of name", r"name change", r"deed poll",
                    r"شهادة ميلاد", r"قيد ميلاد", r"تغيير الاسم", r"تصحيح الاسم"],
    "translation": [r"certified translation", r"sworn translat", r"translator", r"true translation",
                    r"ترجمة معتمدة", r"مترجم", r"ترجمة قانونية", r"traduction"],
}

# weights: license/experience words appear everywhere, so lower them slightly
WEIGHT = {"good_standing": 3, "name_change": 3, "translation": 3, "internship": 2.5,
          "postgraduate": 2, "passport": 2, "degree": 1.5, "license": 1.2, "experience": 1.5}

PREFIX_RE = re.compile(r"^(" + "|".join(DOC_TYPES) + r")__", re.I)


def from_filename(name: str) -> str | None:
    m = PREFIX_RE.match(name)
    return m.group(1).lower() if m else None


def score(text: str) -> dict[str, float]:
    t = text.lower()
    out = {}
    for typ, pats in KEYWORDS.items():
        hits = sum(len(re.findall(p, t, re.M)) for p in pats)
        if hits:
            out[typ] = min(hits, 5) * WEIGHT.get(typ, 1)
    return out


def classify(name: str, text: str, has_mrz: bool) -> tuple[str, float, str]:
    """Returns (doc_type, confidence 0-1, method)."""
    fixed = from_filename(name)
    if fixed:
        return fixed, 1.0, "filename"
    if has_mrz:
        return "passport", 0.99, "mrz"
    s = score(text + " " + name.replace("_", " "))
    s.pop("passport", None)  # no MRZ -> not trusting the word alone
    if not s:
        return "other", 0.0, "keywords"
    ranked = sorted(s.items(), key=lambda kv: kv[1], reverse=True)
    top, top_s = ranked[0]
    # a translation that mentions "bachelor" is still a translation
    if "translation" in s and s["translation"] >= 3:
        top, top_s = "translation", s["translation"]
    second = ranked[1][1] if len(ranked) > 1 else 0
    conf = round(top_s / (top_s + second), 2) if top_s else 0
    return top, conf, "keywords"
