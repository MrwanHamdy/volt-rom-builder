#!/usr/bin/env python3
"""VOLT update 4: literal edits for files NOT in the local patch tree.

Run from a synced ArrowOS 11 source root, AFTER extracting the VOLT
patch archive (which carries the modified ActivityThread.java overlay).

  python3 apply-update4.py --root "$PWD"           # dry-run, prints diffs
  python3 apply-update4.py --root "$PWD" --apply   # write the edits

Strict by design: every edit must match exactly once in the expected
form, otherwise the script exits non-zero and prints what it found.
Idempotent: an already-applied edit is reported OK and left alone.
Nothing is written unless ALL edits validate (validate-all-then-write).
"""
import argparse
import difflib
import pathlib
import re
import sys
import xml.etree.ElementTree as ET

GAME_PREFIXES = [
    "com.tencent.ig", "com.pubg", "com.activision.callofduty",
    "com.epicgames", "com.miHoYo", "com.HoYoverse",
    "com.garena.game", "com.netease",
]

HELPER = """    // VOLT GamesProps (update 4): listed games must not see this Go ROM as
    // a low-RAM device, otherwise they cap graphics/memory features.
    // Every other process (system_server, system apps, normal apps) keeps
    // the real ro.config.low_ram=true answer. Prefixes must stay in sync
    // with the GamesProps list in ActivityThread.handleBindApplication.
    private static boolean sVoltLowRamExemptionLogged;

    private static boolean voltIsGamesPropsPackage() {
        String pkg = ActivityThread.currentPackageName();
        if (pkg == null) {
            return false;
        }
        boolean game = pkg.startsWith("com.tencent.ig")
                || pkg.startsWith("com.pubg")
                || pkg.startsWith("com.activision.callofduty")
                || pkg.startsWith("com.epicgames")
                || pkg.startsWith("com.miHoYo")
                || pkg.startsWith("com.HoYoverse")
                || pkg.startsWith("com.garena.game")
                || pkg.startsWith("com.netease");
        if (game && !sVoltLowRamExemptionLogged) {
            sVoltLowRamExemptionLogged = true;
            Log.i("VOLT-GamesProps", pkg
                    + " exempted from low-RAM: isLowRamDevice=false");
        }
        return game;
    }

"""


class Fail(Exception):
    pass


def edit_heap(text):
    """init_vayu.cpp: 512m/768m -> 256m/512m inside load_dalvik_properties."""
    m = re.search(r"load_dalvik_properties\s*\([^)]*\)\s*\{", text)
    if not m:
        raise Fail("load_dalvik_properties() not found in init_vayu.cpp")
    # Function body = up to the matching closing brace.
    depth, i = 1, m.end()
    while i < len(text) and depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    if depth:
        raise Fail("unbalanced braces after load_dalvik_properties()")
    body, rest = text[m.end():i - 1], text[i - 1:]
    lines = body.splitlines(keepends=True)

    def find(prop, value):
        # Only real assignment / property-call lines count. A comment that
        # merely mentions heapgrowthlimit "512m" must never be "edited"
        # while the real line keeps a different value (silent no-op).
        hits = []
        for n, ln in enumerate(lines):
            code = ln.split("//", 1)[0]
            stripped = code.strip()
            if not stripped or stripped.startswith(("*", "/*")):
                continue
            if prop in code and f'"{value}"' in code and (
                    "=" in code or "property_override" in code
                    or "property_set" in code):
                hits.append(n)
        return hits

    growth_old, size_old = find("heapgrowthlimit", "512m"), find("heapsize", "768m")
    growth_new, size_new = find("heapgrowthlimit", "256m"), find("heapsize", "512m")
    if not growth_old and not size_old and growth_new and size_new:
        return text, "heap: already 256m/512m, OK"
    if len(growth_old) != 1 or len(size_old) != 1:
        raise Fail(
            "heap: expected exactly one heapgrowthlimit 512m line and one "
            f"heapsize 768m line inside load_dalvik_properties, found "
            f"{len(growth_old)} and {len(size_old)}. Function body:\n" + body)
    lines[growth_old[0]] = lines[growth_old[0]].replace('"512m"', '"256m"', 1)
    lines[size_old[0]] = lines[size_old[0]].replace('"768m"', '"512m"', 1)
    return text[:m.end()] + "".join(lines) + rest, "heap: 512m/768m -> 256m/512m"


def edit_call_record(text):
    """call_record_states.xml: add <country iso="eg" allowed="true" />."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise Fail(f"call_record_states.xml does not parse before edit: {e}")
    for el in root.iter("country"):
        # Case-insensitive: an existing iso="EG" is still Egypt; adding a
        # second eg entry would make the winner parser-order dependent.
        isos = [s.strip().lower() for s in (el.get("iso") or "").split(",")]
        if "eg" in isos:
            if (el.get("allowed") or "").strip().lower() == "true":
                return text, "call_record: eg already allowed=true, OK"
            raise Fail('call_record: eg already present with allowed != "true" '
                       f'(iso="{el.get("iso")}" allowed="{el.get("allowed")}"); '
                       "flip that entry by hand, do not add a duplicate")
    close = text.rfind("</")
    if close < 0:
        raise Fail("call_record: no closing root tag found")
    insert = ('    <!-- Enable recording for Egypt: VOLT update 4, '
              'requested by owner. -->\n'
              '    <country iso="eg" allowed="true" />\n')
    new = text[:close] + insert + text[close:]
    try:
        ET.fromstring(new)
    except ET.ParseError as e:
        raise Fail(f"call_record_states.xml does not parse after edit: {e}")
    return new, "call_record: added eg allowed=true"


def edit_activity_manager(text):
    """ActivityManager.java: games exempt from isLowRamDeviceStatic()."""
    if "voltIsGamesPropsPackage" in text:
        missing = [p for p in GAME_PREFIXES if p not in text]
        if missing:
            raise Fail(f"ActivityManager: helper present but prefixes missing: {missing}")
        # Helper alone is not the edit: isLowRamDeviceStatic() must consult
        # it first, and the one-time log must be there. A partial apply
        # must fail here, not report OK.
        body = re.search(
            r"public static boolean isLowRamDeviceStatic\(\) \{\s*"
            r"if \(voltIsGamesPropsPackage\(\)\) \{\s*return false;\s*\}",
            text)
        if not body:
            raise Fail("ActivityManager: helper present but "
                       "isLowRamDeviceStatic() does not consult it first; "
                       "partial apply, inspect manually")
        if "exempted from low-RAM" not in text:
            raise Fail("ActivityManager: helper present but exemption log "
                       "missing; partial apply, inspect manually")
        return text, "ActivityManager: exemption already present, OK"
    anchor = "    public boolean isLowRamDevice() {"
    if text.count(anchor) != 1:
        raise Fail(f"ActivityManager: anchor {anchor!r} found "
                   f"{text.count(anchor)} times, expected 1")
    at = text.index(anchor)
    javadoc = text.rfind("    /**", 0, at)
    insert_at = javadoc if 0 <= at - javadoc < 1200 else at
    if insert_at == at:
        # No nearby javadoc: never split an annotation from its method
        # (the helper would inherit it). Walk up over annotation lines.
        while True:
            line_start = text.rfind("\n", 0, insert_at - 1) + 1
            prev_start = text.rfind("\n", 0, line_start - 1) + 1
            if text[prev_start:line_start].strip().startswith("@"):
                insert_at = prev_start
            else:
                break
    text = text[:insert_at] + HELPER + text[insert_at:]
    old_body = re.compile(
        r"(public static boolean isLowRamDeviceStatic\(\) \{\n)"
        r"(\s+return [^;]+;\n)(\s+\})")
    m = old_body.search(text)
    if not m:
        raise Fail("ActivityManager: isLowRamDeviceStatic() body not in the "
                   "expected single-return form; inspect manually")
    new_body = (m.group(1)
                + "        if (voltIsGamesPropsPackage()) {\n"
                + "            return false;\n"
                + "        }\n"
                + m.group(2) + m.group(3))
    text = text[:m.start()] + new_body + text[m.end():]
    if "import android.util.Log;" not in text:
        pkg = "package android.app;\n"
        if text.count(pkg) != 1:
            raise Fail("ActivityManager: Log import missing and package line "
                       "not found exactly once")
        text = text.replace(pkg, pkg + "\nimport android.util.Log;\n", 1)
    return text, "ActivityManager: games exempted in isLowRamDeviceStatic()"


EDITS = [
    ("device/xiaomi/vayu/libinit/init_vayu.cpp", edit_heap),
    ("packages/apps/Dialer/java/com/android/dialer/callrecord/res/xml/"
     "call_record_states.xml", edit_call_record),
    ("frameworks/base/core/java/android/app/ActivityManager.java",
     edit_activity_manager),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, help="synced source root")
    ap.add_argument("--apply", action="store_true",
                    help="write edits (default: dry-run, print diffs only)")
    args = ap.parse_args()
    root = pathlib.Path(args.root)
    planned = []
    try:
        for rel, fn in EDITS:
            path = root / rel
            if not path.is_file():
                hint = ""
                if rel.endswith("init_vayu.cpp"):
                    found = [str(p.relative_to(root)) for p in
                             (root / "device/xiaomi/vayu").rglob("init_vayu.cpp")] \
                        if (root / "device/xiaomi/vayu").is_dir() else []
                    hint = f" init_vayu.cpp found at: {found or 'nowhere under device/xiaomi/vayu'}"
                raise Fail(f"missing file: {rel}.{hint}")
            # newline="" keeps the file's own line endings byte-identical
            # outside the edited lines.
            with path.open(newline="") as fh:
                before = fh.read()
            after, note = fn(before)
            planned.append((path, rel, before, after))
            print(f"[{'APPLY' if args.apply else 'DRY-RUN'}] {note}  ({rel})")
            if before != after:
                sys.stdout.writelines(difflib.unified_diff(
                    before.splitlines(keepends=True),
                    after.splitlines(keepends=True),
                    fromfile="a/" + rel, tofile="b/" + rel))
    except Fail as e:
        print(f"ERROR: {e}", file=sys.stderr)
        print("Nothing was written.", file=sys.stderr)
        return 1
    if args.apply:
        for path, _rel, before, after in planned:
            if before != after:
                with path.open("w", newline="") as fh:
                    fh.write(after)
        print("All update 4 edits applied.")
    else:
        print("Dry-run only; re-run with --apply to write.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
