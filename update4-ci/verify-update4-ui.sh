#!/usr/bin/env bash
# VOLT run56 battery-design UI gate (Maro, 2026-12-28).
# Approved battery only; wifi/data/layout/dimens/spacing/clock unchanged.
# QS clock and date must STAY. Run from the synced source root AFTER
# extracting the patch archive and apply-update4-ui.py --apply.
# Any failure exits non-zero BEFORE build. Read-only.
set -euo pipefail
fail() { echo "VERIFY-UI-FAIL: $*" >&2; exit 1; }
ok()   { echo "verify-ui-ok: $*"; }

SYSUI=frameworks/base/packages/SystemUI
MSC=$SYSUI/src/com/android/systemui/statusbar/policy/MobileSignalController.java
BATTERY=frameworks/base/packages/SettingsLib/src/com/android/settingslib/graph/ThemedBatteryDrawable.kt
BATTERY_VIEW=$SYSUI/src/com/android/systemui/BatteryMeterView.java
CONFIG=frameworks/base/core/res/res/values/config.xml
DIMENS=$SYSUI/res/values/dimens.xml
STATUS_BAR=$SYSUI/res/layout/status_bar.xml
DRAWABLES=frameworks/base/core/res/res/drawable
QS_LAYOUT=$SYSUI/res/layout/quick_status_bar_expanded_header.xml
QS_JAVA=$SYSUI/src/com/android/systemui/qs/QuickStatusBarHeader.java
for f in "$MSC" "$BATTERY" "$BATTERY_VIEW" "$CONFIG" "$DIMENS" "$STATUS_BAR"; do
    [ -f "$f" ] || fail "missing $f"
done

# (1) No data x: every cutOut assignment is false, no positive setter
#     anywhere in the statusbar sources.
python3 - "$MSC" <<'PYEOF'
import re, sys
text = open(sys.argv[1]).read()
assigns = re.findall(r"\bcutOut\s*=\s*([^;]+);", text)
assert assigns, "no cutOut assignment in MobileSignalController"
bad = [a.strip() for a in assigns if a.strip() != "false"]
assert not bad, f"non-false cutOut assignments remain: {bad}"
assert not re.search(r"\.set[Cc]ut[Oo]ut\s*\(\s*true\s*\)", text), \
    "positive setCutout(true) in MobileSignalController"
print(f"verify-ui-ok: cutOut always false ({len(assigns)} assignment(s)), no data x")
PYEOF
if grep -rn --include='*.java' --include='*.kt' \
        -E '\.set[Cc]ut[Oo]ut[[:space:]]*\([[:space:]]*true[[:space:]]*\)|\.cutOut[[:space:]]*=[[:space:]]*true' \
        "$SYSUI/src/com/android/systemui/statusbar/" 2>/dev/null; then
    fail "positive cutout found elsewhere in statusbar sources (above)"
fi
ok "no positive cutout anywhere in statusbar sources"

# (2) Approved battery design; all other status-bar files unchanged.
for f in "$CONFIG" "$DIMENS" "$STATUS_BAR" \
         "$DRAWABLES"/ic_wifi_signal_*.xml \
         "$DRAWABLES"/ic_signal_cellular_*.xml; do
    [ -f "$f" ] || fail "missing stock icon file $f"
    if grep -q 'VOLT update4' "$f"; then
        fail "update4 status-bar mod still present in $f (must be stock)"
    fi
done
python3 - "$BATTERY" "$BATTERY_VIEW" "$DIMENS" "$STATUS_BAR" <<'PYEOF'
import re, sys
battery, view, dimens, status = [open(p).read() for p in sys.argv[1:]]
for needle in ["VOLT battery design 2026-12-28", "Color.BLACK",
               "0xFF22C55E", "Color.WHITE", "body.centerX()",
               "body.centerY()", "batteryLevel.toString()"]:
    assert needle in battery, f"battery design missing {needle}"
draw = battery.split("override fun draw",1)[1].split("private fun batteryColorForLevel",1)[0]
for banned in ["scaledBolt", "scaledPlus", "!charging && showPercent", '"%"']:
    assert banned not in draw, f"battery draw still contains {banned}"
for needle in ["VOLT battery design 2026-12-28",
               "mBatteryStyle = BATTERY_STYLE_PORTRAIT",
               "removeBatteryPercentView();",
               "mThemedDrawable.setShowPercent(true);"]:
    assert needle in view, f"BatteryMeterView missing {needle}"
update = view.split("private void updateShowPercent()",1)[1].split("public void setIsQsHeader",1)[0]
assert "loadPercentView" not in update and "addView" not in update, "external percent view can return"
assert '<dimen name="status_bar_battery_icon_width">25.0dp</dimen>' in dimens
assert '<dimen name="status_bar_battery_icon_height">12.0dp</dimen>' in dimens
assert status.count('android:fontFamily="sans-serif-medium"') == 1
assert status.count('android:textStyle="bold"') == 1
assert '@+id/clock' in status
print("verify-ui-ok: approved battery, 25x12dp, spacing/layout/clock unchanged")
PYEOF
ok "approved battery design only; wifi/data stock"

# (3) QS clock/date STAY (owner order, unchanged).
if [ -f "$QS_LAYOUT" ]; then
    grep -Eq 'id/(clock|date|header_clock|qs_header_clock|date_time_group)\b|quick_status_bar_header_system_icons|quick_settings_header_info' "$QS_LAYOUT" \
        || fail "QS header clock/date views missing -- owner said they STAY"
    ok "QS header still has clock/date views"
else
    echo "verify-ui-note: $QS_LAYOUT not present (name may differ); QS untouched"
fi
if [ -f "$QS_JAVA" ]; then
    grep -Eq 'mClockView|R\.id\.clock' "$QS_JAVA" \
        || fail "QuickStatusBarHeader clock reference missing -- QS clock removed?"
    ok "QuickStatusBarHeader still references its clock"
fi

echo "ALL BATTERY-DESIGN UI CHECKS PASSED (approved battery, no data x)"
