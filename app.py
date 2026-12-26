#!/usr/bin/env python3
"""منصة تسجيل داتافلو للكوادر الطبية — local web interface.

Run:  python app.py   (or double-click start.bat)
Opens http://127.0.0.1:8765 in your browser. Everything stays on this computer.
"""
from __future__ import annotations

import io
import json
import sys
import os
import re
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory
from rich.console import Console

import subprocess
import sys

from dfbot import intake, ocr, portal, validate
from dfbot.classify import DOC_TYPES
from dfbot.ocr import SUPPORTED

if getattr(sys, "frozen", False):              # running as the packaged .exe
    ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))   # bundled read-only files
    DATA = Path(sys.executable).resolve().parent                        # writable: next to the .exe
else:
    ROOT = DATA = Path(__file__).resolve().parent
if os.environ.get("TAQDEEMI_DATA"):                                    # cloud: writable data folder
    DATA = Path(os.environ["TAQDEEMI_DATA"]).resolve()
    DATA.mkdir(parents=True, exist_ok=True)
WEB = ROOT / "web"
APPLICANTS = DATA / "applicants"
SETTINGS_FILE = DATA / "settings.json"
AUTH = json.loads((ROOT / "authorities.json").read_text(encoding="utf-8"))
PORT = int(os.environ.get("PORT", "8765"))
CLOUD = os.environ.get("TAQDEEMI_CLOUD") == "1"
APP_NAME = "Taqdeemi"
APP_VERSION = "2.1.0"
AUTHOR = "Abazar Bakheet"

app = Flask(__name__, static_folder=None)
APPLICANTS.mkdir(exist_ok=True)


# ---------------- settings ----------------
def load_settings() -> dict:
    if SETTINGS_FILE.exists():
        return with_defaults(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    return with_defaults({"api_key": "", "use_ai": True, "ai_model": "claude-sonnet-5-5"})


def with_defaults(s: dict) -> dict:
    s.setdefault("service_fee_basic", 200)
    s.setdefault("service_fee_full", 300)
    s.setdefault("service_fee_addon", 100)
    s.setdefault("contact_whatsapp", "")
    s.setdefault("contact_email", "")
    s.setdefault("allow_phone", True)
    if CLOUD:
        s["allow_phone"] = True
        if os.environ.get("ACCESS_PIN"):
            s["access_pin"] = os.environ["ACCESS_PIN"].strip()
        elif os.environ.get("PIN_SEED"):  # stable 6-digit PIN derived from a secret Render generates
            import hashlib
            s["access_pin"] = f"{int(hashlib.sha256(os.environ['PIN_SEED'].encode()).hexdigest(), 16) % 900000 + 100000}"
    if not s.get("access_pin"):
        import secrets
        s["access_pin"] = f"{secrets.randbelow(900000) + 100000}"
        try:
            SETTINGS_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    s.setdefault("service_fee_missing", 50)
    return s


def apply_key(s: dict):
    if s.get("api_key"):
        os.environ["ANTHROPIC_API_KEY"] = s["api_key"]


apply_key(load_settings())


def authority(aid: str) -> dict:
    return next((a for a in AUTH["authorities"] if a["id"] == aid), AUTH["authorities"][0])


def find_package(a: dict, group: str):
    idx = a.get("group_package", {}).get(group)
    pk = a.get("packages", [])
    return pk[idx] if idx is not None and idx < len(pk) else None


def package_hint(a: dict, group: str, lang: str = "ar") -> str:
    p = find_package(a, group)
    if not p:
        return "the package that matches your profession" if lang == "en" else "الباقة المناسبة لتخصصك"
    if lang == "en":
        return " — ".join(x for x in (p.get("name_en"), p.get("includes_en"), p.get("price_en")) if x)
    return " — ".join(x for x in (p["name"], p["includes"], p["price"]) if x)


# ---------------- applicants ----------------
SAFE = re.compile(r"[^\w.\- ]+", re.UNICODE)


def safe_name(name: str) -> str:
    name = SAFE.sub("_", Path(name).name).strip(" ._") or "file"
    return name[:120]


def adir(aid: str) -> Path:
    d = APPLICANTS / safe_name(aid)
    if not d.is_dir():
        raise FileNotFoundError(aid)
    return d


def read_json(p: Path, default):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def write_json(p: Path, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def list_files(d: Path) -> list[dict]:
    out = []
    for f in sorted(d.iterdir()):
        if f.is_file() and f.suffix.lower() in SUPPORTED:
            slot = f.name.split("__", 1)[0] if "__" in f.name else "auto"
            out.append({"name": f.name, "slot": slot if slot in DOC_TYPES else "auto",
                        "display": f.name.split("__", 2)[-1], "bytes": f.stat().st_size})
    return out


MODES = ("new", "addon", "missing")


def build_settings(form: dict) -> dict:
    a = authority(form.get("authority", "scfhs"))
    group = form.get("profession_group", "")
    s = load_settings()
    mode = form.get("mode") if form.get("mode") in MODES else "new"
    extra = [t for t in form.get("addon_types", []) if t in DOC_TYPES and t not in ("passport", "other")]
    base = {
        "authority": a["id"], "territory": a["territory"], "entity": a["entity"],
        "country": a["territory"],
        "email": form.get("email", "").strip(), "phone": form.get("phone", "").strip(),
        "profession": form.get("profession", "").strip(), "profession_group": group,
        "reference": form.get("reference", "").strip(),
        "required_docs": a["required"].get(group, ["passport", "degree"]),
        "package_hint": package_hint(a, group),
        "package_hint_en": package_hint(a, group, "en"),
        "use_ai": s.get("use_ai", True), "ai_model": s.get("ai_model", "claude-sonnet-5-5"),
        "max_file_mb": 5,
    }
    base.update(mode=mode, case_number=form.get("case_number", "").strip().upper(),
                passport_number_form=form.get("passport_number", "").strip().upper(), addon_types=extra)
    if mode != "new":
        base["required_docs"] = extra            # only what is being added / was requested
        base["package_hint"] = base["package_hint_en"] = ""
    return base


JOBS: dict[str, dict] = {}   # applicant id -> intake job status


def run_intake(aid: str):
    d = adir(aid)
    job = JOBS[aid]
    buf = io.StringIO()
    intake.console = Console(file=buf, width=120, force_terminal=False, color_system=None)
    try:
        form = read_json(d / "applicant.json", {})
        settings = build_settings(form)
        apply_key(load_settings())
        job["log"] = buf
        case = intake.run(d, settings, d / "_dataflow_ready")
        job.update(state="done", case=case)
    except SystemExit as e:
        job.update(state="error", error=str(e))
    except Exception as e:  # show any problem in the UI
        job.update(state="error", error=f"{type(e).__name__}: {e}")


# ---------------- runner bridge ----------------
class UIBridge:
    def __init__(self):
        self.lines: list[str] = []
        self.waiting = None
        self.event = threading.Event()
        self.state = "idle"
        self.error = ""
        self.cmds: list[dict] = []      # remote-screen input queued by the browser UI
        self.screen: bytes | None = None
        self.screen_at = 0.0
        self.pump = None                # set by the runner; runs on the Playwright thread
        self.remote = False

    def say(self, text, end="\n"):
        if self.lines and not self.lines[-1].endswith("\n"):
            self.lines[-1] += text + ("\n" if end == "\n" else end)
        else:
            self.lines.append(text + ("\n" if end == "\n" else end))


    def wait(self, msg, kind="manual"):
        self.event.clear()
        self.waiting = {"message": msg, "kind": kind, "since": time.time(), "remote": self.remote}
        while not self.event.wait(0.35):
            if self.pump:
                try:
                    self.pump()
                except Exception as e:
                    self.say(f"(screen) {type(e).__name__}: {e}")
        self.waiting = None


RUN = {"bridge": None, "applicant": None}


def run_submit(aid: str, dry: bool, lang: str = "ar"):
    bridge = RUN["bridge"]
    d = adir(aid)
    try:
        case = read_json(d / "_dataflow_ready" / "case.json", None)
        case["settings"] = {**case["settings"], **build_settings(read_json(d / "applicant.json", {}))}
        case["approved"] = True
        flow = {"addon": "flow_addon.yaml", "missing": "flow_missing.yaml"}.get(case["settings"].get("mode"), "flow.yaml")
        bridge.remote = CLOUD
        portal.Runner(case, ROOT / flow, d / "_dataflow_ready", dry_run=dry, ui=bridge, lang=lang,
                      headless=CLOUD).run()
        bridge.state = "done"
    except Exception as e:
        bridge.state, bridge.error = "error", f"{type(e).__name__}: {e}"


# ---------------- phone access (same Wi-Fi) ----------------
from flask import make_response, redirect


def _is_local() -> bool:
    if CLOUD:  # behind a proxy every request must pass the PIN
        return False
    return request.remote_addr in ("127.0.0.1", "::1")


def lan_ip() -> str:
    import socket
    try:
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sk.connect(("8.8.8.8", 80))
        ip = sk.getsockname()[0]
        sk.close()
        return ip
    except Exception:
        return ""


@app.before_request
def pin_gate():
    if _is_local() or request.path in ("/login",) or request.path.startswith("/web/fonts") or request.path.startswith("/web/brand"):
        return None
    s = load_settings()
    if not s.get("allow_phone"):
        return ("Phone access is off", 403)
    if request.cookies.get("pin") == s["access_pin"]:
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": "login"}), 401
    return redirect("/login")


@app.route("/login", methods=["GET", "POST"])
def login():
    s = load_settings()
    err = ""
    if request.method == "POST":
        if request.form.get("pin", "").strip() == s["access_pin"]:
            r = make_response(redirect("/"))
            r.set_cookie("pin", s["access_pin"], max_age=60 * 60 * 24 * 30, httponly=True, samesite="Lax")
            return r
        err = "رمز غير صحيح · Wrong PIN"
    return f"""<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{APP_NAME}</title><link rel="stylesheet" href="/web/app.css"></head><body>
<main style="max-width:420px;text-align:center;padding-top:60px"><img src="/web/brand/logo.svg" style="width:96px">
<h1 style="margin-top:14px">تقديمي · Taqdeemi</h1><p class="muted">أدخل رمز الدخول الظاهر في «حول البرنامج» على الكمبيوتر<br>Enter the access PIN shown on the computer</p>
<form method="post" class="card"><input name="pin" inputmode="numeric" autocomplete="one-time-code" maxlength="6" style="width:100%;font-size:26px;text-align:center;letter-spacing:.3em" autofocus>
<button class="primary big" style="width:100%;margin-top:14px">دخول · Enter</button><p style="color:var(--err)">{err}</p></form>
<span class="sig stacked" style="font-size:15px"><span class="by">CREATED &amp; POWERED BY</span><span class="name">Abazar Bakheet</span></span></main></body></html>"""


@app.get("/api/phone")
def phone_info():
    if not _is_local():
        return jsonify({"error": "local only"}), 403
    s = load_settings()
    ip = lan_ip()
    url = f"http://{ip}:{PORT}" if ip else ""
    qr = ""
    if url:
        try:
            import base64, io as _io, qrcode
            img = qrcode.make(url, border=2)
            buf = _io.BytesIO()
            img.save(buf, format="PNG")
            qr = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
        except Exception:
            qr = ""
    return jsonify({"url": url, "pin": s["access_pin"], "qr": qr, "enabled": s.get("allow_phone", True)})


# ---------------- routes ----------------
@app.get("/")
def index():
    return send_from_directory(WEB, "index.html")


@app.get("/web/<path:p>")
def web(p):
    return send_from_directory(WEB, p)


@app.get("/api/config")
def config():
    s = load_settings()
    return jsonify({"authorities": AUTH["authorities"], "professions": AUTH["professions"],
                    "portal_steps": AUTH.get("portal_steps", []), "doc_types": DOC_TYPES,
                    "rates": AUTH.get("currency_per_usd", {}),
                    "settings": {"has_key": bool(s.get("api_key")), "use_ai": s.get("use_ai", True),
                                 "service_fee_basic": s["service_fee_basic"], "service_fee_full": s["service_fee_full"],
                                 "service_fee_addon": s["service_fee_addon"], "service_fee_missing": s["service_fee_missing"]},
                    "modes": AUTH.get("service_modes", []),
                    "app": {"name": APP_NAME, "version": APP_VERSION, "author": AUTHOR,
                            "photo": (WEB / "brand" / "abazar.jpg").exists(),
                            "whatsapp": s.get("contact_whatsapp", ""), "email": s.get("contact_email", "")}})


INSTALL = {"state": "idle", "log": ""}


@app.get("/api/health")
def health():
    ok = ocr.tesseract_ok(recheck=INSTALL["state"] in ("done", "error"))
    return jsonify({"tesseract": ok, "langs": sorted(ocr._STATE.get("langs", [])),
                    "ai": bool(load_settings().get("api_key") or os.environ.get("ANTHROPIC_API_KEY")),
                    "windows": sys.platform.startswith("win") and not CLOUD, "cloud": CLOUD,
                    "install": INSTALL["state"]})


def _install_tesseract():
    INSTALL.update(state="running", log="")
    try:
        r = subprocess.run(["winget", "install", "-e", "--id", "UB-Mannheim.TesseractOCR", "--silent",
                            "--accept-package-agreements", "--accept-source-agreements"],
                           capture_output=True, text=True, timeout=900)
        INSTALL["log"] = (r.stdout or "")[-1500:] + (r.stderr or "")[-500:]
        INSTALL["state"] = "done" if ocr.tesseract_ok(recheck=True) else "error"
    except Exception as e:
        INSTALL.update(state="error", log=str(e))


@app.post("/api/install_ocr")
def install_ocr():
    if not sys.platform.startswith("win"):
        return jsonify({"error": "Windows only"}), 400
    if INSTALL["state"] != "running":
        threading.Thread(target=_install_tesseract, daemon=True).start()
    return jsonify({"ok": True})


@app.post("/api/settings")
def save_settings():
    s = load_settings()
    body = request.get_json(force=True)
    if body.get("api_key"):
        s["api_key"] = body["api_key"].strip()
    if "use_ai" in body:
        s["use_ai"] = bool(body["use_ai"])
    for k in ("contact_whatsapp", "contact_email"):
        if k in body:
            s[k] = str(body[k]).strip()[:80]
    for k in ("service_fee_basic", "service_fee_full", "service_fee_addon", "service_fee_missing"):
        if k in body:
            try:
                s[k] = max(0, float(body[k]))
            except (TypeError, ValueError):
                pass
    write_json(SETTINGS_FILE, s)
    apply_key(s)
    return jsonify({"ok": True, "has_key": bool(s.get("api_key")),
                    **{k: s[k] for k in ("service_fee_basic", "service_fee_full", "service_fee_addon", "service_fee_missing")}})


@app.get("/api/applicants")
def applicants():
    out = []
    for d in sorted(APPLICANTS.iterdir(), reverse=True):
        if d.is_dir():
            form = read_json(d / "applicant.json", {})
            case = read_json(d / "_dataflow_ready" / "case.json", {})
            ap = case.get("applicant", {})
            out.append({"id": d.name, "email": form.get("email", ""), "authority": form.get("authority", ""),
                        "mode": form.get("mode", "new"), "case_number": form.get("case_number", ""),
                        "name": f"{ap.get('given_names', '')} {ap.get('surname', '')}".strip(),
                        "files": len(list_files(d)), "analyzed": bool(case)})
    return jsonify(out)


@app.post("/api/applicants")
def new_applicant():
    aid = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = APPLICANTS / aid
    d.mkdir()
    write_json(d / "applicant.json", request.get_json(silent=True) or {})
    return jsonify({"id": aid})


@app.get("/api/applicants/<aid>")
def get_applicant(aid):
    d = adir(aid)
    return jsonify({"id": aid, "form": read_json(d / "applicant.json", {}), "files": list_files(d),
                    "case": read_json(d / "_dataflow_ready" / "case.json", None)})


@app.post("/api/applicants/<aid>/form")
def save_form(aid):
    d = adir(aid)
    write_json(d / "applicant.json", request.get_json(force=True))
    return jsonify({"ok": True})


@app.post("/api/applicants/<aid>/files")
def upload(aid):
    d = adir(aid)
    slot = request.form.get("slot", "auto")
    for f in request.files.getlist("files"):
        name = safe_name(f.filename or "file")
        if Path(name).suffix.lower() not in SUPPORTED:
            return jsonify({"error": f"نوع ملف غير مدعوم: {name} (PDF أو صور فقط)"}), 400
        if slot in DOC_TYPES and slot != "auto":
            n = sum(1 for x in d.iterdir() if x.name.startswith(slot + "__")) + 1
            name = f"{slot}__{n}__{name}"
        f.save(d / name)
    return jsonify({"files": list_files(d)})


@app.delete("/api/applicants/<aid>/files/<name>")
def delete_file(aid, name):
    d = adir(aid)
    p = d / safe_name(name)
    if p.exists() and p.parent == d:
        p.unlink()
    return jsonify({"files": list_files(d)})


@app.get("/api/applicants/<aid>/preview/<name>")
def preview(aid, name):
    return send_from_directory(adir(aid), safe_name(name))


@app.post("/api/applicants/<aid>/analyze")
def analyze(aid):
    d = adir(aid)
    write_json(d / "applicant.json", request.get_json(force=True))
    if JOBS.get(aid, {}).get("state") == "running":
        return jsonify({"state": "running"})
    JOBS[aid] = {"state": "running", "started": time.time()}
    threading.Thread(target=run_intake, args=(aid,), daemon=True).start()
    return jsonify({"state": "running"})


@app.get("/api/applicants/<aid>/analyze")
def analyze_status(aid):
    job = JOBS.get(aid, {"state": "idle"})
    log = job.get("log")
    return jsonify({"state": job["state"], "error": job.get("error", ""),
                    "log": log.getvalue() if log else "", "case": job.get("case")})


@app.post("/api/applicants/<aid>/case")
def save_case(aid):
    d = adir(aid)
    path = d / "_dataflow_ready" / "case.json"
    case = read_json(path, None)
    body = request.get_json(force=True)
    by_id = {x["id"]: x for x in case["documents"]}
    for upd in body.get("documents", []):
        doc = by_id.get(upd["id"])
        if not doc:
            continue
        if upd.get("doc_type") and upd["doc_type"] != doc["doc_type"]:
            doc["doc_type"], doc["classified_by"] = upd["doc_type"], "manual"
        doc["fields"].update(upd.get("fields", {}))
        doc["confidence"] = max(doc.get("confidence", 0), 0.95) if upd.get("reviewed") else doc.get("confidence")
    if "applicant" in body:
        ap = case.setdefault("applicant", {})
        pp = ap.setdefault("passport", {})
        for k, v in body["applicant"].items():
            if k in ("name_ar", "national_no", "place_of_birth", "issue_date", "place_of_issue"):
                ap[k] = v
                continue
            if k in ("passport_number", "expiry_date"):
                if v and v != pp.get(k):
                    pp[k] = v
                    pp["manual"] = True
            else:
                if v != ap.get(k) and k in ("given_names", "surname", "birth_date") and not pp.get("checks_passed"):
                    pp["manual"] = True
                ap[k] = v
        full = (ap.get("given_names", "") + " " + ap.get("surname", "")).split()
        ap["full_name"] = " ".join(full)
        ap["first_name"] = full[0] if full else ""
        ap["middle_name"] = " ".join(full[1:-1])
        ap["last_name"] = full[-1] if len(full) > 1 else ""
        ap["gender"] = ap.get("gender", "")
        for pdoc in case["documents"]:
            if pdoc["doc_type"] == "passport":
                pdoc["fields"].update({k: pp.get(k, "") for k in ("passport_number", "expiry_date")})
    case["settings"] = {**case["settings"], **build_settings(read_json(d / "applicant.json", {}))}
    case["issues"] = validate.run(case)
    write_json(path, case)
    return jsonify({"case": case})


@app.post("/api/applicants/<aid>/submit")
def submit(aid):
    if RUN["bridge"] and RUN["bridge"].state == "running":
        return jsonify({"error": "يوجد تقديم قيد التنفيذ حالياً — انتظر حتى يكتمل"}), 409
    case = read_json(adir(aid) / "_dataflow_ready" / "case.json", None)
    if not case:
        return jsonify({"error": "اقرأ المستندات أولاً"}), 400
    errs = [i for i in case.get("issues", []) if i["level"] == "error"]
    body = request.get_json(silent=True) or {}
    dry = bool(body.get("dry"))
    lang = "en" if body.get("lang") == "en" else "ar"
    if errs and not dry:
        return jsonify({"error": f"يوجد {len(errs)} خطأ يجب حله قبل التقديم"}), 400
    RUN["bridge"], RUN["applicant"] = UIBridge(), aid
    RUN["bridge"].state = "running"
    threading.Thread(target=run_submit, args=(aid, dry, lang), daemon=True).start()
    return jsonify({"ok": True})


@app.get("/api/run")
def run_status():
    b = RUN["bridge"]
    if not b:
        return jsonify({"state": "idle", "lines": []})
    return jsonify({"state": b.state, "lines": b.lines[-400:], "waiting": b.waiting,
                    "error": b.error, "applicant": RUN["applicant"]})


@app.get("/api/run/screen")
def run_screen():
    b = RUN["bridge"]
    if not b or not b.screen:
        return ("", 204)
    r = make_response(b.screen)
    r.headers["Content-Type"] = "image/jpeg"
    r.headers["Cache-Control"] = "no-store"
    return r


@app.post("/api/run/input")
def run_input():
    b = RUN["bridge"]
    if not b or not b.waiting:
        return jsonify({"error": "not waiting"}), 409
    c = request.get_json(force=True) or {}
    if c.get("type") not in ("click", "text", "key", "scroll"):
        return jsonify({"error": "bad input"}), 400
    if c["type"] == "key" and c.get("key") not in ("Enter", "Tab", "Backspace", "Escape", "ArrowDown", "ArrowUp", "Space"):
        return jsonify({"error": "bad key"}), 400
    if len(b.cmds) < 50:
        b.cmds.append({k: c.get(k) for k in ("type", "x", "y", "text", "key", "dy")})
    return jsonify({"ok": True})


@app.post("/api/run/continue")
def run_continue():
    if RUN["bridge"]:
        RUN["bridge"].event.set()
    return jsonify({"ok": True})


@app.errorhandler(FileNotFoundError)
def nf(e):
    return jsonify({"error": "غير موجود"}), 404


if __name__ == "__main__":
    url = f"http://127.0.0.1:{PORT}"
    s = load_settings()
    host = "0.0.0.0" if s.get("allow_phone", True) else "127.0.0.1"
    ip = lan_ip()
    print(f"\n  {APP_NAME} v{APP_VERSION} — CREATED & POWERED BY {AUTHOR}")
    print(f"  Computer: {url}")
    if host == "0.0.0.0" and ip and not CLOUD:
        print(f"  Phone (same Wi-Fi): http://{ip}:{PORT}   PIN: {s['access_pin']}")
    print("  Keep this window open while using the platform.\n")
    if CLOUD:
        host = "0.0.0.0"
        print(f"  ACCESS PIN: {s['access_pin']}   (visible only in your Render logs)", flush=True)
    else:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    app.run(host=host, port=PORT, debug=False, threaded=True)
