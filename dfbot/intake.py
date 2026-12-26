"""Folder in -> case.json + upload-ready files out."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from rich.console import Console

from . import arabic, classify, extract, kb, mrz, ocr, prepare, validate
from .passport_viz import read_viz

console = Console()

COUNTRIES = {"EGY": "Egypt", "SAU": "Saudi Arabia", "JOR": "Jordan", "SDN": "Sudan", "SYR": "Syria",
             "LBN": "Lebanon", "YEM": "Yemen", "IRQ": "Iraq", "PSE": "Palestine", "TUN": "Tunisia",
             "MAR": "Morocco", "DZA": "Algeria", "LBY": "Libya", "IND": "India", "PAK": "Pakistan",
             "PHL": "Philippines", "BGD": "Bangladesh", "NPL": "Nepal", "LKA": "Sri Lanka",
             "IDN": "Indonesia", "MYS": "Malaysia", "NGA": "Nigeria", "KEN": "Kenya",
             "GBR": "United Kingdom", "USA": "United States", "CAN": "Canada", "ARE": "United Arab Emirates",
             "KWT": "Kuwait", "QAT": "Qatar", "BHR": "Bahrain", "OMN": "Oman", "TUR": "Turkey"}

def _best_window(target: str, words: list[str], arabic: bool) -> tuple[str, float]:
    """Most similar run of words in a document to the applicant's name."""
    import difflib
    from . import arabic as ar
    norm = ar.normalize if arabic else (lambda x: x.upper())
    tgt = norm(target)
    n = len(tgt.split())
    best, best_sc = "", 0.0
    for k in (n, n - 1, n + 1):
        if k < 2:
            continue
        for i in range(0, max(0, len(words) - k + 1)):
            cand = " ".join(words[i:i + k])
            sc = difflib.SequenceMatcher(None, tgt, norm(cand)).ratio()
            if sc > best_sc:
                best, best_sc = cand, sc
    return best, best_sc


def _fix_number_prefix(r) -> None:
    """Check digits can't tell P from Z (same weight). Use the country's known
    passport-number prefixes (Sudan: P/D/S) to settle it."""
    prof = kb.passport_profile(r.nationality)
    pre = prof.get("number_prefixes")
    num = r.passport_number
    if not pre or not num or num[0] in pre:
        return
    from .mrz import check_digit
    cd = check_digit(num)
    for p in pre:
        if check_digit(p + num[1:]) == cd:
            r.passport_number = p + num[1:]
            r.failed_checks = [f for f in r.failed_checks if f != "passport_number"]
            return


ORDER = ["passport", "degree", "internship", "postgraduate", "license",
         "experience", "good_standing", "name_change", "other"]


def _pair_translations(docs: list[dict]) -> None:
    for t in [d for d in docs if d["doc_type"] == "translation"]:
        target = t.get("fields", {}).get("translation_of", "")
        cands = [d for d in docs if d["doc_type"] == target and not d.get("translation_file")]
        foreign = [d for d in cands if (d.get("fields", {}).get("language", "")[:2].lower()
                                        not in ("en", "ar", ""))]
        pick = (foreign or cands or [None])[0]
        if pick:
            pick["translation_file"] = t["source_files"][0]
            t["merged_into"] = pick["id"]
            # translation carries English text: use it to fill blanks
            for k, v in t.get("fields", {}).items():
                if v and not pick["fields"].get(k) and k not in ("translation_of", "translator", "language"):
                    pick["fields"][k] = v


def run(folder: str | Path, settings: dict, out_dir: str | Path | None = None) -> dict:
    folder = Path(folder)
    out_dir = Path(out_dir or folder / "_dataflow_ready")
    files = sorted(p for p in folder.iterdir()
                   if p.is_file() and p.suffix.lower() in ocr.SUPPORTED and not p.name.startswith("."))
    if not files:
        raise SystemExit(f"[X] لا توجد ملفات PDF أو صور في الفولدر: {folder}\n"
                         "    حط صورة الجواز والشهادات في الفولدر ثم أعد المحاولة.")

    use_ai = settings.get("use_ai", True) and extract.ai_available()
    model = settings.get("ai_model", "claude-sonnet-5-5")
    console.print(f"[bold]📂 {len(files)} ملف[/] — الاستخراج: {'AI + MRZ' if use_ai else 'OCR + MRZ (بدون AI)'}")

    applicant: dict = {}
    docs: list[dict] = []
    texts: list[str] = []
    for i, f in enumerate(files, 1):
        console.print(f"  [{i}/{len(files)}] {f.name} ...", end=" ")
        loaded = ocr.load(f)
        mrz_res = None
        if classify.from_filename(f.name) in (None, "passport"):
            if ocr.tesseract_ok():
                loaded.pages[0] = ocr.deskew(ocr.orient(loaded.pages[0]))
            mrz_res = mrz.read_passport(loaded.pages[0], loaded.text) if ocr.tesseract_ok() else None
            if mrz_res:
                _fix_number_prefix(mrz_res)
            if (not mrz_res or not mrz_res.checks_passed) and use_ai and \
                    (classify.from_filename(f.name) == "passport" or not ocr.tesseract_ok()):
                try:
                    lines = extract.extract_mrz_ai(loaded.pages[0], model)
                    if lines:
                        ai_res = mrz.parse(lines)
                        if ai_res.checks_passed or not mrz_res:
                            mrz_res = ai_res
                except Exception as e:
                    console.print(f"[yellow](AI MRZ: {e})[/]", end=" ")
        dtype, conf, method = classify.classify(f.name, loaded.text, bool(mrz_res and mrz_res.checks_passed))
        doc = {"id": f"doc{i}", "source_files": [f.name], "doc_type": dtype,
               "classified_by": method, "confidence": conf, "fields": {}, "text_source": loaded.text_source}

        if dtype == "passport" and mrz_res:
            full_tokens = (mrz_res.given_names + " " + mrz_res.surname).split()
            applicant.update({"surname": mrz_res.surname, "given_names": mrz_res.given_names,
                              "full_name": " ".join(full_tokens),
                              # DataFlow form: first / middle / last as the name reads on the passport
                              "first_name": full_tokens[0] if full_tokens else "",
                              "middle_name": " ".join(full_tokens[1:-1]),
                              "last_name": full_tokens[-1] if len(full_tokens) > 1 else "",
                              "birth_date": mrz_res.birth_date, "sex": mrz_res.sex,
                              "gender": {"M": "Male", "F": "Female"}.get(mrz_res.sex, ""),
                              "nationality": mrz_res.nationality,
                              "nationality_name": COUNTRIES.get(mrz_res.nationality, mrz_res.nationality),
                              "passport": mrz_res.to_dict()})
            doc["fields"] = {"passport_number": mrz_res.passport_number,
                             "expiry_date": mrz_res.expiry_date}
            if ocr.tesseract_ok():
                try:
                    viz = read_viz(loaded.pages[0], mrz_res)
                except Exception as e:
                    viz = {"error": str(e)}
                applicant["passport_viz"] = viz
                for k in ("name_ar", "national_no", "place_of_birth", "place_of_issue", "issue_date"):
                    if viz.get(k):
                        applicant[k] = viz[k]
                        doc["fields"][k] = viz[k]
            doc["confidence"] = 0.99 if mrz_res.checks_passed else 0.5
        elif dtype != "passport":
            try:
                res = (extract.extract_ai(loaded.pages, dtype, model) if use_ai
                       else extract.extract_fallback(loaded.text, dtype))
            except Exception as e:  # network/key problems -> fallback, never crash
                console.print(f"[yellow](AI فشل: {e}; استخدام الاحتياطي)[/]", end=" ")
                res = extract.extract_fallback(loaded.text, dtype)
            if res.get("doc_type") in classify.DOC_TYPES and method != "filename":
                doc["doc_type"] = res["doc_type"]
            doc["fields"] = res.get("fields", {})
            doc["confidence"] = res.get("confidence", conf)
            doc["notes"] = res.get("notes", "")
            doc["extracted_by"] = res.get("method")
        console.print(f"[green]{classify.DOC_TYPES[doc['doc_type']]}[/] ({doc['confidence']})")
        docs.append(doc)
        texts.append(loaded.text)

    # fallback: locate the applicant's name line in each document's text
    if applicant.get("surname"):
        for d, txt in zip(docs, texts):
            f = d.get("fields", {})
            if d["doc_type"] != "passport" and "name_on_document" in f and not f["name_on_document"]:
                for line in txt.splitlines():
                    up = line.upper()
                    if applicant["surname"] in up and applicant.get("first_name", "~") in up:
                        f["name_on_document"] = re.sub(r"^(DR\.?|NAME:)\s*", "", line.strip(), flags=re.I)
                        f["name_on_document"] = re.sub(r"^.*?(?=" + re.escape(applicant["first_name"]) + ")", "", f["name_on_document"].upper())
                        f["name_on_document"] = re.split(r"\s+(HAS|IS|WHO)\b", f["name_on_document"])[0].strip()
                        break

    # find the applicant's own name inside each document (beats generic patterns)
    name_ar = applicant.get("name_ar", "")
    full_en = applicant.get("full_name", "")
    for d, txt in zip(docs, texts):
        if d["doc_type"] == "passport" or "name_on_document" not in d.get("fields", {}):
            continue
        f = d["fields"]
        if name_ar:
            hit, sc = _best_window(name_ar, re.findall(r"[\u0600-\u06FF]+", arabic.normalize(txt)), arabic=True)
            if sc >= 0.72:
                f["name_on_document_ar"] = hit
        if full_en:
            hit, sc = _best_window(full_en, re.findall(r"[A-Z][A-Za-z'\-]*", txt.upper()), arabic=False)
            if sc >= 0.8:
                f["name_on_document"] = hit
            elif f.get("name_on_document_ar") and (not f.get("name_on_document") or re.search(r"[\u0600-\u06FF]", f["name_on_document"])):
                f["name_on_document"] = f["name_on_document_ar"]

    # if a name differs from the passport only by OCR spacing, use the passport spelling
    full = f"{applicant.get('given_names', '')} {applicant.get('surname', '')}".strip()
    if full:
        letters = lambda x: re.sub(r"[^A-Z]", "", (x or "").upper())
        for d in docs:
            nm = d.get("fields", {}).get("name_on_document", "")
            if nm and letters(nm) == letters(full):
                d["fields"]["name_on_document"] = full
            elif nm and sorted(letters(full)) == sorted(letters(nm)) and len(letters(nm)) == len(letters(full)):
                pass

    _pair_translations(docs)

    # prepare upload files
    counters: dict[str, int] = {}
    for d in sorted(docs, key=lambda d: ORDER.index(d["doc_type"]) if d["doc_type"] in ORDER else 99):
        if d.get("merged_into"):
            continue
        counters[d["doc_type"]] = counters.get(d["doc_type"], 0) + 1
        n = counters[d["doc_type"]]
        base = f"{ORDER.index(d['doc_type']) if d['doc_type'] in ORDER else 9:02d}_{d['doc_type']}{'_' + str(n) if n > 1 else ''}"
        sources = [folder / d["source_files"][0]]
        if d.get("translation_file"):
            sources.append(folder / d["translation_file"])
        d["prepared"] = prepare.build_pdf(sources, out_dir / f"{base}.pdf", settings.get("max_file_mb", 5))
        if d["doc_type"] == "passport":
            d["prepared_jpg"] = prepare.build_jpg(sources[0], out_dir / f"{base}.jpg")

    case = {"created": datetime.now().isoformat(timespec="seconds"),
            "ocr_available": ocr.tesseract_ok(), "ai_used": use_ai,
            "source_folder": str(folder.resolve()), "output_folder": str(out_dir.resolve()),
            "settings": settings, "applicant": applicant, "documents": docs,
            "approved": False}
    case["issues"] = validate.run(case)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
    return case
