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


def edit_gps_loc_pla(text):
    """loc_pla.h (Android): silence -Wunused-parameter for pFmt.

    The Android loc_boot_kpi_marker() is a stub that always returns -1
    and ignores its format string (the OE variant really prints it).
    Every TU including this header therefore warned about pFmt.
    (void)pFmt is the fix, NOT an unnamed parameter: this header is
    also included from C files (gps/utils/msg_q.c, linked_list.c),
    where an unnamed parameter in a definition is not valid C.
    Behaviour is unchanged: still returns -1, GPS untouched.
    """
    old = ("inline int loc_boot_kpi_marker(const char * pFmt, ...)\n"
           "{\n"
           "    return -1;\n"
           "}")
    new = ("inline int loc_boot_kpi_marker(const char * pFmt, ...)\n"
           "{\n"
           "    (void)pFmt; /* VOLT: Android stub ignores the format */\n"
           "    return -1;\n"
           "}")
    if text.count(new) == 1 and old not in text:
        return text, "gps loc_pla: (void)pFmt already present, OK"
    if text.count(old) != 1:
        raise Fail("gps loc_pla: expected exactly one Android "
                   "loc_boot_kpi_marker stub returning -1, found "
                   f"{text.count(old)}; inspect manually")
    return text.replace(old, new, 1), \
        "gps loc_pla: added (void)pFmt to loc_boot_kpi_marker stub"


def edit_gps_loc_api_base(text):
    """LocApiBase.h: silence -Wunused-parameter in getGloRfLoss().

    The base-class default ignores all four inputs and returns 0.0;
    subclasses that compute a real GLONASS RF loss override it.
    (void) casts keep the parameter names (API documentation) and
    change no behaviour.
    """
    old = ("    inline virtual double getGloRfLoss(uint32_t left,\n"
           "            uint32_t center, uint32_t right, "
           "uint8_t gloFrequency) { return 0.0; }")
    new = ("    inline virtual double getGloRfLoss(uint32_t left,\n"
           "            uint32_t center, uint32_t right, "
           "uint8_t gloFrequency) {\n"
           "        (void)left; (void)center; (void)right; "
           "(void)gloFrequency; /* VOLT: base default */\n"
           "        return 0.0;\n"
           "    }")
    if text.count(new) == 1 and old not in text:
        return text, "gps LocApiBase: (void) casts already present, OK"
    if text.count(old) != 1:
        raise Fail("gps LocApiBase: expected exactly one getGloRfLoss "
                   f"default returning 0.0, found {text.count(old)}; "
                   "inspect manually")
    return text.replace(old, new, 1), \
        "gps LocApiBase: added (void) casts to getGloRfLoss default"


def _gps_edit(name, pairs):
    """Strict literal replacements for GPS warning fixes (run #46 log).

    pairs = [(old, new, expected_count)]. Each old must occur exactly
    expected_count times, or new must already be present that many
    times (idempotent re-run). Anything else fails before the build.
    All fixes are behaviour-preserving except the one flagged in
    edit_gps_gnss_adapter (tautological comparison).
    """
    def fn(text):
        changed = 0
        for old, new, count in pairs:
            if text.count(new) == count:
                continue
            if text.count(old) != count:
                raise Fail(f"gps {name}: expected {count}x {old!r}, "
                           f"found {text.count(old)}; inspect manually")
            text = text.replace(old, new)
            changed += count
        if changed:
            return text, f"gps {name}: {changed} warning fix(es) applied"
        return text, f"gps {name}: already fixed, OK"
    return fn


# GeofenceAdapter.cpp: 6 lambdas ignore their LocationError err
# (inner lambdas that DO use err keep the name).
edit_gps_geofence = _gps_edit("GeofenceAdapter", [
    ("new LocApiResponse(*getContext(), [] (LocationError err ) {}));",
     "new LocApiResponse(*getContext(), [] (LocationError /*err*/) {}));", 1),
    ("mOptions = mOptions, mInfos = mInfos, mIds = mIds, &mApi = mApi,\n"
     "                            errs, i] (LocationError err ) {",
     "mOptions = mOptions, mInfos = mInfos, mIds = mIds, &mApi = mApi,\n"
     "                            errs, i] (LocationError /*err*/) {", 1),
    ("[&mAdapter = mAdapter, mCount = mCount, mClient = mClient, mIds = mIds,\n"
     "                        &mApi = mApi, errs, i] (LocationError err ) {",
     "[&mAdapter = mAdapter, mCount = mCount, mClient = mClient, mIds = mIds,\n"
     "                        &mApi = mApi, errs, i] (LocationError /*err*/) {", 3),
    ("&mApi = mApi, mOptions = mOptions, errs, i] (LocationError err ) {",
     "&mApi = mApi, mOptions = mOptions, errs, i] (LocationError /*err*/) {", 1),
])

# Agps.h: -Wreorder-ctor. Members initialise in declaration order
# regardless of list order, so sorting the list changes nothing.
edit_gps_agps = _gps_edit("Agps", [
    ("    AgpsStateMachine(AgpsManager* agpsManager, AGpsExtType agpsType):\n"
     "        mFrameworkStatusV4Cb(NULL),\n"
     "        mAgpsManager(agpsManager), mSubscriberList(),\n"
     "        mCurrentSubscriber(NULL), mState(AGPS_STATE_RELEASED),\n"
     "        mAgpsType(agpsType), mAPN(NULL), mAPNLen(0),\n"
     "        mBearer(AGPS_APN_BEARER_INVALID) {};",
     "    AgpsStateMachine(AgpsManager* agpsManager, AGpsExtType agpsType):\n"
     "        mAgpsManager(agpsManager), mSubscriberList(),\n"
     "        mCurrentSubscriber(NULL), mState(AGPS_STATE_RELEASED),\n"
     "        mFrameworkStatusV4Cb(NULL),\n"
     "        mAgpsType(agpsType), mAPN(NULL), mAPNLen(0),\n"
     "        mBearer(AGPS_APN_BEARER_INVALID) {};", 1),
])

# LocIpc.h: 4 unused parameters in default/virtual stubs.
edit_gps_loc_ipc = _gps_edit("LocIpc", [
    ("inline virtual void onClientGone(int nodeId, int portId) {}",
     "inline virtual void onClientGone(int /*nodeId*/, int /*portId*/) {}", 1),
    ("virtual unique_ptr<LocIpcRecver> getRecver("
     "const shared_ptr<ILocIpcListener>& listener) {",
     "virtual unique_ptr<LocIpcRecver> getRecver("
     "const shared_ptr<ILocIpcListener>& /*listener*/) {", 1),
    ("inline virtual void copyDestAddrFrom(const LocIpcSender& otherSender) {}",
     "inline virtual void copyDestAddrFrom("
     "const LocIpcSender& /*otherSender*/) {}", 1),
])

# XtraSystemStatusObserver.cpp: onReceive ignores length/recver.
edit_gps_xtra = _gps_edit("XtraSystemStatusObserver", [
    ("    virtual void onReceive(const char* data, uint32_t length,\n"
     "                           const LocIpcRecver* recver) override {",
     "    virtual void onReceive(const char* data, uint32_t /*length*/,\n"
     "                           const LocIpcRecver* /*recver*/) override {", 1),
])

# loc_log.cpp: log_buffer_insert ignores buf_size.
edit_gps_loc_log = _gps_edit("loc_log", [
    ("void log_buffer_insert(char *str, unsigned long buf_size, int level)\n"
     "{\n"
     "    timespec tv;",
     "void log_buffer_insert(char *str, unsigned long buf_size, int level)\n"
     "{\n"
     "    (void)buf_size; /* VOLT: unused */\n"
     "    timespec tv;", 1),
])

# msg_q.c: -Wenum-conversion. Cast keeps the exact value -6 that
# callers already receive; mapping to another code would change it.
edit_gps_msg_q = _gps_edit("msg_q", [
    ("      return eLINKED_LIST_EMPTY;",
     "      return (msq_q_err_type)eLINKED_LIST_EMPTY; "
     "/* VOLT: keep -6 */", 1),
])

# MsgTask.cpp: -Wundefined-bool-conversion ('this' cannot be null).
edit_gps_msg_task = _gps_edit("MsgTask", [
    ("    if (msg && this) {\n"
     "        msg_q_snd((void*)mQ, (void*)msg, LocMsgDestroy);\n"
     "    } else {\n"
     "        LOC_LOGE(\"%s: msg is %p and this is %p\",\n"
     "                 __func__, msg, this);\n"
     "    }",
     "    if (msg) {\n"
     "        msg_q_snd((void*)mQ, (void*)msg, LocMsgDestroy);\n"
     "    } else {\n"
     "        LOC_LOGE(\"%s: msg is null\", __func__);\n"
     "    }", 1),
])

# LocApiBase.cpp: 8 unused parameters in DEFAULT_IMPL stubs.
edit_gps_loc_api_base_cpp = _gps_edit("LocApiBase.cpp", [
    ("    getRobustLocationConfig(uint32_t sessionId, "
     "LocApiResponse* /*adapterResponse*/)",
     "    getRobustLocationConfig(uint32_t /*sessionId*/, "
     "LocApiResponse* /*adapterResponse*/)", 1),
    ("    configMinGpsWeek(uint16_t minGpsWeek,",
     "    configMinGpsWeek(uint16_t /*minGpsWeek*/,", 1),
    ("    getMinGpsWeek(uint32_t sessionId, "
     "LocApiResponse* /*adapterResponse*/)",
     "    getMinGpsWeek(uint32_t /*sessionId*/, "
     "LocApiResponse* /*adapterResponse*/)", 1),
    ("    setParameterSync(const GnssConfig& gnssConfig)",
     "    setParameterSync(const GnssConfig& /*gnssConfig*/)", 1),
    ("    getParameter(uint32_t sessionId, GnssConfigFlagsMask flags, "
     "LocApiResponse* /*adapterResponse*/)",
     "    getParameter(uint32_t /*sessionId*/, "
     "GnssConfigFlagsMask /*flags*/, "
     "LocApiResponse* /*adapterResponse*/)", 1),
    ("    configConstellationMultiBand("
     "const GnssSvTypeConfig& secondaryBandConfig,",
     "    configConstellationMultiBand("
     "const GnssSvTypeConfig& /*secondaryBandConfig*/,", 1),
    ("    getConstellationMultiBandConfig(uint32_t sessionId, "
     "LocApiResponse* /*adapterResponse*/)",
     "    getConstellationMultiBandConfig(uint32_t /*sessionId*/, "
     "LocApiResponse* /*adapterResponse*/)", 1),
])

# LocAdapterBase.cpp: -Wreorder-ctor (list sorted to declaration
# order, no behaviour change) + 4 unused parameters.
edit_gps_loc_adapter_base = _gps_edit("LocAdapterBase", [
    ("    mIsMaster(isMaster), mEvtMask(mask), mContext(context),\n"
     "    mLocApi(context->getLocApi()), "
     "mLocAdapterProxyBase(adapterProxyBase),\n"
     "    mMsgTask(context->getMsgTask()),\n"
     "    mIsEngineCapabilitiesKnown("
     "ContextBase::sIsEngineCapabilitiesKnown)",
     "    mIsMaster(isMaster),\n"
     "    mIsEngineCapabilitiesKnown("
     "ContextBase::sIsEngineCapabilitiesKnown),\n"
     "    mEvtMask(mask), mContext(context),\n"
     "    mLocApi(context->getLocApi()), "
     "mLocAdapterProxyBase(adapterProxyBase),\n"
     "    mMsgTask(context->getMsgTask())", 1),
    ("                        GnssDataNotification* pDataNotify,\n"
     "                        int msInWeek)",
     "                        GnssDataNotification* /*pDataNotify*/,\n"
     "                        int /*msInWeek*/)", 1),
    ("                         const LocInEmergency emergencyState)",
     "                         const LocInEmergency /*emergencyState*/)", 1),
    ("LocAdapterBase::stopClientSessions(LocationAPI* client)",
     "LocAdapterBase::stopClientSessions(LocationAPI* /*client*/)", 1),
])

# GnssAdapter.cpp: -Wreorder-ctor x8 (initializer list sorted to
# declaration order; actual init order was already declaration
# order, and mXtraObserver still follows mSystemStatus),
# -Wlogical-op-parentheses (parentheses only), and
# -Wtautological-compare: params.requiresNmeaLocation compared to
# itself. Every other field compares stored pNtripParams vs new
# params, so the intended fix is pNtripParams->requiresNmeaLocation.
# BEHAVIOUR NOTE: if ONLY requiresNmeaLocation changed, the old code
# wrongly treated params as identical and returned early; the fix
# proceeds. Flagged for Claude/Maro review.
edit_gps_gnss_adapter = _gps_edit("GnssAdapter", [
    ("""    mEngHubProxy(new EngineHubProxyBase()),
    mQDgnssListenerHDL(nullptr),
    mCdfwInterface(nullptr),
    mDGnssNeedReport(false),
    mDGnssDataUsage(false),
    mLocPositionMode(),
    mNHzNeeded(false),
    mSPEAlreadyRunningAtHighestInterval(false),
    mGnssSvIdUsedInPosition(),
    mGnssSvIdUsedInPosAvail(false),
    mControlCallbacks(),
    mAfwControlId(0),
    mNmeaMask(0),
    mGnssSvIdConfig(),
    mGnssSeconaryBandConfig(),
    mGnssSvTypeConfig(),
    mGnssSvTypeConfigCb(nullptr),
    mLocConfigInfo{},
    mNiData(),
    mAgpsManager(),
    mOdcpiRequestCb(nullptr),
    mOdcpiRequestActive(false),
    mOdcpiTimer(this),
    mOdcpiRequest(),
    mCallbackPriority(OdcpiPrioritytype::ODCPI_HANDLER_PRIORITY_LOW),
    mSystemStatus(SystemStatus::getInstance(mMsgTask)),
    mServerUrl(":"),
    mXtraObserver(mSystemStatus->getOsObserver(), mMsgTask),
    mLocSystemInfo{},
    mBlockCPIInfo{},
    mNfwCb(NULL),
    mPowerOn(false),
    mAllowFlpNetworkFixes(0),
    mGnssEnergyConsumedCb(nullptr),
    mPowerStateCb(nullptr),
    mIsE911Session(NULL),
    mGnssMbSvIdUsedInPosition{},
    mGnssMbSvIdUsedInPosAvail(false),
    mSupportNfwControl(true),
    mSystemPowerState(POWER_STATE_UNKNOWN),
    mIsMeasCorrInterfaceOpen(false),
    mIsAntennaInfoInterfaceOpened(false),
    mLastDeleteAidingDataTime(0),
    mDgnssState(0),
    mSendNmeaConsent(false),
    mDgnssLastNmeaBootTimeMilli(0)""",
     """    mEngHubProxy(new EngineHubProxyBase()),
    mNHzNeeded(false),
    mSPEAlreadyRunningAtHighestInterval(false),
    mLocPositionMode(),
    mGnssSvIdUsedInPosition(),
    mGnssSvIdUsedInPosAvail(false),
    mGnssMbSvIdUsedInPosition{},
    mGnssMbSvIdUsedInPosAvail(false),
    mControlCallbacks(),
    mAfwControlId(0),
    mNmeaMask(0),
    mGnssSvIdConfig(),
    mGnssSeconaryBandConfig(),
    mGnssSvTypeConfig(),
    mGnssSvTypeConfigCb(nullptr),
    mSupportNfwControl(true),
    mLocConfigInfo{},
    mNiData(),
    mAgpsManager(),
    mNfwCb(NULL),
    mIsE911Session(NULL),
    mIsMeasCorrInterfaceOpen(false),
    mIsAntennaInfoInterfaceOpened(false),
    mQDgnssListenerHDL(nullptr),
    mCdfwInterface(nullptr),
    mDGnssNeedReport(false),
    mDGnssDataUsage(false),
    mOdcpiRequestCb(nullptr),
    mOdcpiRequestActive(false),
    mCallbackPriority(OdcpiPrioritytype::ODCPI_HANDLER_PRIORITY_LOW),
    mOdcpiTimer(this),
    mOdcpiRequest(),
    mLastDeleteAidingDataTime(0),
    mSystemStatus(SystemStatus::getInstance(mMsgTask)),
    mServerUrl(":"),
    mXtraObserver(mSystemStatus->getOsObserver(), mMsgTask),
    mLocSystemInfo{},
    mSystemPowerState(POWER_STATE_UNKNOWN),
    mBlockCPIInfo{},
    mPowerOn(false),
    mAllowFlpNetworkFixes(0),
    mGnssEnergyConsumedCb(nullptr),
    mPowerStateCb(nullptr),
    mSendNmeaConsent(false),
    mDgnssState(0),
    mDgnssLastNmeaBootTimeMilli(0)""", 1),
    ("                (0 != gpsTimeOfWeekMs) && "
     "(NMEA_MIN_THRESHOLD_MSEC >= (gpsTimeOfWeekMs % 1000))) {",
     "                ((0 != gpsTimeOfWeekMs) && "
     "(NMEA_MIN_THRESHOLD_MSEC >= (gpsTimeOfWeekMs % 1000)))) {", 1),
    ("            params.requiresNmeaLocation == "
     "params.requiresNmeaLocation) {",
     "            pNtripParams->requiresNmeaLocation == "
     "params.requiresNmeaLocation) {", 1),
])


EDITS = [
    ("device/xiaomi/vayu/libinit/init_vayu.cpp", edit_heap),
    ("device/xiaomi/vayu/gps/pla/android/loc_pla.h", edit_gps_loc_pla),
    ("device/xiaomi/vayu/gps/core/LocApiBase.h", edit_gps_loc_api_base),
    ("device/xiaomi/vayu/gps/geofence/GeofenceAdapter.cpp", edit_gps_geofence),
    ("device/xiaomi/vayu/gps/gnss/Agps.h", edit_gps_agps),
    ("device/xiaomi/vayu/gps/utils/LocIpc.h", edit_gps_loc_ipc),
    ("device/xiaomi/vayu/gps/gnss/XtraSystemStatusObserver.cpp", edit_gps_xtra),
    ("device/xiaomi/vayu/gps/utils/loc_log.cpp", edit_gps_loc_log),
    ("device/xiaomi/vayu/gps/utils/msg_q.c", edit_gps_msg_q),
    ("device/xiaomi/vayu/gps/utils/MsgTask.cpp", edit_gps_msg_task),
    ("device/xiaomi/vayu/gps/core/LocApiBase.cpp", edit_gps_loc_api_base_cpp),
    ("device/xiaomi/vayu/gps/core/LocAdapterBase.cpp", edit_gps_loc_adapter_base),
    ("device/xiaomi/vayu/gps/gnss/GnssAdapter.cpp", edit_gps_gnss_adapter),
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
