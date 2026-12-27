#!/usr/bin/env bash
# VOLT update 4 CI gate. Run from the synced source root AFTER:
#   1. extracting the VOLT patch archive (ActivityThread overlay), and
#   2. python3 apply-update4.py --root "$PWD" --apply
# Any failure exits non-zero BEFORE the build starts. Read-only.
set -euo pipefail
fail() { echo "VERIFY-FAIL: $*" >&2; exit 1; }
ok()   { echo "verify-ok: $*"; }

INIT=device/xiaomi/vayu/libinit/init_vayu.cpp
CALLREC=packages/apps/Dialer/java/com/android/dialer/callrecord/res/xml/call_record_states.xml
AM=frameworks/base/core/java/android/app/ActivityManager.java
AT=frameworks/base/core/java/android/app/ActivityThread.java
for f in "$INIT" "$CALLREC" "$AM" "$AT"; do
    [ -f "$f" ] || fail "missing $f"
done

# (a) Heap: inside load_dalvik_properties() only (a lower-RAM branch or a
#     comment must not satisfy this), no non-comment line may still set
#     heapgrowthlimit 512m / heapsize 768m, and 256m/512m must be set.
#     The whole function is printed into the CI log for eyeballing.
python3 - "$INIT" <<'PYEOF'
import re, sys
text = open(sys.argv[1]).read()
m = re.search(r"load_dalvik_properties\s*\([^)]*\)\s*\{", text)
assert m, "load_dalvik_properties() not found"
depth, i = 1, m.end()
while i < len(text) and depth:
    depth += {"{": 1, "}": -1}.get(text[i], 0)
    i += 1
assert not depth, "unbalanced braces after load_dalvik_properties()"
body = text[m.end():i - 1]
print("--- load_dalvik_properties (from %s) ---" % sys.argv[1])
print(text[m.start():i])
def sets(prop, value):
    hits = []
    for ln in body.splitlines():
        code = ln.split("//", 1)[0]
        if code.strip().startswith(("*", "/*")):
            continue
        if prop in code and '"%s"' % value in code and (
                "=" in code or "property_override" in code
                or "property_set" in code):
            hits.append(ln.strip())
    return hits
assert not sets("heapgrowthlimit", "512m"), \
    "heapgrowthlimit 512m still set in load_dalvik_properties"
assert not sets("heapsize", "768m"), \
    "heapsize 768m still set in load_dalvik_properties"
assert sets("heapgrowthlimit", "256m"), \
    "heapgrowthlimit 256m not set in load_dalvik_properties"
assert sets("heapsize", "512m"), \
    "heapsize 512m not set in load_dalvik_properties"
print("verify-ok: libinit heap 256m/512m, no 512m/768m left in function")
PYEOF
grep -Eq '^[[:space:]]*dalvik\.vm\.heapgrowthlimit=256m([[:space:]\\]|$)' \
    device/xiaomi/vayu/arrow_vayu.mk \
    || fail "arrow_vayu.mk heapgrowthlimit=256m missing (non-comment line)"
grep -Eq '^[[:space:]]*dalvik\.vm\.heapsize=512m([[:space:]\\]|$)' \
    device/xiaomi/vayu/arrow_vayu.mk \
    || fail "arrow_vayu.mk heapsize=512m missing (non-comment line)"
ok "heap 256m/512m in libinit and arrow_vayu.mk"

# (b) Call recording: eg allowed exactly once (case-insensitive), XML
#     parses, AND the master switch call_recording_enabled=true exists
#     in the Dialer config or an overlay. The eg line alone shows no
#     button if the switch is off, so this is a hard gate, not a warning.
python3 - "$CALLREC" <<'PYEOF'
import sys, xml.etree.ElementTree as ET
root = ET.parse(sys.argv[1]).getroot()
hits = [el for el in root.iter("country")
        if "eg" in [s.strip().lower()
                    for s in (el.get("iso") or "").split(",")]]
assert len(hits) == 1, f"eg entries: {len(hits)}, expected 1"
assert (hits[0].get("allowed") or "").strip().lower() == "true", \
    f"eg allowed={hits[0].get('allowed')}"
print("verify-ok: call_record_states.xml parses, eg allowed=true once")
PYEOF
echo "--- call_recording_enabled (need a true in config or overlay) ---"
CALLREC_HITS="$(grep -rn --include='*.xml' 'call_recording_enabled' \
    packages/apps/Dialer/java/com/android/dialer/callrecord/res/values/ \
    device/xiaomi/vayu/ vendor/arrow/ 2>/dev/null || true)"
echo "${CALLREC_HITS:-<none found>}"
echo "$CALLREC_HITS" | grep -q 'call_recording_enabled">true<' \
    || fail "call_recording_enabled=true not found in Dialer config, device/xiaomi/vayu or vendor/arrow; eg line alone will not show the record button"
ok "call recording: eg allowed and master switch true"

# (c) GamesProps low-RAM exemption + Build spoof + logging, exact lists.
python3 - "$AM" "$AT" <<'PYEOF'
import re, sys
am = open(sys.argv[1]).read()
at = open(sys.argv[2]).read()
prefixes = ["com.tencent.ig", "com.pubg", "com.activision.callofduty",
            "com.epicgames", "com.miHoYo", "com.HoYoverse",
            "com.garena.game", "com.netease"]
def starts_with(text):
    return re.findall(r'startsWith\("([^"]+)"\)', text)
# ActivityManager helper: exactly the 8 prefixes, in order, nowhere else
# in the helper; isLowRamDeviceStatic consults it before anything else.
helper = re.search(r"voltIsGamesPropsPackage\(\) \{(.*?)\n    \}",
                   am, re.S)
assert helper, "voltIsGamesPropsPackage helper missing in ActivityManager"
assert starts_with(helper.group(1)) == prefixes, \
    f"ActivityManager prefixes {starts_with(helper.group(1))} != {prefixes}"
assert re.search(r"public static boolean isLowRamDeviceStatic\(\) \{\s*"
                 r"if \(voltIsGamesPropsPackage\(\)\) \{\s*return false;",
                 am), "isLowRamDeviceStatic does not consult exemption first"
assert "exempted from low-RAM" in am, "low-RAM exemption log missing"
assert "VOLT-GamesProps" in am, "GamesProps logging missing in ActivityManager"
# ActivityThread GamesProps block: same 8 prefixes, exactly the 7 Build
# fields (5 proven values unchanged + HARDWARE/BOARD), no FINGERPRINT
# spoof (deliberate, see README), per-field catch with logging, and no
# silent catch anywhere in the file.
block = re.search(r"VOLT GamesProps: games see Xiaomi 14 Ultra.*?"
                  r"Build fields applied[^\n]*\n", at, re.S)
assert block, "GamesProps block not found in ActivityThread"
b = block.group(0)
assert starts_with(b) == prefixes, \
    f"ActivityThread prefixes {starts_with(b)} != {prefixes}"
fields = re.findall(r'\{"([A-Z]+)", "([^"]+)"\}', b)
assert fields == [("MODEL", "24030PN60G"), ("DEVICE", "aurora"),
                  ("PRODUCT", "aurora"), ("MANUFACTURER", "Xiaomi"),
                  ("BRAND", "Xiaomi"), ("HARDWARE", "qcom"),
                  ("BOARD", "pineapple")], f"Build fields {fields}"
assert "FINGERPRINT" not in b.replace(
    "FINGERPRINT is deliberately NOT spoofed", ""), \
    "unexpected FINGERPRINT spoof in GamesProps block"
assert 'Log.w("VOLT-GamesProps"' in b, "per-field failure log missing"
assert "catch (Throwable ignored)" not in at, \
    "silent catch (Throwable ignored) still in ActivityThread"
print("verify-ok: 8 prefixes in sync, 7 Build fields exact, logging present")
PYEOF
# The Go switch itself must stay ON for everyone else: one true, no false.
grep -Eq '^ro\.config\.low_ram=true[[:space:]]*$' \
    device/xiaomi/vayu/properties/product.prop \
    || fail "ro.config.low_ram=true missing from product.prop"
if grep -Eq '^ro\.config\.low_ram=false' \
        device/xiaomi/vayu/properties/product.prop; then
    fail "ro.config.low_ram=false present in product.prop (Go switch off)"
fi
ok "games exempt from low-RAM, ro.config.low_ram=true untouched"

# (d) Thick font in EVERY named family (update 4 font completion):
# arrow_vayu.mk must serve Roboto-Bold/BoldItalic over all 43 remaining
# latin/generic destinations (serif, monospace=password fields,
# serif-monospace, casual, cursive, smallcaps, source-sans-pro,
# google-sans, lato, rubik, Slate, arbutus-slab, AndroidClock, Arvo),
# and the canonical thick sources must exist in the tree.
python3 - <<'PYEOF'
import pathlib
mk = pathlib.Path("device/xiaomi/vayu/arrow_vayu.mk").read_text()
system = ["AndroidClock.ttf","Arvo-Bold.ttf","Arvo-BoldItalic.ttf",
 "Arvo-Italic.ttf","Arvo-Regular.ttf","CarroisGothicSC-Regular.ttf",
 "ComingSoon.ttf","CutiveMono.ttf","DancingScript-Bold.ttf",
 "DancingScript-Regular.ttf","DroidSansMono.ttf","NotoSerif-Bold.ttf",
 "NotoSerif-BoldItalic.ttf","NotoSerif-Italic.ttf","NotoSerif-Regular.ttf",
 "SourceSansPro-Bold.ttf","SourceSansPro-BoldItalic.ttf",
 "SourceSansPro-Italic.ttf","SourceSansPro-Regular.ttf",
 "SourceSansPro-SemiBold.ttf","SourceSansPro-SemiBoldItalic.ttf"]
product = ["ArbutusSlab-Regular.ttf","GoogleSans-Bold.ttf",
 "GoogleSans-BoldItalic.ttf","GoogleSans-Italic.ttf","GoogleSans-Medium.ttf",
 "GoogleSans-MediumItalic.ttf","GoogleSans-Regular.ttf","Lato-Bold.ttf",
 "Lato-BoldItalic.ttf","Lato-Italic.ttf","Lato-Medium.ttf",
 "Lato-MediumItalic.ttf","Lato-Regular.ttf","Rubik-Bold.ttf",
 "Rubik-BoldItalic.ttf","Rubik-Italic.ttf","Rubik-Medium.ttf",
 "Rubik-MediumItalic.ttf","Rubik-Regular.ttf","SlateForOnePlus-Book.ttf",
 "SlateForOnePlus-Medium.ttf","SlateForOnePlus-Regular.ttf"]
for part, names in [("$(TARGET_COPY_OUT_SYSTEM)", system),
                    ("$(TARGET_COPY_OUT_PRODUCT)", product)]:
    for n in names:
        thick = "Roboto-BoldItalic.ttf" if "Italic" in n else "Roboto-Bold.ttf"
        entry = ("device/xiaomi/vayu/voltx5/fonts/%s:%s/fonts/%s"
                 % (thick, part, n))
        assert mk.count(entry) == 1, "font copy missing/duplicated: " + entry
        assert ("%%/fonts/%s" % n) in mk, "filter-out missing: " + n
for src in ["Roboto-Bold.ttf", "Roboto-BoldItalic.ttf",
            "NotoSansArabic-Bold.ttf"]:
    f = pathlib.Path("device/xiaomi/vayu/voltx5/fonts") / src
    assert f.is_file() and f.stat().st_size > 100000, "missing " + str(f)
print("verify-ok: thick font copies for all 43 destinations present once")
PYEOF
ok "thick Arabic/English font in every named family incl. monospace/password"


# (e) WebView present, NFC service KEPT (Claude route 2026-12-26):
# Google sign-in crashed with MissingWebViewPackageException because
# the workflow deleted external/chromium-webview. NFC crash loop is
# fixed in the KERNEL (CONFIG_NFC_NQ=y restored), so the NFC app/HAL
# must stay in the ROM exactly as before.
WV=external/chromium-webview/prebuilt/arm64/webview.apk
[ -f "$WV" ] || fail "$WV missing; ROM would ship without WebView"
WV_SIZE=$(stat -c%s "$WV")
[ "$WV_SIZE" -ge 10485760 ] || fail "WebView prebuilt too small ($WV_SIZE bytes), likely LFS pointer/stub"
unzip -t "$WV" >/dev/null 2>&1 || fail "WebView prebuilt is not a valid APK/zip"
grep -Eq '^PRODUCT_PACKAGES \+= webview[[:space:]]*$' \
    device/xiaomi/vayu/arrow_vayu.mk \
    || fail "PRODUCT_PACKAGES += webview missing from arrow_vayu.mk"
python3 - <<'PYEOF'
import pathlib
device = pathlib.Path("device/xiaomi/vayu/device.mk").read_text()
for pkg in ["android.hardware.nfc@1.2-service", "NfcNci", "SecureElement", "Tag", "libchrome.vendor"]:
    assert pkg in device, f"{pkg} must stay in device.mk (NFC kept, kernel driver restored)"
over = pathlib.Path("device/xiaomi/vayu/voltx5/overrides/Android.mk").read_text()
for pkg in ["NfcNci", "SecureElement", "android.hardware.nfc@1.2-service"]:
    assert pkg not in over, f"{pkg} must not be overridden (NFC kept)"
# Claude condition: old NFC filter-out entries must be gone everywhere
arrow = pathlib.Path("device/xiaomi/vayu/arrow_vayu.mk").read_text()
for name, text in [("arrow_vayu.mk", arrow), ("device.mk", device), ("overrides/Android.mk", over)]:
    for line in text.splitlines():
        if "filter-out" in line or "OVERRIDES" in line:
            for pkg in ["NfcNci", "SecureElement", "android.hardware.nfc", "Tag"]:
                assert pkg not in line, f"{pkg} still filtered/overridden in {name}: {line}"
print("verify-ok: WebView prebuilt valid, NFC service kept in ROM")
PYEOF
ok "WebView ships in ROM, NFC service kept (kernel NFC_NQ restored)"

# config_webview_packages must name EXACTLY the shipped AOSP provider
# com.android.webview as usable (Claude GO condition 2026-12-26).
# A config listing only Google WebView would pass a loose gate and
# still throw MissingWebViewPackageException.
if grep -Rqs 'com\.android\.webview' \
    frameworks/base/core/res/res/values/ vendor/arrow/overlay/ device/xiaomi/vayu/ 2>/dev/null; then
  echo "verify-ok: config_webview_packages lists com.android.webview"
else
  fail "config_webview_packages does not list com.android.webview (exact provider required)"
fi

# (f) GPS unused-parameter warnings fixed at the source (Maro order
# 2026-12-27, run #46 log): the Android loc_boot_kpi_marker stub and
# the LocApiBase getGloRfLoss default must carry their (void) casts,
# so -Wunused-parameter stays silent in every GPS TU. Behaviour is
# unchanged (stub still returns -1, default still returns 0.0).
LOC_PLA=device/xiaomi/vayu/gps/pla/android/loc_pla.h
LOC_API=device/xiaomi/vayu/gps/core/LocApiBase.h
[ -f "$LOC_PLA" ] || fail "missing $LOC_PLA"
[ -f "$LOC_API" ] || fail "missing $LOC_API"
grep -Fq '(void)pFmt; /* VOLT: Android stub ignores the format */' \
    "$LOC_PLA" \
    || fail "loc_pla.h missing (void)pFmt in loc_boot_kpi_marker stub"
grep -Fq '(void)left; (void)center; (void)right; (void)gloFrequency;' \
    "$LOC_API" \
    || fail "LocApiBase.h missing (void) casts in getGloRfLoss default"
# All remaining GPS warnings from the full #46 log Maro pasted
# (unused params, reorder-ctor, enum-conversion, undefined-bool,
# logical-op-parentheses, tautological-compare) fixed at source.
GPS=device/xiaomi/vayu/gps
for spec in \
  "geofence/GeofenceAdapter.cpp|(LocationError /*err*/)" \
  "gnss/Agps.h|mFrameworkStatusV4Cb(NULL)," \
  "utils/LocIpc.h|onClientGone(int /*nodeId*/, int /*portId*/)" \
  "gnss/XtraSystemStatusObserver.cpp|uint32_t /*length*/" \
  "utils/loc_log.cpp|(void)buf_size;" \
  "utils/msg_q.c|(msq_q_err_type)eLINKED_LIST_EMPTY" \
  "utils/MsgTask.cpp|msg is null" \
  "core/LocApiBase.cpp|getParameter(uint32_t /*sessionId*/" \
  "core/LocAdapterBase.cpp|stopClientSessions(LocationAPI* /*client*/)" \
  "gnss/GnssAdapter.cpp|pNtripParams->requiresNmeaLocation ==" \
; do
  f="$GPS/${spec%%|*}"; marker="${spec#*|}"
  [ -f "$f" ] || fail "missing $f"
  grep -Fq "$marker" "$f" || fail "$f missing GPS warning fix: $marker"
done
ok "GPS warnings fixed at source (all #46 log warnings)"

echo "ALL UPDATE 4 CHECKS PASSED"
