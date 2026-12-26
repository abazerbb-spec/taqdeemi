"""Knowledge base: universities, licensing bodies, degree terms, passport profiles.

Lets OCR text be matched (fuzzy, Arabic or English) to a known institution so the
platform returns the official English name, city and country even from a noisy
scan. Extend the JSON files in dfbot/knowledge/ to teach it new institutions.
"""
from __future__ import annotations

import difflib
import json
import re
from functools import lru_cache
from pathlib import Path

from . import arabic

DIR = Path(__file__).parent / "knowledge"


@lru_cache(None)
def load(name: str):
    return json.loads((DIR / f"{name}.json").read_text(encoding="utf-8"))


def _en_norm(s: str) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[^a-z ]+", " ", s)
    s = re.sub(r"\b(the|of|for|and|in)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _best(text: str, entries: list[dict], min_score: float) -> tuple[dict | None, float]:
    """Fuzzy-find the entry whose English and/or Arabic name best appears in text.
    An entry confirmed in BOTH languages beats one found in a single language."""
    t_en = _en_norm(text)
    t_ar = arabic.normalize(text)
    best, best_sc, best_total = None, 0.0, 0.0
    for e in entries:
        en_sc = 0.0
        for n in [e["en"], *e.get("aliases", [])]:
            ne = _en_norm(n)
            if not ne:
                continue
            sc = 1.0 if f" {ne} " in f" {t_en} " else _window_ratio(ne, t_en)
            en_sc = max(en_sc, sc)
        na = arabic.normalize(e.get("ar", ""))
        ar_sc = (1.0 if na and na in t_ar else _window_ratio(na, t_ar)) if na and t_ar else 0.0
        top = max(en_sc, ar_sc)
        total = top + (0.5 * min(en_sc, ar_sc) if min(en_sc, ar_sc) >= min_score else 0) + len(e["en"]) / 10000
        if top >= min_score and total > best_total:
            best, best_sc, best_total = e, top, total
    return (best, best_sc) if best else (None, 0.0)


def _window_ratio(needle: str, hay: str) -> float:
    """Best similarity of needle against any same-length window of hay (word-aligned)."""
    if not hay or not needle:
        return 0.0
    words = hay.split()
    n = len(needle.split())
    best = 0.0
    for i in range(0, max(1, len(words) - n + 1)):
        for k in (n - 1, n, n + 1):
            if k <= 0:
                continue
            chunk = " ".join(words[i:i + k])
            r = difflib.SequenceMatcher(None, needle, chunk).ratio()
            if r > best:
                best = r
    return best


def match_university(text: str) -> dict | None:
    e, sc = _best(text, load("universities"), 0.86)
    return dict(e, score=round(min(sc, 1.0), 2)) if e else None


def match_body(text: str) -> dict | None:
    e, sc = _best(text, load("bodies"), 0.86)
    return dict(e, score=round(min(sc, 1.0), 2)) if e else None


def match_field(text: str) -> dict:
    """Specialty from Arabic or English text -> {'en', 'major', 'full_degree'}."""
    t_ar = arabic.normalize(text)
    for f in load("degrees")["fields"]:
        if any(arabic.normalize(a) in t_ar for a in f["ar"]) or any(re.search(p, text, re.I) for p in f["patterns"]):
            return f
    return {}


def match_level(text: str) -> tuple[str, str]:
    """('Bachelor of Science (B.Sc.)', 'degree') etc. from Arabic text."""
    t_ar = arabic.normalize(text)
    for lv in load("degrees")["levels"]:
        if any(arabic.normalize(a) in t_ar for a in lv["ar"]):
            return lv["en"], lv["level"]
    return "", ""


def grade(text: str) -> str:
    t = arabic.normalize(text)
    for ar, en in sorted(load("degrees")["grades"].items(), key=lambda kv: -len(kv[0])):
        if arabic.normalize(ar) in t:
            return en
    return ""


def passport_profile(code: str) -> dict:
    p = load("passports")
    return p.get(code) or p["default"]


def closest_place(word: str, places: list[str]) -> str:
    m = difflib.get_close_matches(word.upper(), places, n=1, cutoff=0.75)
    return m[0] if m else word.upper()


# ---------------- names: English (passport) -> Arabic ----------------
@lru_cache(None)
def _name_index() -> dict:
    data = load("names")
    idx = {}
    for ar, ens in data["names"].items():
        for e in ens:
            idx.setdefault(e, []).append(ar)
    abd = {}
    for ar, ens in data["abd"].items():
        for e in ens:
            abd.setdefault(e, []).append(ar)
    return {"names": idx, "abd": abd, "prefixes": data["prefixes"]}


def arabic_options(token: str) -> list[str]:
    """Possible Arabic spellings of one English name token (e.g. ABDELMOEZ -> عبدالمعز)."""
    token = token.upper()
    ix = _name_index()
    if token in ix["names"]:
        return ix["names"][token]
    for p in ix["prefixes"]:
        if token.startswith(p) and len(token) > len(p) + 1:
            rest = token[len(p):]
            for r in (rest, rest[2:] if rest.startswith(("EL", "AL")) else rest):
                if r in ix["abd"]:
                    return ["عبد" + a for a in ix["abd"][r]]
    return []


def arabic_name(name_en: str, ocr_text: str = "") -> tuple[str, float]:
    """Build the Arabic full name from the English passport name, confirming each
    word against Arabic words seen by OCR on the page. Returns (name, share_confirmed)."""
    raw = {}
    for w in re.findall(r"[\u0600-\u06FF]{2,}", ocr_text or ""):
        raw.setdefault(arabic.normalize(w), w)
    seen = set(raw)
    out, confirmed, known = [], 0, 0
    for tok in name_en.split():
        opts = arabic_options(tok)
        if not opts:
            out.append("")
            continue
        known += 1
        pick = opts[0]
        for o in opts:
            no = arabic.normalize(o)
            if no in seen:
                pick, confirmed = raw[no], confirmed + 1      # spelling exactly as printed
                break
            if any(difflib.SequenceMatcher(None, no, s).ratio() >= 0.8 for s in seen):
                pick, confirmed = o, confirmed + 1
                break
        out.append(pick)
    if not known:
        return "", 0.0
    return " ".join(w for w in out if w), confirmed / max(1, len(name_en.split()))
