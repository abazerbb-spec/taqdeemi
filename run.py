#!/usr/bin/env python3
"""DataFlow auto-applicant — one applicant at a time.

  python run.py intake  <folder>      sort + read + prepare files, write case.json + review.html
  python run.py check   <folder>      re-run checks after you edit case.json
  python run.py approve <folder>      mark the review as approved
  python run.py submit  <folder>      open the portal and fill/upload everything (stops before payment)
  python run.py submit  <folder> --dry-run   show every value that would be typed, no browser
  python run.py calibrate             record real selectors from the portal (Playwright codegen)
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import webbrowser
from pathlib import Path

import yaml
from rich.console import Console
from rich.markup import escape

from dfbot import intake, portal, review, validate

console = Console()
ROOT = Path(__file__).resolve().parent


def load_settings(folder: Path) -> dict:
    """applicant.yaml inside the applicant folder overrides config.yaml defaults."""
    s = {}
    for p in (ROOT / "config.yaml", folder / "applicant.yaml.txt", folder / "applicant.yaml",
              folder / "applicant.txt"):
        if p.exists():
            s.update(yaml.safe_load(p.read_text(encoding="utf-8")) or {})
    return s


def ready_dir(folder: Path) -> Path:
    return folder / "_dataflow_ready"


def summarize(case: dict, folder: Path):
    issues = case["issues"]
    errs = [i for i in issues if i["level"] == "error"]
    warns = [i for i in issues if i["level"] == "warning"]
    for i in issues:
        color = {"error": "red", "warning": "yellow", "info": "blue"}[i["level"]]
        doc = f" ({i['document']})" if i.get("document") else ""
        console.print(f"  [{color}]{i['level'].upper()}[/] {escape(i['message'] + doc)}")
    out = review.render(case, ready_dir(folder) / "review.html")
    console.print(f"\n[bold]{len(errs)} خطأ، {len(warns)} تحذير[/] — تقرير المراجعة: {out}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["intake", "check", "approve", "submit", "calibrate"])
    ap.add_argument("folder", nargs="?")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-open", action="store_true", help="don't open review.html")
    a = ap.parse_args()

    if a.command == "calibrate":
        flow = yaml.safe_load((ROOT / "flow.yaml").read_text(encoding="utf-8"))
        console.print("سجّل الدخول ثم امشِ في خطوات الطلب؛ نافذة Inspector ستعرض الـ selectors الحقيقية لكل خانة.")
        subprocess.run([sys.executable, "-m", "playwright", "codegen", "--target", "python",
                        "--user-data-dir", str(ROOT / flow.get("profile_dir", "browser_profile")),
                        flow["portal_url"]])
        return

    if not a.folder:
        ap.error("folder is required")
    folder = Path(a.folder.strip().strip('"')).expanduser().resolve()
    if not folder.is_dir():
        sys.exit(f"[X] الفولدر غير موجود: {folder}")

    if a.command == "intake":
        case = intake.run(folder, load_settings(folder))
        out = summarize(case, folder)
        if not a.no_open:
            webbrowser.open(out.as_uri())
        return

    case_path = ready_dir(folder) / "case.json"
    if not case_path.exists():
        sys.exit("شغّل intake الأول.")
    case = json.loads(case_path.read_text(encoding="utf-8"))

    if a.command == "check":
        case["settings"] = {**case.get("settings", {}), **load_settings(folder)}
        case["issues"] = validate.run(case)
        case["approved"] = False
        case_path.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
        summarize(case, folder)
    elif a.command == "approve":
        errs = [i for i in case.get("issues", []) if i["level"] == "error"]
        if errs:
            sys.exit(f"لا يمكن الموافقة: {len(errs)} خطأ. حلها ثم شغّل check.")
        case["approved"] = True
        case_path.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
        console.print("[green]✓ تمت الموافقة. شغّل submit.[/]")
    elif a.command == "submit":
        portal.Runner(case, ROOT / "flow.yaml", ready_dir(folder), dry_run=a.dry_run).run()


if __name__ == "__main__":
    main()
