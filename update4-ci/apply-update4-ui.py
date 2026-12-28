#!/usr/bin/env python3
"""VOLT run56 battery-design UI edit (Maro, 2026-12-28).

Approved design contract: black battery interior, white frame and white
number exactly centred inside, no percent sign and no charging bolt;
while charging only the frame/nub turn green. Bounds, dimens, layout
spacing and the thick status-bar clock stay exactly as run56.

Strict, idempotent, validate-all-then-write edits:
  1. MobileSignalController: data "x" cutOut stays always false.
  2. BatteryMeterView: portrait battery always, number always inside,
     never an external percent/estimate view.
  3. ThemedBatteryDrawable.draw: approved frame/number only.
  4. QS guard: clock/date stay; this script never edits QS, layout,
     dimens, Wi-Fi/signal icons, fonts or spacing.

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
BATTERY_VIEW = f"{SYSUI}/src/com/android/systemui/BatteryMeterView.java"
BATTERY_DRAWABLE = ("frameworks/base/packages/SettingsLib/src/com/android/"
                    "settingslib/graph/ThemedBatteryDrawable.kt")
BATTERY_MARKER = "VOLT battery design 2026-12-28"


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


def edit_battery_view(text):
    if BATTERY_MARKER in text:
        return text, "BatteryMeterView: approved design already applied"
    style_old = """        mBatteryStyle = Settings.System.getInt(mContext.getContentResolver(),
                Settings.System.STATUS_BAR_BATTERY_STYLE, BATTERY_STYLE_PORTRAIT);"""
    style_new = f"""        // {BATTERY_MARKER}: approved portrait frame always.
        mBatteryStyle = BATTERY_STYLE_PORTRAIT;"""
    if text.count(style_old) != 1:
        raise Fail("BatteryMeterView: battery-style source form differs; "
                   "refusing to guess")
    text = text.replace(style_old, style_new)
    pattern = re.compile(
        r"    private void updateShowPercent\(\) \{.*?\n    \}\n\n"
        r"    public void setIsQsHeader", re.S)
    replacement = f"""    private void updateShowPercent() {{
        // {BATTERY_MARKER}: number always inside, in both charging
        // states; never create an external percent/estimate view, so
        // status-bar size and spacing cannot jump.
        removeBatteryPercentView();
        mThemedDrawable.setShowPercent(true);
        mCircleDrawable.setShowPercent(true);
        mFullCircleDrawable.setShowPercent(true);
    }}

    public void setIsQsHeader"""
    text, count = pattern.subn(replacement, text, count=1)
    if count != 1:
        raise Fail("BatteryMeterView: updateShowPercent form differs; "
                   "refusing to guess")
    return text, "BatteryMeterView: portrait + centred inside number always"


def edit_battery_drawable(text):
    if BATTERY_MARKER in text:
        return text, "ThemedBatteryDrawable: approved design already applied"
    pattern = re.compile(
        r"    override fun draw\(c: Canvas\) \{.*?\n    \}\n\n"
        r"    private fun batteryColorForLevel", re.S)
    replacement = f'''    override fun draw(c: Canvas) {{
        // {BATTERY_MARKER}: exact approved mockup. Same bounds and
        // intrinsic size as run56; only frame colour changes charging.
        if (bounds.width() <= 0 || bounds.height() <= 0) return
        val stroke = maxOf(1f, bounds.height() * 0.09f)
        val nubWidth = maxOf(2f, bounds.width() * 0.055f)
        val nubHeight = bounds.height() * 0.38f
        val body = RectF(
                bounds.left + stroke / 2f,
                bounds.top + stroke / 2f,
                bounds.right - nubWidth - stroke / 2f,
                bounds.bottom - stroke / 2f)
        val radius = bounds.height() * 0.28f
        val frameColor = if (charging) 0xFF22C55E.toInt() else Color.WHITE

        // Black interior exactly as approved.
        fillPaint.color = Color.BLACK
        fillPaint.style = Paint.Style.FILL
        fillPaint.blendMode = BlendMode.SRC
        c.drawRoundRect(body, radius, radius, fillPaint)

        // Small right nub, same colour as the frame in both states.
        val nub = RectF(
                body.right + stroke * 0.25f,
                body.centerY() - nubHeight / 2f,
                bounds.right - stroke / 2f,
                body.centerY() + nubHeight / 2f)
        fillPaint.color = frameColor
        c.drawRoundRect(nub, stroke, stroke, fillPaint)

        // White frame normally; green frame only while charging.
        fillColorStrokePaint.color = frameColor
        fillColorStrokePaint.alpha = 255
        fillColorStrokePaint.strokeWidth = stroke
        fillColorStrokePaint.style = Paint.Style.STROKE
        fillColorStrokePaint.blendMode = BlendMode.SRC
        fillColorStrokePaint.strokeJoin = Paint.Join.ROUND
        c.drawRoundRect(body, radius, radius, fillColorStrokePaint)

        if (showPercent) {{
            val label = batteryLevel.toString()
            textPaint.color = Color.WHITE
            textPaint.textAlign = Paint.Align.CENTER
            textPaint.textSize = bounds.height() * 0.62f
            val maxTextWidth = body.width() * 0.82f
            val measured = textPaint.measureText(label)
            if (measured > maxTextWidth) {{
                textPaint.textSize *= maxTextWidth / measured
            }}
            val metrics = textPaint.fontMetrics
            val baseline = body.centerY() - (metrics.ascent + metrics.descent) / 2f
            c.drawText(label, body.centerX(), baseline, textPaint)
        }}
    }}

    private fun batteryColorForLevel'''
    text, count = pattern.subn(replacement, text, count=1)
    if count != 1:
        raise Fail("ThemedBatteryDrawable: draw() form differs; "
                   "refusing to guess")
    return text, "ThemedBatteryDrawable: black interior, centred white number"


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
    jobs = [(MSC, edit_cutout), (BATTERY_VIEW, edit_battery_view),
            (BATTERY_DRAWABLE, edit_battery_drawable)]
    edits = []
    try:
        for rel, editor in jobs:
            path = root / rel
            if not path.is_file():
                raise Fail(f"missing file: {rel}")
            with path.open(newline="") as fh:
                before = fh.read()
            after, note = editor(before)
            edits.append((path, rel, before, after))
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
        for path, _rel, before, after in edits:
            if before != after:
                with path.open("w", newline="") as fh:
                    fh.write(after)
        print("Approved battery design applied; layout/dimens/clock untouched.")
    else:
        print("Dry-run only; re-run with --apply to write.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
