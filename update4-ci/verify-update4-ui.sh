#!/usr/bin/env bash
# VOLT update4 rebuild UI gate -- STOCK status bar (Maro, 2026-12-27).
# Battery / wifi / mobile-data icons must be stock (update3 contents);
# the ONLY status-bar change is no "x" on mobile data (cutOut=false).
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

# (2) Stock battery/wifi/data: none of the update4 capsule/vector mods
#     may be present. Every modded file carried a "VOLT update4" marker
#     (and the capsule its charging green); stock files carry neither.
for f in "$BATTERY" "$CONFIG" "$DIMENS" "$STATUS_BAR" \
         "$DRAWABLES"/ic_wifi_signal_*.xml \
         "$DRAWABLES"/ic_signal_cellular_*.xml; do
    [ -f "$f" ] || fail "missing stock icon file $f"
    if grep -q 'VOLT update4' "$f"; then
        fail "update4 status-bar mod still present in $f (must be stock)"
    fi
done
if grep -q '248A3D' "$BATTERY"; then
    fail "capsule charging green #248A3D still in ThemedBatteryDrawable"
fi
# BatteryMeterView stock form: external percent returns while charging
# (the capsule-only condition must be gone).
if grep -q 'drawPercentOnly && !drawPercentInside' "$BATTERY_VIEW"; then
    fail "capsule percent condition still in BatteryMeterView (must be stock)"
fi
ok "battery/wifi/data icons stock, no capsule/vector mods"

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

echo "ALL UPDATE 4 UI CHECKS PASSED (stock status bar, no data x)"
