"""Puts the vitals demo into ThingsBoard, or takes it out again.

    python deploy_demo.py start    create/update device "Bed 01", its baseline, and the rule chain
    python deploy_demo.py stop     delete the rule chain (stops the simulator; the recorded data stays)

Only touches the device "Bed 01" and the rule chain "Vitals Methods Demo". The Root Rule Chain is not changed.
Login: TB_USER / TB_PASSWORD environment variables, otherwise the ThingsBoard demo tenant account.
"""
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("TB_URL", "http://localhost:8080")
HERE = pathlib.Path(__file__).parent
CHAIN, DEVICE = "Vitals Methods Demo", "Bed 01"
KEYS = ["heartRate", "respRate", "spo2", "systolicBP", "temperature"]
ONE_DAY = 86400  # recorded readings delete themselves after a day
token = None


def call(method, path, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Authorization"] = "Bearer " + token
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, method=method, headers=headers, data=data)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read()
            return json.loads(text) if text else None
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path} failed: {e.code} {e.read().decode()[:500]}")


def read(name):
    return (HERE / name).read_text(encoding="utf-8")


def find_chain():
    chains = call("GET", "/api/ruleChains?pageSize=100&page=0")["data"]
    return next((c for c in chains if c["name"] == CHAIN), None)


def find_or_create_device():
    devices = call("GET", "/api/tenant/devices?pageSize=1000&page=0")["data"]
    found = next((d for d in devices if d["name"] == DEVICE), None)
    return found or call("POST", "/api/device", {"name": DEVICE, "type": "patient-monitor", "label": "Simulated patient"})


def tbel(script, **extra):
    return {"scriptLang": "TBEL", "jsScript": "return msg;", "tbelScript": script, **extra}


SINCE = """
var when = metadata.truth == "none" ? "NO CONDITION RUNNING (false alarm)" : metadata.since + " min after " + metadata.truth + " condition began";
"""
LOG_RAISED = SINCE + 'return "VITALS | ALERT   | " + metadata.method + " | " + metadata.severity + " | " + metadata.reason + " | " + when;'
LOG_CLEARED = 'return "VITALS | cleared | " + metadata.method;'
LOG_EVENT = 'return "VITALS | ------- | SIMULATOR " + metadata.event;'
ROUTE = """// RAISE and CLEAR go to the alarm nodes. HOLD goes nowhere: nothing changes.
if (metadata.state == "RAISE") { return ["Raise"]; }
if (metadata.state == "CLEAR") { return ["Clear"]; }
return ["Hold"];"""
DETAILS = "return { reason: metadata.reason, method: metadata.method };"


def build(device_id):
    """Returns (nodes, connections) of the rule chain."""
    pkg = "org.thingsboard.rule.engine."
    nodes, links = [], []

    def node(name, cls, config, x, y, version=0):
        nodes.append({"type": pkg + cls, "name": name, "configurationVersion": version, "configuration": config,
                      "debugSettings": {"failuresEnabled": True, "allEnabled": False, "allEnabledUntil": 0},
                      "singletonMode": False, "additionalInfo": {"layoutX": x, "layoutY": y, "description": ""}})
        return len(nodes) - 1

    def link(a, relation, b):
        links.append({"fromIndex": a, "toIndex": b, "type": relation})

    save_cfg = {"defaultTTL": ONE_DAY, "useServerTs": False, "processingSettings": {"type": "ON_EVERY_MESSAGE"}}
    alarm_script = {"scriptLang": "TBEL", "alarmDetailsBuildJs": "return {};", "alarmDetailsBuildTbel": DETAILS, "alarmType": "${method}"}

    gen = node("Vitals simulator", "debug.TbMsgGeneratorNode",
               tbel(read("episode-generator.tbel"), msgCount=0, periodInSeconds=1, originatorType="DEVICE", originatorId=device_id), 40, 260, 2)
    save = node("Save vitals", "telemetry.TbMsgTimeseriesNode", save_cfg, 300, 260, 1)
    attrs = node("Get patient baseline", "metadata.TbGetAttributesNode",
                 {"clientAttributeNames": [], "sharedAttributeNames": [], "serverAttributeNames": ["baseline"], "latestTsKeyNames": [],
                  "tellFailureIfAbsent": True, "getLatestValueWithTs": False, "fetchTo": "METADATA"}, 540, 260, 1)
    window = node("Get last 40 readings", "metadata.TbGetTelemetryNode",
                  {"latestTsKeyNames": KEYS, "fetchMode": "ALL", "orderBy": "ASC", "aggregation": "NONE", "limit": 1000,
                   "startInterval": 40, "startIntervalTimeUnit": "SECONDS", "endInterval": 1, "endIntervalTimeUnit": "MILLISECONDS",
                   "useMetadataIntervalPatterns": False, "startIntervalPattern": "", "endIntervalPattern": ""}, 780, 260, 2)
    shared = read("methods/_shared.tbel")
    methods = [node(title, "transform.TbTransformMsgNode", tbel(shared + "\n" + read("methods/" + f)), 1040, 60 + 100 * i)
               for i, (title, f) in enumerate([("Method 1: NEWS2", "1-news2.tbel"), ("Method 2: EWMA", "2-ewma.tbel"),
                                               ("Method 3: CUSUM", "3-cusum.tbel"), ("Method 4: Trend forecast", "4-trend.tbel"),
                                               ("Method 5: Mahalanobis", "5-mahalanobis.tbel")])]
    scores = node("Save method scores", "telemetry.TbMsgTimeseriesNode", save_cfg, 1320, 460, 1)
    route = node("Raise or clear?", "filter.TbJsSwitchNode", tbel(ROUTE), 1320, 260)
    create = node("Create alarm", "action.TbCreateAlarmNode",
                  {**alarm_script, "severity": "${severity}", "dynamicSeverity": True, "propagate": False, "propagateToOwner": False,
                   "propagateToTenant": False, "useMessageAlarmData": False, "overwriteAlarmDetails": True, "relationTypes": []}, 1580, 200)
    clear = node("Clear alarm", "action.TbClearAlarmNode", dict(alarm_script), 1580, 320)
    console = node("Console alert (AI request goes here)", "action.TbLogNode", tbel(LOG_RAISED), 1840, 200)
    cleared = node("Console: cleared", "action.TbLogNode", tbel(LOG_CLEARED), 1840, 320)
    marker = node("Condition starts or ends?", "filter.TbJsFilterNode", tbel('return metadata.event != null && metadata.event != "";'), 300, 420)
    event = node("Console: simulator event", "action.TbLogNode", tbel(LOG_EVENT), 540, 420)

    link(gen, "Success", save)
    link(gen, "Success", marker)
    link(marker, "True", event)
    link(save, "Success", attrs)
    link(attrs, "Success", window)
    for m in methods:
        link(window, "Success", m)
        link(m, "Success", scores)
        link(m, "Success", route)
    link(route, "Raise", create)
    link(route, "Clear", clear)
    link(create, "Created", console)
    link(clear, "Cleared", cleared)
    # Failures are not linked: every node records its own (open the node > Events > "Debug").
    return save, nodes, links


def start():
    device = find_or_create_device()
    device_id = device["id"]["id"]
    baseline = json.loads(read("baseline.json"))
    call("POST", f"/api/plugins/telemetry/DEVICE/{device_id}/attributes/SERVER_SCOPE", {"baseline": baseline})
    chain = find_chain() or call("POST", "/api/ruleChain", {"name": CHAIN, "type": "CORE", "debugMode": False, "root": False,
                                 "additionalInfo": {"description": "Simulated patient, five detection methods side by side, alerts to the console"}})
    chain_id = chain["id"]
    old = call("GET", f"/api/ruleChain/{chain_id['id']}/metadata")
    first, nodes, links = build(device_id)
    call("POST", "/api/ruleChain/metadata", {"ruleChainId": chain_id, "version": old.get("version"), "firstNodeIndex": first,
                                             "nodes": nodes, "connections": links, "ruleChainConnections": None})
    print(f'Running: rule chain "{CHAIN}", simulator node "Vitals simulator", device "{DEVICE}"')
    print(f"Rule chain: {BASE}/ruleChains/{chain_id['id']}")


def stop():
    chain = find_chain()
    if not chain:
        return print("Not running.")
    call("DELETE", f"/api/ruleChain/{chain['id']['id']}")
    print(f'Deleted rule chain "{CHAIN}". Device "{DEVICE}" and its data are kept.')


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("start", "stop"):
        sys.exit(__doc__)
    token = call("POST", "/api/auth/login", {"username": os.environ.get("TB_USER", "tenant@thingsboard.org"),
                                             "password": os.environ.get("TB_PASSWORD", "tenant")})["token"]
    start() if action == "start" else stop()
