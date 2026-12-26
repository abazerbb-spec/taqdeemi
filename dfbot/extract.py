"""Field extraction for each document.

- Passport: MRZ (check-digit verified) — no AI needed.
- Everything else: Claude vision (if ANTHROPIC_API_KEY is set) reads the page
  images and returns strict JSON. Without a key, a regex fallback fills what
  it can and marks the rest for manual review.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re

from PIL import Image

from . import arabic, kb

SCHEMAS = {
    "degree": {"institution": "", "institution_ar": "", "faculty": "", "city": "", "country": "", "degree_title": "",
               "major": "", "grade": "", "start_date": "YYYY-MM-DD", "graduation_date": "YYYY-MM-DD",
               "name_on_document": "", "name_on_document_ar": "", "language": "en|ar|fr|..."},
    "internship": {"institution": "", "city": "", "country": "", "start_date": "", "end_date": "",
                   "name_on_document": "", "language": ""},
    "postgraduate": {"institution": "", "city": "", "country": "", "degree_title": "", "major": "",
                     "start_date": "", "graduation_date": "", "name_on_document": "", "language": ""},
    "license": {"issuing_authority": "", "issuing_authority_ar": "", "country": "", "license_number": "", "profession": "",
                "issue_date": "", "expiry_date": "", "name_on_document": "", "language": ""},
    "experience": {"employer": "", "employer_address": "", "city": "", "country": "",
                   "job_title": "", "department": "", "start_date": "", "end_date": "",
                   "employer_email": "", "employer_phone": "", "signed_and_stamped": "yes|no",
                   "on_letterhead": "yes|no", "name_on_document": "", "language": ""},
    "good_standing": {"issuing_authority": "", "country": "", "issue_date": "",
                      "name_on_document": "", "language": ""},
    "name_change": {"document_kind": "", "name_on_document": "", "issue_date": "", "language": ""},
    "translation": {"translation_of": "degree|internship|postgraduate|license|experience|good_standing|name_change",
                    "translator": "", "name_on_document": "", "language": "en|ar"},
    "other": {},
}

PROMPT = """You are reading a scanned document submitted for DataFlow primary-source
verification (Saudi Commission for Health Specialties).

1. Decide the document type. One of: {types}.
   The file was pre-classified as "{guess}" — correct it if wrong.
2. Extract the fields for that type exactly as printed (keep the English
   spelling of names/institutions as written; if only Arabic is present, give
   the Arabic and add an English transliteration in the "_en" key).
   Dates in YYYY-MM-DD. Use "" when a field is not on the document — never guess.
3. Give "confidence" 0-1 and a short "notes" for anything unclear.

Schemas:
{schemas}

Reply with ONLY a JSON object: {{"doc_type": "...", "fields": {{...}}, "confidence": 0.0, "notes": ""}}"""


def _img_b64(img: Image.Image, max_side: int = 1600) -> str:
    img = img.copy()
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def ai_available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def extract_ai(pages: list[Image.Image], guess: str, model: str) -> dict:
    import anthropic

    client = anthropic.Anthropic()
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": _img_b64(p)}} for p in pages[:4]]
    content.append({"type": "text", "text": PROMPT.format(
        types=", ".join(SCHEMAS), guess=guess,
        schemas=json.dumps({k: v for k, v in SCHEMAS.items() if v}, ensure_ascii=False, indent=1))})
    msg = client.messages.create(model=model, max_tokens=1500,
                                 messages=[{"role": "user", "content": content}])
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("AI returned no JSON")
    data = json.loads(m.group(0))
    data["method"] = "ai"
    return data


# ---------- regex fallback ----------
_DATE_PATS = [
    (r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", "ymd"),
    (r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", "dmy"),
]
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def find_dates(text: str) -> list[str]:
    out = []
    for pat, order in _DATE_PATS:
        for m in re.finditer(pat, text):
            a, b, c = m.groups()
            y, mo, d = (a, b, c) if order == "ymd" else (c, b, a)
            if 1 <= int(mo) <= 12 and 1 <= int(d) <= 31:
                out.append(f"{int(y):04d}-{int(mo):02d}-{int(d):02d}")
    for m in re.finditer(r"(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?,?\s+(\d{4})", text):
        mo = _MONTHS.get(m.group(2).lower())
        if mo:
            out.append(f"{int(m.group(3)):04d}-{mo:02d}-{int(m.group(1)):02d}")
    # "the 28th day of August 2012" (OCR may garble the suffix / add stray letters)
    for m in re.finditer(r"(\d{1,2})\S{0,3}\s*day\s+of\s+(?:[A-Za-z]\s+)?([A-Za-z]{3})[a-z]*\.?,?\s+(\d{4})", text, re.I):
        mo = _MONTHS.get(m.group(2).lower())
        if mo:
            out.append(f"{int(m.group(3)):04d}-{mo:02d}-{int(m.group(1)):02d}")
    # "August 28, 2012"
    for m in re.finditer(r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", text):
        mo = _MONTHS.get(m.group(1).lower())
        if mo:
            out.append(f"{int(m.group(3)):04d}-{mo:02d}-{int(m.group(2)):02d}")
    return out


AR_EN_TERMS = [
    ("طبيب عمومي", "General Practitioner"), ("طبيب امتياز", "House Officer"), ("نائب اختصاصي", "Registrar"),
    ("نائب أخصائي", "Registrar"), ("طبيب مقيم", "Resident Physician"), ("اختصاصي", "Specialist"), ("أخصائي", "Specialist"),
    ("استشاري", "Consultant"), ("طبيب أسنان", "Dentist"), ("ممرضة", "Nurse"), ("ممرض", "Nurse"), ("قابلة", "Midwife"),
    ("صيدلي", "Pharmacist"), ("فني مختبر", "Laboratory Technician"), ("فني أشعة", "Radiography Technician"),
    ("أخصائي مختبرات", "Laboratory Specialist"), ("أخصائي علاج طبيعي", "Physiotherapist"), ("مهندس طبي", "Biomedical Engineer"),
    ("مستشفى", "Hospital"), ("التعليمي", "Teaching"), ("مستوصف", "Clinic"), ("مركز صحي", "Health Center"), ("مركز", "Center"),
    ("الباطنية", "Internal Medicine"), ("الجراحة", "Surgery"), ("الأطفال", "Pediatrics"), ("النساء والتوليد", "Obstetrics and Gynecology"),
    ("الطوارئ", "Emergency"), ("أم درمان", "Omdurman"), ("الخرطوم", "Khartoum"), ("بحري", "Bahri"), ("ود مدني", "Wad Medani"),
    ("بورتسودان", "Port Sudan"), ("الأبيض", "El Obeid"), ("كسلا", "Kassala"), ("عطبرة", "Atbara"), ("القضارف", "Gedaref"),
]


def ar_to_en_suggestion(value: str) -> str:
    """Best-effort English wording for common Arabic job titles / facility names (user reviews it)."""
    from . import arabic as _ar
    v = _ar.normalize(value)
    out = v
    for a, e in sorted(AR_EN_TERMS, key=lambda x: -len(x[0])):
        out = out.replace(_ar.normalize(a), f" {e} ")
    if re.search(r"[\u0600-\u06FF]", out):
        return ""
    words = out.split()
    if "Hospital" in words and words[0] == "Hospital":        # "مستشفى أم درمان التعليمي" -> "Omdurman Teaching Hospital"
        words = words[1:] + ["Hospital"]
    return " ".join(words)


def _clean_val(v: str) -> str:
    v = re.sub(r"[\u200e\u200f\u202a-\u202e|_~*\"“”]+", " ", v or "")
    return re.sub(r"\s+", " ", v).strip(" .,:;-/")


def _near_date(text: str, keywords: str, window: int = 90) -> str:
    """First date found within `window` characters after any keyword."""
    t = arabic.digits(text)
    for m in re.finditer(keywords, t, re.I):
        ds = find_dates(t[m.end():m.end() + window]) + arabic.find_dates(t[m.end():m.end() + window])
        if ds:
            return ds[0]
    return ""


AR_NAME_RE = re.compile(r"(?:(?<![\u0600-\u06FF])(?:بأن|بان)\s+(?:ال)?(?:طالب[ةه]?|سيد[ةه]?|دكتور[ةه]?|د\.)?|(?:ال)?(?:طالب[ةه]?|الدكتور[ةه]?)\s*:|(?<![\u0600-\u06FF])الاسم\s*:)\s*[:/]?\s*([\u0600-\u06FF ]{6,70}?)\s*(?:قد|نال|نالت|حصل|حصلت|أكمل|اكمل|أكملت|اكملت|يعمل|تعمل|عمل|عملت|\(|\n|$)")


def extract_fallback(text: str, doc_type: str) -> dict:
    """Rule-based extraction for English AND Arabic certificates, backed by the knowledge base."""
    text = arabic.digits(text or "")
    fields = {k: "" for k in SCHEMAS.get(doc_type, {})}
    lang = detect_language(text)
    if "language" in fields:
        fields["language"] = lang
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    dates = sorted(set(find_dates(text) + arabic.find_dates(text)))
    kb_hit = None

    def first(pat, key):
        if key in fields and not fields[key]:
            for l in lines:
                if re.search(pat, l, re.I):
                    fields[key] = _clean_val(l)
                    return

    # ---- who issued it (knowledge base first)
    if doc_type in ("degree", "internship", "postgraduate"):
        kb_hit = kb.match_university(text)
        if kb_hit:
            fields["institution"] = kb_hit["en"]
            fields["city"] = fields.get("city") or kb_hit["city"]
            fields["country"] = fields.get("country") or kb_hit["country"]
            fields["institution_ar"] = kb_hit["ar"]
        body = kb.match_body(text) if doc_type == "postgraduate" and not kb_hit else None
        if body:
            kb_hit = body
            fields["institution"], fields["country"] = body["en"], body["country"]
    if doc_type in ("license", "good_standing"):
        kb_hit = kb.match_body(text)
        if kb_hit:
            fields["issuing_authority"], fields["country"] = kb_hit["en"], kb_hit["country"]
            fields["issuing_authority_ar"] = kb_hit["ar"]
    first(r"universit|college|faculty of|institute|academy|جامعة|كلية|معهد|أكاديمية", "institution")
    first(r"syndicate|council|ministry|authority|commission|board|نقابة|وزارة|مجلس|هيئة", "issuing_authority")
    first(r"hospital|clinic|medical cent|health cent|polyclinic|مستشفى|مستوصف|مركز|مجمع", "employer")

    # ---- name on the document
    if "name_on_document" in fields:
        m = re.search(r"(?:certify\s+that|certifies\s+that|this\s+is\s+to\s+certify|awarded\s+to|name\s*:)\s*:?\s*(?:Dr\.?\s*|Mr\.?\s*|Ms\.?\s*|Mrs\.?\s*)?\n?\s*([A-Z][A-Z .'\-]{5,80})", text)
        if m:
            fields["name_on_document"] = re.sub(r"\s+", " ", m.group(1)).strip()
        ma = AR_NAME_RE.search(text)
        if ma:
            fields["name_on_document_ar"] = _clean_val(ma.group(1))
            if not fields["name_on_document"]:
                fields["name_on_document"] = fields["name_on_document_ar"]

    # ---- degree / specialty
    if doc_type in ("degree", "postgraduate", "internship"):
        if "degree_title" in fields:
            for pat in (r"degree\s+of\s*:?[ \t]*\n?\s*([^\n]{2,70})", r"awarded(?:\s+the)?\s*:?[ \t]*\n?\s*([^\n]{2,70})"):
                m = re.search(pat, text, re.I)
                val = _clean_val(m.group(1)) if m else ""
                if val and not re.match(r"(?i)(the\s+)?degree", val):
                    fields["degree_title"] = val
                    break
            if not fields["degree_title"]:
                m2 = re.search(r"(Bachelor[^\n]{3,60}|Master[^\n]{3,60}|Doctor of[^\n]{3,60}|Diploma[^\n]{3,60}|B\.?\s?Sc\.?[^\n]{0,40}|M\.?B\.?B\.?S[^\n]{0,30}|Pharm\.?\s?D[^\n]{0,30})", text)
                if m2:
                    fields["degree_title"] = _clean_val(m2.group(1))
        level_en, level = kb.match_level(text)
        fld = kb.match_field(text)
        field_en = fld.get("major", "")
        if "major" in fields:
            m = re.search(r"(?:^|\n)\s*(?:in|major|specialization|specialty|field of study)\s*[:\-]?\s+([A-Z][A-Za-z&,\- ]{3,60})", text, re.I)
            if m:
                fields["major"] = _clean_val(m.group(1))
            ma = re.search(r"(?:في|تخصص)\s*[:]?\s*([\u0600-\u06FF ]{3,50}?)\s*(?:بتقدير|بدرجة|وذلك|بتاريخ|\n)", text)
            if ma:
                fields["major_ar"] = _clean_val(ma.group(1))
            if field_en and (not fields["major"] or re.search(r"[\u0600-\u06FF]", text[:0] + fields["major"])):
                fields["major"] = field_en
        if "degree_title" in fields and not fields["degree_title"]:
            if fld.get("full_degree"):
                fields["degree_title"] = fld["en"]
            elif level_en:
                base = level_en.split(" (")[0]
                fields["degree_title"] = base + (" in " + field_en if field_en else "")
        g = (re.search(r"grade[ \t]*[:\-]?[ \t]*([A-Za-z ]{3,30})", text, re.I) or [None, ""])[1] or kb.grade(text)
        if g:
            fields["grade"] = _clean_val(g)
        if "graduation_date" in fields:
            fields["graduation_date"] = (_near_date(text, r"day\s+of|awarded|council|conferred|بتاريخ|مجلس الأساتذة|مجلس الاساتذة|منح") or
                                         (dates[-1] if dates else ""))
        if "end_date" in fields and dates:
            fields["start_date"], fields["end_date"] = dates[0], dates[-1] if len(dates) > 1 else ""

    # ---- license
    if doc_type == "license":
        m = re.search(r"(?:licen[cs]e|registration|reg\.?|permit|رقم الترخيص|رقم التسجيل|رقم القيد|رقم السجل)\s*(?:no\.?|number|#)?\s*[:\-]?\s*((?=[A-Z\-/]*\d)[A-Z0-9\-/]{3,})", text, re.I)
        if m:
            fields["license_number"] = m.group(1)
        fields["issue_date"] = _near_date(text, r"issue|issued|registration date|تاريخ الإصدار|تاريخ الاصدار|تاريخ التسجيل|صدر") or (dates[0] if dates else "")
        fields["expiry_date"] = _near_date(text, r"expir|valid\s+(?:until|till|to)|تاريخ الانتهاء|ينتهي|صالح(?:ة)? (?:حتى|لغاية)") or (dates[-1] if len(dates) > 1 else "")
        p = re.search(r"(?:profession|category|speciality|specialty|المهنة|التخصص|الصفة)\s*[:\-]?\s*([^\n]{3,40})", text, re.I)
        if p:
            fields["profession"] = _clean_val(p.group(1))

    # ---- experience
    if doc_type == "experience":
        m = re.search(r"from\s+(.{6,25}?)\s+(?:to|till|until)\s+(.{4,25}?)(?:[.\n,]|$)", text, re.I)
        ma = re.search(r"(?:في الفترة\s*)?(?:من|اعتبارا من|اعتباراً من)\s+([\d/\-. ]{8,12}|[^\n]{6,25}?)\s*(?:إلى|الى|وحتى|حتى)\s+([\d/\-. ]{8,12}|[^\n]{4,25}?)(?:[.\n،]|$)", text)
        for mm in (m, ma):
            if mm:
                a = (find_dates(mm.group(1)) + arabic.find_dates(mm.group(1)))
                b = (find_dates(mm.group(2)) + arabic.find_dates(mm.group(2)))
                if a:
                    fields["start_date"] = a[0]
                if b:
                    fields["end_date"] = b[0]
                elif re.search(r"present|date|now|الآن|تاريخه|حتى تاريخه", mm.group(2), re.I):
                    fields["end_date"] = "present"
                break
        if not fields.get("start_date") and dates:
            fields["start_date"] = dates[0]
            fields["end_date"] = fields.get("end_date") or (dates[-1] if len(dates) > 1 else "")
        e = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)
        if e:
            fields["employer_email"] = e.group(0)
        j = re.search(r"\bas\s+(?:an?\s+)?([A-Z][A-Za-z ]{3,40}?)(?:\s+in\b|\s+at\b|\s+from\b|[.,\n])", text)
        ja = re.search(r"(?:بوظيفة|بمسمى|بمهنة|بصفة|كـ|يعمل\s+(?:لدينا\s+)?ك|تعمل\s+(?:لدينا\s+)?ك)\s*[:]?\s*([\u0600-\u06FF ]{3,40}?)(?:\s+(?:في|بقسم|بالقسم|منذ|من|اعتبار)|[.\n،])", text)
        if j:
            fields["job_title"] = _clean_val(j.group(1))
        elif ja:
            fields["job_title"] = _clean_val(ja.group(1))
        d = re.search(r"(?:department of|dept\.? of|قسم)\s+([^\n,.]{3,40})", text, re.I)
        if d and "department" in fields:
            fields["department"] = _clean_val(d.group(1))
        if re.search(r"stamp|seal|signed|ختم|توقيع|المدير|مدير الموارد", text, re.I):
            fields["signed_and_stamped"] = "yes"
        hosp = re.search(r"((?:مستشفى|مستوصف|مركز|مجمع)\s+[\u0600-\u06FF ]{3,40}?)(?:\s+(?:ب|في)|[.\n،]|$)", text)
        if hosp and not fields.get("employer"):
            fields["employer"] = _clean_val(hosp.group(1))

    if doc_type == "good_standing":
        fields["issue_date"] = _near_date(text, r"date|issued|تاريخ|صدر") or (dates[-1] if dates else "")

    if doc_type == "translation":
        from .classify import score
        sc = score(text); sc.pop("translation", None); sc.pop("passport", None)
        if sc:
            fields["translation_of"] = max(sc, key=sc.get)

    for k in ("employer", "job_title", "department", "city", "profession"):
        if fields.get(k) and re.search(r"[\u0600-\u06FF]", fields[k]):
            en = ar_to_en_suggestion(fields[k])
            if en:
                fields[k + "_ar"] = fields[k]
                fields[k] = en
    keys = [k for k in SCHEMAS.get(doc_type, {}) if k not in ("language", "signed_and_stamped", "on_letterhead", "employer_phone", "department", "faculty", "translator", "employer_address")]
    ratio = sum(1 for k in keys if fields.get(k)) / max(1, len(keys))
    conf = 0.3 + 0.55 * ratio + (0.1 if kb_hit else 0)
    note = ("تعرّفت المنصة على الجهة من قاعدة المعرفة: " + kb_hit.get("ar", "") if kb_hit else "") or "قُرئت دون ذكاء اصطناعي — راجع الحقول وأكمل الناقص."
    return {"doc_type": doc_type, "fields": fields, "confidence": round(min(0.92, conf), 2), "notes": note, "method": "regex"}


FR = re.compile(r"\b(le|la|les|du|des|au|est|attestation|université|universite|diplôme|stage)\b", re.I)
DE = re.compile(r"\b(der|die|das|und|ist|universität|zeugnis)\b", re.I)


def detect_language(text: str) -> str:
    ar = len(re.findall(r"[\u0600-\u06FF]", text))
    lat = len(re.findall(r"[A-Za-z]", text))
    if ar > lat * 1.2:
        return "ar"
    en_words = len(re.findall(r"\b(the|of|and|this|that|has|been|to|in|with|by|is|certify|degree|university)\b", text, re.I))
    fr_words = len(FR.findall(text))
    if fr_words >= 3 and fr_words > en_words and re.search(r"[éèêàçù]|attestation|université|diplôme", text, re.I):
        return "fr"
    if len(DE.findall(text)) >= 2:
        return "de"
    return "en" if lat else ""


MRZ_PROMPT = """This is a passport data page. Transcribe the two machine-readable lines (MRZ) at the
bottom EXACTLY, character by character, 44 characters each, using < for fillers.
Reply with ONLY the two lines, nothing else."""


def extract_mrz_ai(page: Image.Image, model: str) -> list[str] | None:
    import anthropic

    client = anthropic.Anthropic()
    msg = client.messages.create(model=model, max_tokens=200, messages=[{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _img_b64(page, 2200)}},
        {"type": "text", "text": MRZ_PROMPT}]}])
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    from .mrz import find_lines
    return find_lines(text)
