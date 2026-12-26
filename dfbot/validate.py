"""Pre-submission checks — the things that get DataFlow cases rejected or delayed."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime

REQUIRED = {
    # profession -> required doc types (good_standing for physicians per SCFHS)
    "physician": ["passport", "degree", "internship", "license", "good_standing"],
    "dentist": ["passport", "degree", "internship", "license", "good_standing"],
    "pharmacist": ["passport", "degree", "license"],
    "nurse": ["passport", "degree", "license", "experience"],
    "specialist": ["passport", "degree", "license"],
    "technician": ["passport", "degree"],
    "fresh_graduate": ["passport", "degree"],
}


DOC_EN = {"passport": "Passport", "degree": "Degree certificate", "internship": "Internship certificate",
          "postgraduate": "Postgraduate degree", "license": "Professional license", "experience": "Experience certificate",
          "good_standing": "Good standing certificate", "name_change": "Name change proof", "translation": "Certified translation"}


def _norm(s: str) -> list[str]:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    return [t for t in re.split(r"[^A-Z]+", s) if len(t) > 1]


def name_match(passport_name: str, doc_name: str) -> tuple[str, str]:
    """Returns (status, detail). status: ok | partial | mismatch | unknown"""
    a, b = _norm(passport_name), _norm(doc_name)
    if not b:
        return "unknown", "الاسم غير مقروء في المستند"
    letters = lambda x: re.sub(r"[^A-Z]", "", unicodedata.normalize("NFKD", x or "").encode("ascii", "ignore").decode().upper())
    if letters(passport_name) == letters(doc_name):   # same letters, OCR split a word ("M OHAMED")
        return "ok", ""
    missing = [t for t in a if t not in b]
    extra = [t for t in b if t not in a]
    if not missing and not extra:
        return "ok", ""
    if b and all(t in a for t in b):
        return "partial", f"ناقص في المستند: {' '.join(missing)}"
    return "mismatch", f"اختلاف: جواز={' '.join(a)} | مستند={' '.join(b)}"


def _d(s: str) -> date | None:
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def run(case: dict) -> list[dict]:
    issues = []

    def add(level, msg, en="", doc=None):
        issues.append({"level": level, "message": msg, "message_en": en or msg, "document": doc})

    today = date.today()
    ap = case.get("applicant", {})
    full = f"{ap.get('given_names','')} {ap.get('surname','')}"
    docs = case.get("documents", [])
    types = [d["doc_type"] for d in docs if not d.get("merged_into")]

    if case.get("ocr_available") is False and not case.get("ai_used"):
        add("warning" if ap.get("passport", {}).get("manual") else "error", "برنامج قراءة النصوص (Tesseract) غير مثبت على الجهاز، لذلك لم تُقرأ الصور. ثبّته أو أضف مفتاح Claude من الإعدادات ثم اضغط «إعادة القراءة». ويمكنك أيضاً إدخال البيانات يدوياً.",
            "The text-reading program (Tesseract) is not installed, so images were not read. Install it or add a Claude key in Settings, then click “Read again”. You can also enter the data manually.")

    # passport
    pp = ap.get("passport", {})
    st = case.get("settings", {})
    mode = st.get("mode", "new")
    if mode != "new":
        if not re.fullmatch(r"[A-Z0-9\-]{5,20}", st.get("case_number", "")):
            add("error", "أدخل رقم المعاملة (DataFlow Case Number) للطلب الأصلي", "Enter the DataFlow Case Number of the original application")
        if not st.get("passport_number_form") and not pp.get("passport_number"):
            add("error", "أدخل رقم الجواز المسجّل في الطلب الأصلي", "Enter the passport number registered on the original application")
        if pp.get("passport_number") and st.get("passport_number_form") and pp["passport_number"] != st["passport_number_form"]:
            add("error", f"رقم الجواز المقروء ({pp['passport_number']}) يختلف عن رقم الطلب الأصلي ({st['passport_number_form']})",
                f"Passport read ({pp['passport_number']}) differs from the original application's ({st['passport_number_form']})")
        if not st.get("addon_types"):
            add("error", "اختر نوع المستند المراد إضافته", "Choose which document type you are adding")
    if mode != "new" and not pp:
        pass        # passport upload is optional when adding to an existing case
    elif not pp or not (pp.get("passport_number") or pp.get("manual")):
        add("error", "لم يُقرأ جواز السفر — أدخل بياناته يدوياً في بطاقة المتقدّم أو أعد القراءة", "Passport not read — enter its data manually in the applicant card or read again")
    else:
        if pp.get("manual"):
            add("warning", "بيانات الجواز أُدخلت يدوياً — تأكد من مطابقتها للجواز حرفياً", "Passport data entered manually — make sure it matches the passport exactly")
        elif not pp.get("checks_passed"):
            add("error", f"فشل التحقق من قراءة الجواز: {pp.get('failed_checks')} — راجع البيانات يدوياً", f"Passport check digits failed: {pp.get('failed_checks')} — review manually")
        viz = ap.get("passport_viz", {})
        if viz.get("dob_matches_mrz") is False or viz.get("expiry_matches_mrz") is False:
            add("warning", "تاريخ مطبوع في الجواز لا يطابق الشريط السفلي — راجع الصورة", "A printed passport date differs from the MRZ — check the image")
        exp = _d(pp.get("expiry_date", ""))
        if exp and exp < today:
            add("error", f"الجواز منتهي الصلاحية ({exp})", f"Passport expired ({exp})")
        elif exp and (exp - today).days < 180:
            add("warning", f"تنتهي صلاحية الجواز خلال أقل من 6 أشهر ({exp})", f"Passport expires in under 6 months ({exp})")

    # required docs
    prof = case.get("settings", {}).get("profession_group", "")
    needed = case.get("settings", {}).get("required_docs") or REQUIRED.get(prof, [])
    for need in needed:
        if need not in types:
            from .classify import DOC_TYPES
            add("error", f"مستند مطلوب ناقص: {DOC_TYPES.get(need, need)}", f"Missing required document: {DOC_EN.get(need, need)}")

    for d in docs:
        if d.get("merged_into"):
            continue
        f = d.get("fields", {})
        name = d["source_files"][0]
        if d["doc_type"] == "other":
            add("error", "لم يُتعرّف على نوع المستند — اختر النوع الصحيح", "Document type not recognized — choose the correct type", name)
        if d.get("confidence", 1) < 0.6 and d.get("extracted_by") != "regex":
            add("warning", f"دقة قراءة منخفضة ({d.get('confidence')}) — راجع الحقول", f"Low reading confidence ({d.get('confidence')}) — review the fields", name)
        nm_ar = f.get("name_on_document_ar") or (f.get("name_on_document") if re.search(r"[\u0600-\u06FF]", f.get("name_on_document", "")) else "")
        if nm_ar and ap.get("name_ar"):
            from .arabic import name_similarity
            sim = name_similarity(ap["name_ar"], nm_ar)
            if sim < 0.7:
                add("error", f"الاسم العربي في المستند ({nm_ar}) لا يطابق اسم الجواز ({ap['name_ar']}) — أرفق إثبات تغيير الاسم",
                    f"Arabic name on the document ({nm_ar}) does not match the passport ({ap['name_ar']}) — attach proof of name change", name)
            elif sim < 0.85:
                add("warning", f"الاسم العربي في المستند قريب من اسم الجواز وليس مطابقاً تماماً ({nm_ar})",
                    f"Arabic name on the document is close to, but not exactly, the passport name ({nm_ar})", name)
        if f.get("name_on_document") and full.strip() and not re.search(r"[\u0600-\u06FF]", f.get("name_on_document", "")):
            st, detail = name_match(full, f.get("name_on_document_en") or f["name_on_document"])
            if st == "mismatch":
                add("error", f"الاسم لا يطابق الجواز. {detail} — أرفق إثبات تغيير الاسم", f"Name does not match the passport. {detail} — attach proof of name change", name)
            elif st == "partial":
                add("warning", f"الاسم ناقص مقارنة بالجواز. {detail}", f"Name is shorter than on the passport. {detail}", name)
        if d["doc_type"] in ("degree", "internship", "postgraduate", "license", "experience", "good_standing") \
                and "name_on_document" in f and not f.get("name_on_document") and full.strip():
            add("warning", "لم يُعثر على اسم المتقدّم في هذا المستند — تأكد أنه يخصّه وأن الاسم مطابق للجواز",
                "The applicant's name was not found on this document — make sure it belongs to them and matches the passport", name)
        ar_fields = [k for k in ("institution", "issuing_authority", "employer", "job_title", "major", "degree_title", "profession", "city", "department")
                     if re.search(r"[\u0600-\u06FF]", f.get(k, "") or "")]
        if ar_fields:
            add("warning", "حقول مكتوبة بالعربي ستُدخل في بوابة داتافلو — اكتبها بالإنجليزية كما في الترجمة: " + "، ".join(ar_fields),
                "Fields in Arabic will be typed into the DataFlow portal — write them in English: " + ", ".join(ar_fields), name)
        lang = (f.get("language") or "").lower()[:2]
        if lang and lang not in ("en", "ar") and not d.get("translation_file"):
            add("error", f"المستند بلغة ({lang}) ويحتاج إلى ترجمة معتمدة مدمجة معه", f"Document is in ({lang}) and needs a certified translation merged with it", name)
        if d["doc_type"] == "license":
            exp = _d(f.get("expiry_date", ""))
            if exp and exp < today:
                add("error", f"الترخيص منتهي الصلاحية ({exp})", f"License expired ({exp})", name)
            if not f.get("license_number"):
                add("warning", "رقم الترخيص غير مقروء", "License number not readable", name)
        if d["doc_type"] == "good_standing":
            iss = _d(f.get("issue_date", ""))
            if iss and (today - iss).days > 183:
                add("error", f"شهادة حسن السير أقدم من 6 أشهر ({iss})", f"Good standing certificate is older than 6 months ({iss})", name)
        if d["doc_type"] == "experience":
            if not f.get("start_date") or not f.get("end_date"):
                add("warning", "تاريخ بداية الخبرة أو نهايتها غير واضح (يلزم يوم/شهر/سنة)", "Experience start/end date unclear (day/month/year needed)", name)
            if f.get("signed_and_stamped") == "no":
                add("error", "شهادة الخبرة غير مختومة أو غير موقعة", "Experience certificate is not stamped/signed", name)
            if not f.get("employer_email"):
                add("info", "أضف بريداً رسمياً لجهة العمل لتسريع التحقق", "Add the employer's official email to speed up verification", name)
        if d.get("prepared", {}).get("method") == "TOO_LARGE":
            add("error", "حجم الملف أكبر من 5 ميجابايت بعد الضغط", "File is over 5 MB after compression", name)
    if any(d.get("extracted_by") == "regex" and d.get("confidence", 1) < 0.6 for d in docs):
        add("warning", "قُرئت الشهادات دون ذكاء اصطناعي — راجع الحقول وأكمل الناقص ثم احفظ. (أضف مفتاح Claude من الإعدادات لدقة أعلى)", "Certificates were read without AI — review and complete the fields, then save. (Add a Claude key in Settings for higher accuracy)")
    return issues
