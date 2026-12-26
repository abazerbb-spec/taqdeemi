"""Drive the DataFlow applicant portal with Playwright, following flow.yaml.

Design rules
- Every portal step lives in flow.yaml, not in code: when DataFlow changes a
  page you edit YAML (or re-record with `python run.py calibrate`).
- Each step can list several selectors; the first that appears wins.
- If a step cannot find its element, the runner does NOT crash: it pauses,
  tells you what to do by hand in the open window, and continues.
- CAPTCHA, OTP, terms acceptance, the authorization-letter signature and
  payment are ALWAYS human steps. The runner refuses to type into any field
  that looks like a card / CVV / password field.
- A persistent browser profile (./browser_profile) keeps the login between runs.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

import yaml
from rich.console import Console
from rich.prompt import Confirm

console = Console()
ELEMENT_ACTIONS = ["click", "fill", "select", "check", "upload"]
ACTIONS = ["human", "stop", "goto", "for_each", "wait"] + ELEMENT_ACTIONS
SENSITIVE = re.compile(r"password|card|cvv|cvc|cc-|cardholder|iban|security.?code|IFRAME", re.I)
FORBIDDEN = re.compile(r"card|cvv|cvc|expiry.?(month|year)|cardholder|iban|password", re.I)


# ---------- value templates ----------
def _get(obj, path: str):
    for part in path.split("."):
        if obj is None:
            return ""
        if isinstance(obj, list):
            obj = obj[int(part)] if part.isdigit() and int(part) < len(obj) else None
        else:
            obj = obj.get(part)
    return "" if obj is None else obj


def build_context(case: dict) -> dict:
    docs = [d for d in case["documents"] if not d.get("merged_into")]
    by_type: dict[str, list] = {}
    for d in docs:
        d = dict(d)
        d["file"] = d.get("prepared", {}).get("file", "")
        d["jpg"] = d.get("prepared_jpg", {}).get("file", "")
        by_type.setdefault(d["doc_type"], []).append(d)
    docs_all = [x for t, v in by_type.items() if t != "passport" for x in v]
    return {"applicant": case.get("applicant", {}), "settings": case.get("settings", {}),
            "doc": {k: v[0] for k, v in by_type.items()}, "docs": by_type, "docs_all": docs_all}


def render(value, ctx: dict) -> str:
    if not isinstance(value, str):
        return value
    return re.sub(r"\{([^{}]+)\}", lambda m: str(_get(ctx, m.group(1).strip())), value)


def _fmt_date(v: str, fmt: str | None) -> str:
    if not fmt or not re.match(r"\d{4}-\d{2}-\d{2}", v or ""):
        return v
    return datetime.strptime(v[:10], "%Y-%m-%d").strftime(fmt)


# ---------- runner ----------
def _ensure_chromium() -> None:
    """First run (also inside the .exe): download Playwright's Chromium if it's missing."""
    import subprocess
    try:
        from playwright._impl._driver import compute_driver_executable, get_driver_env
        exe = compute_driver_executable()
        cmd = list(exe) if isinstance(exe, (list, tuple)) else [str(exe)]
        subprocess.run(cmd + ["install", "chromium"], env=get_driver_env(), check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900)
    except Exception:
        pass


class Runner:
    def __init__(self, case: dict, flow_path: Path, case_dir: Path, headless=False, dry_run=False,
                 slow_mo=150, ui=None, lang="ar"):
        self.ui = ui
        self.lang = lang
        self.case, self.case_dir = case, case_dir
        self.flow = yaml.safe_load(flow_path.read_text(encoding="utf-8"))
        self.ctx = build_context(case)
        self.dry, self.headless, self.slow_mo = dry_run, headless, slow_mo
        self.log_dir = case_dir / "run_logs" / datetime.now().strftime("%Y%m%d-%H%M%S")
        self.log: list[dict] = []
        self.page = None

    # ----- helpers -----
    def _locate(self, sel, timeout_ms):
        sels = sel if isinstance(sel, list) else [sel]
        deadline = time.time() + timeout_ms / 1000
        while time.time() < deadline:
            for s in sels:
                loc = self.page.locator(s).first
                try:
                    if loc.count() and loc.is_visible():
                        return loc, s
                except Exception:
                    pass
            time.sleep(0.3)
        return None, None

    def _print(self, text="", end="\n"):
        console.print(text, end=end)
        if self.ui:
            self.ui.say(re.sub(r"\[/?[a-z ]*\]", "", str(text)), end)

    def _human(self, msg: str, kind: str = "manual"):
        if self.ui:
            if self.page is not None and self.headless:
                self.ui.pump = self._pump
                self._screen(force=True)
            return self.ui.wait(msg, kind)
        icons = {"captcha": "🧩", "otp": "🔐", "signature": "✍️", "payment": "💳", "terms": "📄", "manual": "🖐️"}
        self._print(f"{icons.get(kind,'🖐️')} مطلوب منك")
        self._print(f"[bold yellow]{msg}[/]")
        console.input("[cyan]اضغط Enter بعد ما تخلص في نافذة المتصفح... [/]")

    # ----- remote screen (cloud mode: the browser runs headless on the server) -----
    def _screen(self, force=False):
        if not (self.ui and self.headless and self.page is not None):
            return
        if not force and time.time() - self.ui.screen_at < 0.8:
            return
        try:
            self.ui.screen = self.page.screenshot(type="jpeg", quality=62)
            self.ui.screen_at = time.time()
        except Exception:
            pass

    def _focused_is_sensitive(self) -> bool:
        try:
            info = self.page.evaluate("""() => { const e = document.activeElement; if (!e) return '';
                return [e.tagName === 'IFRAME' ? 'IFRAME' : '', e.type, e.name, e.id, e.autocomplete, e.placeholder, e.getAttribute('aria-label')].join(' '); }""")
        except Exception:
            return False
        return bool(SENSITIVE.search(info or ""))

    def _pump(self):
        """Apply clicks/keys sent from the web UI, then refresh the screenshot."""
        did = False
        while self.ui.cmds:
            c = self.ui.cmds.pop(0)
            did = True
            t = c.get("type")
            if t == "click":
                vp = self.page.viewport_size or {"width": 1366, "height": 860}
                self.page.mouse.click(float(c["x"]) * vp["width"], float(c["y"]) * vp["height"])
            elif t in ("text", "key"):
                if self._focused_is_sensitive():
                    self.ui.say("⛔ " + ("Card/password fields cannot be typed through Taqdeemi. Pay directly on DataFlow."
                                        if self.lang == "en" else
                                        "لا يمكن كتابة بيانات البطاقة أو كلمات السر عبر تقديمي. أكمل الدفع مباشرة في موقع DataFlow."))
                    continue
                if t == "text":
                    self.page.keyboard.type(str(c.get("text", ""))[:200], delay=25)
                else:
                    self.page.keyboard.press(" " if c["key"] == "Space" else c["key"])
            elif t == "scroll":
                self.page.mouse.wheel(0, max(-2000, min(2000, float(c.get("dy") or 0))))
            self.page.wait_for_timeout(250)
        self._screen(force=did)

    def _shot(self, name):
        self._screen()
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=str(self.log_dir / f"{len(self.log):03d}_{name}.png"))
        except Exception:
            pass

    # ----- step execution -----
    def run_step(self, step: dict, item: dict | None = None):
        ctx = dict(self.ctx)
        if item is not None:
            ctx["item"] = item
        kind = next((k for k in step if k in ACTIONS), None)
        if kind is None:
            raise ValueError(f"Step has no action: {step}")
        label = render((step.get("label_en") if self.lang == "en" else None) or step.get("label", kind), ctx)
        timeout = step.get("timeout", 15000)
        sel = step.get("selector") or (step[kind] if kind in ELEMENT_ACTIONS + ["wait"] else None)
        if isinstance(sel, list):
            sel = [render(s, ctx) for s in sel]
        elif sel:
            sel = render(sel, ctx)
        self._print(f"• {label}", end=" ")

        if kind == "human":
            self._print()
            if not self.dry:
                msg = step.get("human_en") if self.lang == "en" and step.get("human_en") else step["human"]
                self._human(render(msg, ctx), step.get("kind", "manual"))
            return self._ok(label, "human")
        if kind == "stop":
            self._print()
            self._print("[bold green]" + ("Safe stop" if self.lang == "en" else "توقف آمن"))
            stop_msg = step.get("stop_en") if self.lang == "en" and step.get("stop_en") else step["stop"]
            self._print(f"[bold]{render(stop_msg, ctx)}[/]")
            raise StopIteration
        if kind == "goto":
            url = render(step["goto"], ctx)
            if not self.dry:
                self.page.goto(url, wait_until="domcontentloaded")
            return self._ok(label, url)
        if kind == "for_each":
            items = _get(ctx, step["for_each"]) or []
            self._print(f"({len(items)})")
            for idx, it in enumerate(items):
                it = dict(it, index=idx, number=idx + 1)
                for sub in step["steps"]:
                    self.run_step(sub, it)
            return
        if kind == "wait":
            if self.dry:
                return self._ok(label, "dry")
            loc, _ = self._locate(sel, timeout)
            return self._ok(label) if loc else self._fail(step, label, "لم يظهر العنصر")

        # element actions
        if sel and FORBIDDEN.search(str(sel)):
            raise RuntimeError(f"Refusing to automate a payment/password field: {sel}")
        value = render(step.get("value", ""), ctx)
        value = _fmt_date(value, step.get("date_format"))
        if kind in ("fill", "select", "upload") and value == "" and step.get("file") is None:
            if step.get("optional", True):
                self._print("[dim](no value — skipped)[/]" if self.lang == "en" else "[dim](لا توجد قيمة — تخطي)[/]")
                return
        if self.dry:
            shown = render(step.get("file", ""), ctx) if kind == "upload" else value
            self._print(f"[dim]→ {shown}[/]", end=" ")
            return self._ok(label, shown)
        loc, used = self._locate(sel, timeout)
        if not loc:
            return self._fail(step, label, f"لم أجد العنصر: {sel}")
        try:
            if kind == "click":
                loc.click()
            elif kind == "fill":
                loc.fill("")
                loc.fill(str(value))
                if step.get("press"):
                    loc.press(step["press"])
            elif kind == "select":
                try:
                    loc.select_option(label=str(value))
                except Exception:
                    loc.click()
                    self.page.get_by_text(str(value), exact=False).first.click()
            elif kind == "check":
                loc.check()
            elif kind == "upload":
                f = render(step["file"], ctx)
                if not f or not Path(f).exists():
                    return self._fail(step, label, f"الملف غير موجود: {f}")
                loc.set_input_files(f)
                self.page.wait_for_timeout(step.get("settle_ms", 2500))
            self._print("[green]✓[/]")
            self._shot(re.sub(r"\W+", "_", label)[:40])
            self.log.append({"step": label, "ok": True, "selector": used})
        except Exception as e:
            return self._fail(step, label, str(e).splitlines()[0])

    def _ok(self, label, detail=""):
        self._print("" if self.dry else "[green]✓[/]")
        self.log.append({"step": label, "ok": True, "detail": detail})

    def _fail(self, step, label, why):
        self._print(f"[red]✗ {why}[/]")
        self._shot("FAIL_" + re.sub(r"\W+", "_", label)[:40])
        self.log.append({"step": label, "ok": False, "why": why})
        if step.get("optional") is True and step.get("skip_if_missing"):
            return
        self._human(f"Could not do «{label}» automatically. Do it manually in the browser, then press Done.\nReason: {why}"
                    if self.lang == "en" else
                    f"تعذّر تنفيذ خطوة «{label}» تلقائياً. نفّذها يدوياً في المتصفح ثم اضغط «تم».\nالسبب: {why}")

    # ----- main -----
    def run(self):
        if not self.case.get("approved") and not self.dry:
            errs = [i for i in self.case.get("issues", []) if i["level"] == "error"]
            if errs:
                self._print(f"[red]يوجد {len(errs)} خطأ في المراجعة. حلها أو شغّل approve بعد التأكد.[/]")
                return
            if not self.ui and not Confirm.ask("لم تتم الموافقة على المراجعة بعد. متابعة؟", default=False):
                return
        steps = self.flow["steps"]
        if self.dry:
            for s in steps:
                try:
                    self.run_step(s)
                except StopIteration:
                    break
            return
        from playwright.sync_api import sync_playwright
        _ensure_chromium()
        with sync_playwright() as p:
            browser = p.chromium.launch_persistent_context(
                str((self.case_dir.parent.parent.parent / self.flow.get("profile_dir", "browser_profile")).resolve()),
                headless=self.headless, slow_mo=self.slow_mo, locale="en-US",
                viewport={"width": 1366, "height": 860})
            self.page = browser.pages[0] if browser.pages else browser.new_page()
            self.page.set_default_timeout(20000)
            try:
                for s in steps:
                    self.run_step(s)
            except StopIteration:
                pass
            finally:
                self.log_dir.mkdir(parents=True, exist_ok=True)
                (self.log_dir / "run_log.json").write_text(
                    json.dumps(self.log, ensure_ascii=False, indent=2), encoding="utf-8")
                self._print(f"[dim]السجل والصور: {self.log_dir}[/]")
                if self.ui and self.headless:
                    self._human("Submission reached the payment step. Do NOT enter card details here: open dataflowgroup.com on your phone, "
                                "sign in with the same email, and pay from 'My cases'. Then press Done."
                                if self.lang == "en" else
                                "وصل الطلب إلى مرحلة الدفع. لا تُدخل بيانات البطاقة هنا: افتح موقع DataFlow من جوالك، "
                                "وسجّل الدخول بنفس الإيميل، وادفع من صفحة طلباتك. ثم اضغط «تم».", "payment")
                elif self.ui:
                    self.ui.wait("Complete the payment in the browser window. Once you have the case number, press Done to close the browser."
                                 if self.lang == "en" else
                                 "أكمل الدفع في نافذة المتصفح. بعد الحصول على رقم المعاملة اضغط «تم» لإغلاق المتصفح.", "payment")
                else:
                    console.input("[cyan]اضغط Enter لإغلاق المتصفح (بعد ما تتأكد من الدفع ورقم المعاملة)...[/]")
                browser.close()
