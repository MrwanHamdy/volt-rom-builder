#!/usr/bin/env python3
"""VOLT update4 rebuild UI edit -- STOCK status bar (Maro, 2026-12-27).

Owner order: rebuild update4 with the same settings, but remove the
battery / wifi / mobile-data status-bar mods and leave them stock;
the ONLY status-bar change kept is removing the "x" on mobile data.

The capsule battery, wifi/signal vectors, battery paths/dimens and
status_bar layout mods were removed at the origin: the patch archive
now carries the update3 (pre-mod) contents of those 21 files, and
this script no longer reorders system_icons.xml or checks the
config_statusBarIcons slot order (stock order stands).

Remaining edits (strict, idempotent, validate-all-then-write):
  1. MobileSignalController: every `*.cutOut = <expr>;` becomes
     `*.cutOut = false;` so the data "x" is never drawn. Any other
     positive cutout call (setCutOut(true)/setCutout(true)) fails.
  2. QS guard: quick_status_bar_expanded_header.xml (if present) must
     still contain its clock/date views and QuickStatusBarHeader.java
     must still reference them. This script never edits QS.

  python3 apply-update4-ui.py --root "$PWD"           # dry-run
  python3 apply-update4-ui.py --root "$PWD" --apply   # write
"""
import argparse
import difflib
import pathlib
import re
import sys

SYSUI = "frameworks/base/packages/SystemUI"
MSC = f"{SYSUI}/src/com/android/systemui/statusbar/policy/MobileSignalController.java"
QS_HEADER_LAYOUT = f"{SYSUI}/res/layout/quick_status_bar_expanded_header.xml"
QS_HEADER_JAVA = f"{SYSUI}/src/com/android/systemui/qs/QuickStatusBarHeader.java"


class Fail(Exception):
    pass


def edit_cutout(text):
    bad = re.findall(r"\.set[Cc]ut[Oo]ut\s*\(\s*true\s*\)", text)
    if bad:
        raise Fail(f"MobileSignalController: positive setCutout(true) "
                   f"call(s) present {bad}; inspect manually")
    assigns = list(re.finditer(r"(\b(?:boolean\s+|\w+(?:\.\w+)*\.)cutOut\s*=\s*)([^;]+);", text))
    if not assigns:
        raise Fail("MobileSignalController: no `*.cutOut = ...;` assignment "
                   "found; upstream form differs, inspect manually "
                   "(refusing to guess where the x is drawn)")
    changed = 0
    out, last = [], 0
    for m in assigns:
        expr = m.group(2).strip()
        out.append(text[last:m.start()])
        if expr == "false":
            out.append(m.group(0))
        else:
            out.append(m.group(1) + "false; // VOLT: never draw "
                       "the data x cut-out (was: " + expr + ")")
            changed += 1
        last = m.end()
    out.append(text[last:])
    new = "".join(out)
    if re.search(r"\bcutOut\s*=(?!\s*false\s*;)[^;]+;", new):
        raise Fail("MobileSignalController: a non-false cutOut assignment "
                   "survived the edit; inspect manually")
    if changed == 0:
        return text, "cutOut: already always false, OK"
    return new, f"cutOut: {changed} assignment(s) forced to false (no data x)"


def check_qs_kept(root):
    """QS clock/date must remain. Never edits; fails if already gone."""
    layout = root / QS_HEADER_LAYOUT
    java = root / QS_HEADER_JAVA
    notes = []
    if layout.is_file():
        text = layout.read_text()
        if not re.search(r'id/(clock|date|header_clock|qs_header_clock|date_time_group)\b|quick_status_bar_header_system_icons|quick_settings_header_info',
                         text):
            raise Fail(f"{QS_HEADER_LAYOUT}: no clock/date view found. "
                       "Owner said QS clock/date STAY; refusing to build "
                       "with them removed. Restore upstream QS header.")
        if re.search(r'id/(clock|date)"[^>]*android:visibility="gone"',
                     text, re.S):
            raise Fail(f"{QS_HEADER_LAYOUT}: QS clock/date hidden with "
                       "visibility=gone; owner said they stay visible.")
        notes.append("QS header layout still has clock/date views")
    else:
        notes.append(f"{QS_HEADER_LAYOUT} not present (name may differ); "
                     "QS untouched by this script")
    if java.is_file():
        text = java.read_text()
        if "mClockView" not in text and "R.id.clock" not in text:
            raise Fail(f"{QS_HEADER_JAVA}: no clock reference found; QS "
                       "clock may have been removed against owner order.")
        notes.append("QuickStatusBarHeader still references its clock")
    return "; ".join(notes)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, help="synced source root")
    ap.add_argument("--apply", action="store_true",
                    help="write edits (default: dry-run, print diffs only)")
    args = ap.parse_args()
    root = pathlib.Path(args.root)
    path = root / MSC
    try:
        if not path.is_file():
            found = [str(p.relative_to(root)) for p in
                     root.rglob(path.name)][:5] if root.is_dir() else []
            raise Fail(f"missing file: {MSC}. Same-name files found: "
                       f"{found or 'none'}")
        with path.open(newline="") as fh:
            before = fh.read()
        after, note = edit_cutout(before)
        print(f"[{'APPLY' if args.apply else 'DRY-RUN'}] {note}  ({MSC})")
        if before != after:
            sys.stdout.writelines(difflib.unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile="a/" + MSC, tofile="b/" + MSC))
        print(f"[{'APPLY' if args.apply else 'DRY-RUN'}] QS guard: "
              + check_qs_kept(root))
    except Fail as e:
        print(f"ERROR: {e}", file=sys.stderr)
        print("Nothing was written.", file=sys.stderr)
        return 1
    if args.apply:
        if before != after:
            with path.open("w", newline="") as fh:
                fh.write(after)
        print("Stock status bar: only the data x removal applied (QS kept).")
    else:
        print("Dry-run only; re-run with --apply to write.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
