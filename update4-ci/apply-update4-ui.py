#!/usr/bin/env python3
"""VOLT update 4 UI edits for files NOT in the local patch tree.

Owner clarification (2026-12-26, verbatim intent): the change is the
STATUS BAR only -- battery / wifi / mobile signal. The QS header clock
and date must STAY exactly as they are; do NOT remove/hide them.

Run from a synced ArrowOS 11 source root, AFTER extracting the VOLT
patch archive (which carries the capsule battery, signal/wifi vectors
and status_bar.xml).

  python3 apply-update4-ui.py --root "$PWD"           # dry-run
  python3 apply-update4-ui.py --root "$PWD" --apply   # write

Edits (strict, idempotent, validate-all-then-write):
  1. MobileSignalController: every `*.cutOut = <expr>;` becomes
     `*.cutOut = false;` so the data "x" is never drawn. Any other
     positive cutout call (setCutOut(true)/setCutout(true)) fails.
  2. system_icons.xml: SignalClusterView before BatteryMeterView,
     battery last (rightmost). Only element order changes; ids and
     attributes are preserved byte-for-byte inside each block.
  3. signal_cluster_view.xml: mobile group before wifi group, so the
     final right-side order is signal -> wifi -> battery capsule.
  4. QS guard: quick_status_bar_expanded_header.xml (if present) must
     still contain its clock/date views and QuickStatusBarHeader.java
     must still reference them. This script never edits QS; if the QS
     clock/date are missing it FAILS instead of building a ROM that
     removed them against the owner's instruction.
"""
import argparse
import difflib
import pathlib
import re
import sys
import xml.etree.ElementTree as ET

SYSUI = "frameworks/base/packages/SystemUI"
MSC = f"{SYSUI}/src/com/android/systemui/statusbar/policy/MobileSignalController.java"
SYSTEM_ICONS = f"{SYSUI}/res/layout/system_icons.xml"
CONFIG = "frameworks/base/core/res/res/values/config.xml"  # ArrowOS 11: no signal_cluster_view.xml; signal/wifi order = config_statusBarIcons slots (patch already mobile before wifi)
QS_HEADER_LAYOUT = f"{SYSUI}/res/layout/quick_status_bar_expanded_header.xml"
QS_HEADER_JAVA = f"{SYSUI}/src/com/android/systemui/qs/QuickStatusBarHeader.java"


class Fail(Exception):
    pass


# ---------------------------------------------------------------- cutOut
def edit_cutout(text):
    # Positive setter calls anywhere in this file would redraw the x.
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
            out.append(m.group(1) + "false; // VOLT update4: never draw "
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


# ------------------------------------------------------- XML block reorder
_TAG_RE = re.compile(
    r"<!--.*?-->|<\?.*?\?>|<!\[CDATA\[.*?\]\]>|</[^>]+>|<[^>]+?/?>",
    re.S)


def split_root_children(text, rel):
    """Return (head, [child blocks], tail) splitting only depth-1 children
    of the root element. Blocks keep their exact original bytes."""
    try:
        ET.fromstring(text)
    except ET.ParseError as e:
        raise Fail(f"{rel} does not parse before edit: {e}")
    tokens = [(m.start(), m.end(), m.group(0)) for m in _TAG_RE.finditer(text)]
    # Find root opening tag (first non-declaration/comment tag).
    root_i = None
    for i, (_s, _e, tok) in enumerate(tokens):
        if tok.startswith(("<!--", "<?")):
            continue
        if tok.startswith("</") or tok.endswith("/>"):
            raise Fail(f"{rel}: unexpected root form {tok[:60]!r}")
        root_i = i
        break
    if root_i is None:
        raise Fail(f"{rel}: no root element found")
    head_end = tokens[root_i][1]
    depth, children, child_start = 1, [], None
    tail_start = None
    for s, e, tok in tokens[root_i + 1:]:
        if tok.startswith(("<!--", "<?", "<![CDATA[")):
            continue
        if tok.startswith("</"):
            depth -= 1
            if depth == 1 and child_start is not None:
                children.append(text[child_start:e])
                child_start = None
            elif depth == 0:
                tail_start = s
                break
        elif tok.endswith("/>"):
            if depth == 1:
                children.append(text[s:e])
        else:
            if depth == 1:
                child_start = s
            depth += 1
    if tail_start is None or depth != 0:
        raise Fail(f"{rel}: unbalanced XML while splitting children")
    if not children:
        raise Fail(f"{rel}: root has no element children")
    return text[:head_end], children, text[tail_start:]


def join_children(head, children, tail, original):
    # Preserve the original inter-child whitespace style: reuse the exact
    # separator that appeared between the first two original children,
    # and the exact lead-in before the first / lead-out after the last.
    m = re.search(re.escape(children[0][:40]), original)
    lead = "\n    "
    sep = "\n    "
    # lead = whitespace between root open tag end and first child start.
    root_end = original.index(">", original.index("<", original.find("?>") if "?>" in original else 0)) + 1
    first_at = original.find(children[0])
    if first_at > root_end and original[root_end:first_at].strip() == "":
        lead = original[root_end:first_at]
    if len(children) > 1:
        a = original.find(children[0]) + len(children[0])
        b = original.find(children[1], a)
        if b > a and original[a:b].strip() == "":
            sep = original[a:b]
    last = children[-1]
    last_end = original.rfind(last) + len(last)
    tail_at = original.rfind(tail.strip().split()[0]) if tail.strip() else len(original)
    lead_out = "\n"
    if tail_at > last_end and original[last_end:tail_at].strip() == "":
        lead_out = original[last_end:tail_at]
    return head + lead + sep.join(children) + lead_out + tail


def describe(block):
    tag = re.match(r"<([\w.]+)", block)
    idm = re.search(r'android:id="@\+?id/([\w]+)"', block)
    inc = re.search(r'layout="@layout/([\w]+)"', block)
    return (f"{tag.group(1) if tag else '?'}"
            f"#{idm.group(1) if idm else '-'}"
            f"{' layout=' + inc.group(1) if inc else ''}")


def reorder(text, rel, first_pred, second_pred, first_name, second_name,
            second_must_be_last=False):
    head, children, tail = split_root_children(text, rel)
    first = [i for i, c in enumerate(children) if first_pred(c)]
    second = [i for i, c in enumerate(children) if second_pred(c)]
    if len(first) != 1 or len(second) != 1:
        raise Fail(
            f"{rel}: expected exactly one {first_name} and one "
            f"{second_name} child, found {len(first)} and {len(second)}. "
            f"Children: {[describe(c) for c in children]}")
    fi, si = first[0], second[0]
    if fi < si and (not second_must_be_last or si == len(children) - 1):
        return text, f"{rel}: {first_name} before {second_name} already, OK"
    rest = [c for i, c in enumerate(children) if i not in (fi, si)]
    if second_must_be_last:
        new_children = rest + [children[fi], children[si]]
    else:
        # Keep the pair at the earlier of the two original positions.
        at = min(fi, si)
        before = [c for i, c in enumerate(children)
                  if i not in (fi, si) and i < at]
        after = [c for i, c in enumerate(children)
                 if i not in (fi, si) and i > at]
        new_children = before + [children[fi], children[si]] + after
    new = join_children(head, new_children, tail, text)
    try:
        ET.fromstring(new)
    except ET.ParseError as e:
        raise Fail(f"{rel} does not parse after reorder: {e}")
    # Ids/attributes preserved: same multiset of blocks, only order moved.
    assert sorted(new_children) == sorted(children)
    return new, (f"{rel}: reordered to {first_name} -> {second_name}"
                 + (" (battery last/rightmost)" if second_must_be_last else ""))


def is_battery(block):
    return "BatteryMeterView" in block or 'id/battery' in block


def is_cluster(block):
    return ("SignalClusterView" in block or "signal_cluster" in block
            or 'id/signal_cluster' in block
            or "StatusIconContainer" in block or 'id/statusIcons' in block)


def is_mobile(block):
    return "mobile_signal_group" in block or "mobile_group" in block


def is_wifi(block):
    return "wifi_signal_group" in block or "wifi_group" in block


def edit_system_icons(text):
    return reorder(text, SYSTEM_ICONS, is_cluster, is_battery,
                   "signal cluster", "battery capsule",
                   second_must_be_last=True)


def edit_signal_cluster(text):
    # ArrowOS 11 has no signal_cluster_view.xml. Right-side order is the
    # config_statusBarIcons slot order; the VOLT patch config already puts
    # status_bar_mobile before status_bar_wifi. Verify, never reorder here:
    # if the patch order is lost, fail instead of building wrong order.
    m = re.search(r'name="config_statusBarIcons">(.*?)</string-array>',
                  text, re.S)
    if not m:
        raise Fail(f"{CONFIG}: config_statusBarIcons array not found")
    slots = re.findall(r'status_bar_(\w+)', m.group(1))
    for need in ("mobile", "wifi"):
        if slots.count(need) != 1:
            raise Fail(f"{CONFIG}: slot status_bar_{need} count "
                       f"{slots.count(need)}, expected 1")
    if slots.index("mobile") > slots.index("wifi"):
        raise Fail(f"{CONFIG}: wifi slot before mobile slot; owner order "
                   "is signal -> wifi -> battery. Fix the patch config.")
    return text, f"{CONFIG}: slot order mobile -> wifi already, OK"


# ---------------------------------------------------------------- QS guard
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


EDITS = [
    (MSC, edit_cutout),
    (SYSTEM_ICONS, edit_system_icons),
    (CONFIG, edit_signal_cluster),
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
                found = [str(p.relative_to(root)) for p in
                         root.rglob(path.name)][:5] if root.is_dir() else []
                raise Fail(f"missing file: {rel}. Same-name files found: "
                           f"{found or 'none'}")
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
        print(f"[{'APPLY' if args.apply else 'DRY-RUN'}] QS guard: "
              + check_qs_kept(root))
    except Fail as e:
        print(f"ERROR: {e}", file=sys.stderr)
        print("Nothing was written.", file=sys.stderr)
        return 1
    if args.apply:
        for path, _rel, before, after in planned:
            if before != after:
                with path.open("w", newline="") as fh:
                    fh.write(after)
        print("All update 4 UI edits applied (status bar only; QS kept).")
    else:
        print("Dry-run only; re-run with --apply to write.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
