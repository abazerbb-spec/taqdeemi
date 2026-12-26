"""Human review page (Arabic, RTL). Opens in any browser."""
from __future__ import annotations

import html
import json
from pathlib import Path

from .classify import DOC_TYPES

LEVEL = {"error": ("⛔", "#b42318"), "warning": ("⚠️", "#b54708"), "info": ("ℹ️", "#175cd3")}


def _row(k, v):
    return f"<tr><th>{html.escape(str(k))}</th><td>{html.escape(str(v))}</td></tr>"


def render(case: dict, out: Path) -> Path:
    ap = case.get("applicant", {})
    issues = case.get("issues", [])
    errs = sum(1 for i in issues if i["level"] == "error")
    parts = [f"""<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<title>مراجعة طلب داتافلو</title><style>
body{{font-family:system-ui,Tahoma,sans-serif;max-width:980px;margin:24px auto;padding:0 16px;color:#1d2939;line-height:1.6}}
h1{{font-size:22px}} h2{{font-size:17px;margin-top:28px;border-bottom:1px solid #eaecf0;padding-bottom:6px}}
table{{border-collapse:collapse;width:100%;margin:8px 0}} th,td{{border:1px solid #eaecf0;padding:6px 10px;text-align:right;vertical-align:top}}
th{{background:#f9fafb;width:32%;font-weight:600}} .badge{{display:inline-block;padding:2px 10px;border-radius:12px;font-size:13px}}
.ok{{background:#ecfdf3;color:#067647}} .bad{{background:#fef3f2;color:#b42318}} code{{direction:ltr;unicode-bidi:embed}}
.issue{{margin:4px 0}}</style></head><body>
<h1>مراجعة طلب داتافلو — {html.escape(ap.get('given_names',''))} {html.escape(ap.get('surname',''))}</h1>
<p><span class="badge {'bad' if errs else 'ok'}">{'يوجد ' + str(errs) + ' خطأ يجب حله قبل التقديم' if errs else 'جاهز للتقديم بعد مراجعتك'}</span></p>
<p>لتعديل أي قيمة: افتح <code>case.json</code> في نفس الفولدر، عدّلها، ثم شغّل <code>python run.py check</code>.</p>
<h2>الملاحظات</h2>"""]
    if not issues:
        parts.append("<p>لا توجد ملاحظات ✅</p>")
    for i in issues:
        icon, color = LEVEL[i["level"]]
        doc = f" — <code>{html.escape(i['document'])}</code>" if i.get("document") else ""
        parts.append(f'<div class="issue" style="color:{color}">{icon} {html.escape(i["message"])}{doc}</div>')

    pp = ap.get("passport", {})
    parts.append("<h2>بيانات المتقدّم (من الجواز — MRZ)</h2><table>")
    for k, label in [("surname", "اسم العائلة"), ("given_names", "الاسم الأول والأوسط"),
                     ("birth_date", "تاريخ الميلاد"), ("sex", "الجنس"), ("nationality", "الجنسية")]:
        parts.append(_row(label, ap.get(k, "")))
    parts.append(_row("رقم الجواز", pp.get("passport_number", "")))
    parts.append(_row("انتهاء الجواز", pp.get("expiry_date", "")))
    parts.append(_row("التحقق من الأرقام", "✅ ناجح" if pp.get("checks_passed") else f"❌ {pp.get('failed_checks')}"))
    s = case.get("settings", {})
    parts.append(_row("الإيميل", s.get("email", "")))
    parts.append(_row("الموبايل", s.get("phone", "")))
    parts.append(_row("الفئة المهنية", s.get("profession", "")))
    parts.append("</table>")

    for d in case.get("documents", []):
        if d.get("merged_into"):
            continue
        parts.append(f"<h2>{DOC_TYPES.get(d['doc_type'], d['doc_type'])} — <code>{html.escape(d['source_files'][0])}</code></h2><table>")
        if d.get("translation_file"):
            parts.append(_row("الترجمة المدمجة", d["translation_file"]))
        for k, v in d.get("fields", {}).items():
            parts.append(_row(k, v))
        prep = d.get("prepared", {})
        if prep:
            parts.append(_row("ملف الرفع", f"{Path(prep['file']).name} — {prep['bytes']/1024/1024:.2f} MB"))
        parts.append(_row("الثقة / الطريقة", f"{d.get('confidence')} / {d.get('classified_by')}, {d.get('extracted_by','mrz')}"))
        if d.get("notes"):
            parts.append(_row("ملاحظات القراءة", d["notes"]))
        parts.append("</table>")
    parts.append("</body></html>")
    out.write_text("\n".join(parts), encoding="utf-8")
    return out


def load_case(folder: Path) -> dict:
    return json.loads((folder / "case.json").read_text(encoding="utf-8"))
