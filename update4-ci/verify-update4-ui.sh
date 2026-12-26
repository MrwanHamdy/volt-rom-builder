#!/usr/bin/env bash
# VOLT update 4 UI gate. Run from the synced source root AFTER:
#   1. extracting the VOLT patch archive (capsule battery, signal/wifi
#      vectors, status_bar.xml), and
#   2. python3 apply-update4-ui.py --root "$PWD" --apply
# Owner clarification 2026-12-26: STATUS BAR only (battery/wifi/signal).
# QS clock and date must STAY. Any failure exits non-zero BEFORE build.
# Read-only.
set -euo pipefail
fail() { echo "VERIFY-UI-FAIL: $*" >&2; exit 1; }
ok()   { echo "verify-ui-ok: $*"; }

SYSUI=frameworks/base/packages/SystemUI
MSC=$SYSUI/src/com/android/systemui/statusbar/policy/MobileSignalController.java
SYSTEM_ICONS=$SYSUI/res/layout/system_icons.xml
CONFIG=frameworks/base/core/res/res/values/config.xml
STATUS_BAR=$SYSUI/res/layout/status_bar.xml
BATTERY=frameworks/base/packages/SettingsLib/src/com/android/settingslib/graph/ThemedBatteryDrawable.kt
QS_LAYOUT=$SYSUI/res/layout/quick_status_bar_expanded_header.xml
QS_JAVA=$SYSUI/src/com/android/systemui/qs/QuickStatusBarHeader.java
for f in "$MSC" "$SYSTEM_ICONS" "$CONFIG" "$STATUS_BAR" "$BATTERY"; do
    [ -f "$f" ] || fail "missing $f"
done

# (1) No data x: every cutOut assignment is false, no positive setter in
#     the connectivity package or SignalDrawable users in SystemUI src.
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

# (2) Right-side order: signal cluster -> battery (last) in
#     system_icons.xml; mobile group -> wifi group in
#     signal_cluster_view.xml. Final: signal -> wifi -> battery capsule.
python3 - "$SYSTEM_ICONS" "$CONFIG" <<'PYEOF'
import re, sys
import xml.etree.ElementTree as ET

def children(path):
    root = ET.parse(path).getroot()
    out = []
    for el in root:
        blob = ET.tostring(el, encoding="unicode")
        out.append((el.tag, blob))
    return out

icons = children(sys.argv[1])
def find(kids, *needles):
    hits = [i for i, (_t, b) in enumerate(kids)
            if any(n in b for n in needles)]
    return hits
cluster = find(icons, "SignalClusterView", "signal_cluster", "StatusIconContainer", "id/statusIcons")
battery = find(icons, "BatteryMeterView", "id/battery")
assert len(cluster) == 1 and len(battery) == 1, \
    f"system_icons cluster={cluster} battery={battery}"
assert cluster[0] < battery[0], "battery before signal cluster"
assert battery[0] == len(icons) - 1, "battery is not last/rightmost"
print("verify-ui-ok: system_icons order signal-cluster -> battery (last)")

# ArrowOS 11: no signal_cluster_view.xml; order = config_statusBarIcons slots
import re as _re
_cfg = open(sys.argv[2]).read()
_m = _re.search(r'name="config_statusBarIcons">(.*?)</string-array>', _cfg, _re.S)
assert _m, "config_statusBarIcons array not found"
_slots = _re.findall(r'status_bar_(\w+)', _m.group(1))
assert _slots.count("mobile") == 1 and _slots.count("wifi") == 1, _slots
assert _slots.index("mobile") < _slots.index("wifi"), "wifi slot before mobile slot"
print("verify-ui-ok: slot order mobile -> wifi (ArrowOS 11 config)")
print("verify-ui-ok: final status-bar order signal -> wifi -> battery capsule")
PYEOF

# (3) Capsule battery: green #248A3D while charging, percentage number
#     drawn in the middle (drawText of the level), no bolt-only state.
grep -q '248A3D' "$BATTERY" || fail "charging green #248A3D missing in ThemedBatteryDrawable"
grep -Eq 'charging[[:space:]]*->[[:space:]]*CHARGING_GREEN' "$BATTERY" \
    || fail "charging does not select CHARGING_GREEN first"
grep -Eq 'drawText\(batteryLevel\.toString\(\)' "$BATTERY" \
    || fail "battery percentage number drawText missing (number must show, incl. charging)"
if grep -Eq 'if[[:space:]]*\([[:space:]]*!charging[[:space:]]*\)[^{]*\{[^}]*drawText' "$BATTERY"; then
    fail "percentage still drawn only when not charging"
fi
ok "battery capsule green #248A3D on charger, percentage in the middle"

# (4) Status bar clock stays left; QS clock/date STAY (owner order).
grep -q 'status_bar_left_side' "$STATUS_BAR" \
    || fail "status_bar_left_side missing in status_bar.xml"
grep -q '@+id/clock' "$STATUS_BAR" \
    || fail "status bar clock missing in status_bar.xml"
if grep -qi 'QS must not show time' "$STATUS_BAR"; then
    fail "stale wrong comment in status_bar.xml (QS clock/date must stay)"
fi
ok "status bar clock present on the left side"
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

echo "ALL UPDATE 4 UI CHECKS PASSED"
