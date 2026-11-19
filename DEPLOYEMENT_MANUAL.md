# Integrating the ESP32 Lab Monitor into an Existing Node-RED MQTT Setup

This guide walks you through wiring the MicroPython firmware (`main.py`) into an
**already running** Node-RED + Mosquitto installation, building the SCADA
dashboard, and verifying end-to-end.

---

## 0. What the ESP32 publishes / subscribes

| Direction  | Topic             | Payload (JSON)                                                    | When                        |
|------------|-------------------|-------------------------------------------------------------------|-----------------------------|
| publish    | `lab/mq2`         | `{"raw":int, "alarm":bool, "ts":epoch}`                           | every 2 s                   |
| publish    | `lab/door`        | `{"state":"open"\|"closed", "ts":epoch, ...}`                     | on edge + heartbeat         |
| publish    | `lab/latch`       | `{"locked":bool, "ts":epoch}`                                     | after every latch change    |
| subscribe  | `lab/latch/set`   | `"lock"` / `"unlock"` / `"1"` / `"0"` / `{"action":"lock"}`       | when user presses a button  |

Door edge payloads:
- **open**  → `{"state":"open", "ts":...}`
- **close** → `{"state":"closed", "ts":..., "open_duration_s":float}`

Heartbeat payloads add `open_for_s` while the door is open.

---

## 1. Prerequisites on the Node-RED side

You said the setup already exists — confirm these are true:

1. **Mosquitto broker reachable from the ESP32 LAN.**
   From the Node-RED host:
   ```bash
   mosquitto_sub -h 192.168.0.114 -t 'lab/#' -v
   ```
   The ESP32 will connect to the **same** `192.168.0.114:1883`.

2. **`node-red-contrib-dashboard` is installed** (for gauges / buttons).
   Palette Manager → Install → `node-red-dashboard`.
   *(Node-RED 3+ ships dashboard 2.0 as `@flowfuse/node-red-dashboard`;
   the flow below uses the classic `node-red-dashboard` nodes. If you only
   have dashboard 2.0, the equivalent nodes are `ui-gauge`, `ui-button`,
   `ui-text` — same wiring, different node type names.)*

3. **`node-red-contrib-moment` (optional)** — used only to make pretty
   timestamps in the table. If missing, replace the `moment` nodes with a
   `change` node returning `msg.payload.ts * 1000`.

4. **No authentication on the broker** for the `lab/#` topics. If your
   existing broker *does* require auth, see §6.

---

## 2. Verify the ESP32 is talking first

Before touching Node-RED, confirm the firmware is publishing.

```bash
mosquitto_sub -h 192.168.0.114 -t 'lab/#' -v
```

You should see, within ~10 s:

```
lab/mq2 {"raw":3120,"alarm":true,"ts":1763581200}
lab/door {"state":"open","ts":1763581202}
lab/latch {"locked":false,"ts":1763581202}
lab/door {"state":"open","ts":1763581207,"open_for_s":5.0}
```

If nothing arrives → check `WIFI_SSID` / `WIFI_PASS`, `MQTT_BROKER`, and that
the ESP32 can ping `192.168.0.114`. Also check the MicroPython REPL — the
script prints `MQTT connected to 192.168.0.114` on success.

Now try commanding the latch:

```bash
mosquitto_pub -h 192.168.0.114 -t lab/latch/set -m lock
```

The servo should move and `lab/latch` should echo `{"locked":true,...}`.
If yes, the firmware side is done.

---

## 3. Import the flow

1. Node-RED editor → hamburger menu → **Import**.
2. Paste the JSON in §5, click **Import**.
3. Drag it to a free spot on your workspace (it is self-contained).
4. Deploy.

The flow is grouped into four tabs:

| Tab name              | Purpose                                   |
|-----------------------|-------------------------------------------|
| `Lab / Gas`           | MQ2 gauge, alarm indicator, history       |
| `Lab / Door`          | Door state, open-time tracker, event log  |
| `Lab / Latch`         | Lock / unlock buttons + status            |
| `Lab / Debug`         | Raw feed for troubleshooting              |

All four share a single **MQTT config node** pointing at
`192.168.0.114:1883` (no credentials). If your existing setup already
defines an MQTT config node for that broker, swap the node in the flow for
yours — every `mqtt in` / `mqtt out` has a config dropdown.

---

## 4. How the pieces fit together

### 4.1 Gas (`lab/mq2`)

```
[mqtt in lab/mq2] ──► [json] ──►┬── [ui_gauge "MQ2 raw"]
                                ├── [switch alarm==true] ──► [ui_text "GAS ALARM"]
                                └── [function: ts*1000] ──► [ui_chart]
```

- The **gauge** shows the raw ADC value (0–4095).
- The **switch** highlights an alarm banner when `alarm` is `true`.
- The **chart** shows the last 30 min of raw values.
- To trigger a *real* alarm (buzzer, email, Telegram), attach a
  `node-red-node-email`, `node-red-contrib-telegrambot`, or a
  `sound` node on the `true` output of the switch.

**Set the alarm threshold** on the firmware side
(`MQ2_ALARM_THRESHOLD` in `main.py`). Node-RED just displays it. If you
want to tune it live, add a second `mqtt out` publishing to
`lab/mq2/offset` and extend the firmware — out of scope here.

### 4.2 Door (`lab/door`)

```
[mqtt in lab/door] ──► [json] ──►┬── [ui_text "state"]
                                ├── [switch state=="closed"] ──► [ui_text "last opened dur."]
                                └── [function: build event row] ──► [ui_table]
```

- **State** text turns green/red via dashboard theme override
  (`ui_text` → *Colors* → value-based).
- **`open_duration_s`** arrives only on the `closed` message; the flow
  stores it in `flow.set("lastOpenDuration", ...)` so it survives page
  reloads.
- The **event table** keeps the last 20 open/close events with human
  timestamps. We use `moment` to turn the epoch into `HH:mm:ss`.

Heartbeats (`open_for_s`) are filtered out of the table — only genuine
edges (`state` transitions) are logged.

### 4.3 Latch (`lab/latch` / `lab/latch/set`)

```
[ui_button "Lock"]   ──► [change: set payload="lock"]   ──► [mqtt out lab/latch/set]
[ui_button "Unlock"] ──► [change: set payload="unlock"] ──► [mqtt out lab/latch/set]

[mqtt in lab/latch] ──► [json] ──► [ui_text "locked?"] ──► [ui_switch "Locked" (indicator only)]
```

- Two push buttons on the dashboard drive the servo.
- The **switch node** on the dashboard is *display only* — its input comes
  from `lab/latch`, so it always reflects the ESP32's real state, even if
  someone presses the physical latch (not possible in this design, but
  good hygiene).
- The buttons use `msg.payload` strings so they work even if the ESP32 is
  offline (messages just queue in Mosquitto).

**Don't** wire the two buttons into the same `mqtt out` without the
`change` nodes — otherwise the topic payload becomes the button's default
`msg.payload` (`true`), and the ESP32 firmware expects `lock` / `unlock`.
The `change` nodes are what make `mosquitto_pub`-style payloads work.

---

## 5. The flow JSON

Import this block (it is one self-contained flow). Replace the MQTT
broker IP if different from `192.168.0.114`.

```json
[
  {
    "id": "lab_mqtt_cfg",
    "type": "mqtt-broker",
    "name": "Lab broker (192.168.0.114)",
    "broker": "192.168.0.114",
    "port": "1883",
    "clientid": "nodered_lab_scada",
    "autoConnect": true,
    "usetls": false,
    "protocolVersion": "4",
    "keepalive": "60",
    "cleansession": true
  },
  {
    "id": "lab_tab_gas",
    "type": "tab",
    "label": "Lab / Gas",
    "disabled": false
  },
  {
    "id": "lab_tab_door",
    "type": "tab",
    "label": "Lab / Door",
    "disabled": false
  },
  {
    "id": "lab_tab_latch",
    "type": "tab",
    "label": "Lab / Latch",
    "disabled": false
  },
  {
    "id": "lab_tab_debug",
    "type": "tab",
    "label": "Lab / Debug",
    "disabled": false
  },

  { "id": "g_in_mq2",   "type": "mqtt in", "z": "lab_tab_gas",   "name": "lab/mq2",
    "topic": "lab/mq2", "qos": "0", "datatype": "auto", "broker": "lab_mqtt_cfg",
    "x": 140, "y": 80, "wires": [["g_json"]] },
  { "id": "g_json",     "type": "json",   "z": "lab_tab_gas",   "name": "",
    "property": "payload", "action": "", "pretty": false,
    "x": 320, "y": 80, "wires": [["g_gauge","g_alarm_sw","g_chart_prep","g_dbg"]] },
  { "id": "g_gauge",    "type": "ui_gauge","z": "lab_tab_gas", "name": "MQ2 raw",
    "group": "grp_gas", "order": 1, "width": "6", "height": "4",
    "gtype": "gage", "min": "0", "max": "4095", "colors": "[\"#00b500\",\"#e6e600\",\"#ca3838\"]",
    "seg1": "", "seg2": "", "units": "", "x": 540, "y": 40,
    "wires": [] },
  { "id": "g_alarm_sw", "type": "switch","z": "lab_tab_gas",   "name": "alarm?",
    "property": "payload.alarm", "rules": [{"t":"true"}], "checkall": "true",
    "repair": false, "outputs": 1, "x": 520, "y": 120,
    "wires": [["g_alarm_txt"]] },
  { "id": "g_alarm_txt","type": "ui_text","z": "lab_tab_gas", "name": "GAS ALARM",
    "group": "grp_gas", "order": 2, "width": "6", "height": "2",
    "format": "{{msg.payload.alarm ? '⚠ GAS ALARM ⚠' : 'OK'}}",
    "x": 740, "y": 120, "wires": [] },
  { "id": "g_chart_prep","type": "function","z": "lab_tab_gas","name": "ts*1000",
    "func": "msg.payload = msg.payload.raw;\nmsg.topic = 'mq2';\nreturn msg;",
    "outputs": 1, "x": 520, "y": 200, "wires": [["g_chart"]] },
  { "id": "g_chart",    "type": "ui_chart","z": "lab_tab_gas", "name": "MQ2 history",
    "group": "grp_gas", "order": 3, "width": "12", "height": "5",
    "chartType": "line", "legend": "false", "xformat": "HH:mm:ss",
    "removeOlder": "30", "removeOlderUnit": "60",
    "x": 720, "y": 200, "wires": [[]] },
  { "id": "g_dbg",      "type": "debug",  "z": "lab_tab_gas",   "name": "mq2 raw",
    "active": true, "tosidebar": true, "console": false, "complete": "payload",
    "x": 530, "y": 260, "wires": [] },

  { "id": "d_in",       "type": "mqtt in","z": "lab_tab_door",  "name": "lab/door",
    "topic": "lab/door", "qos": "0", "datatype": "auto", "broker": "lab_mqtt_cfg",
    "x": 140, "y": 80, "wires": [["d_json"]] },
  { "id": "d_json",     "type": "json",   "z": "lab_tab_door",  "name": "",
    "property": "payload", "action": "", "pretty": false,
    "x": 320, "y": 80, "wires": [["d_state_txt","d_edge_sw","d_dbg"]] },
  { "id": "d_state_txt","type": "ui_text","z": "lab_tab_door", "name": "Door state",
    "group": "grp_door", "order": 1, "width": "4", "height": "2",
    "format": "{{msg.payload.state === 'open' ? 'OPEN' : 'CLOSED'}}",
    "x": 540, "y": 40, "wires": [] },
  { "id": "d_edge_sw",  "type": "switch", "z": "lab_tab_door", "name": "has duration?",
    "property": "payload.open_duration_s", "rules": [{"t":"nnull"}],
    "checkall": "true", "repair": false, "outputs": 2,
    "x": 540, "y": 100, "wires": [["d_dur_txt"],["d_log"]] },
  { "id": "d_dur_txt",  "type": "ui_text","z": "lab_tab_door", "name": "Last open duration",
    "group": "grp_door", "order": 2, "width": "4", "height": "2",
    "format": "{{msg.payload.open_duration_s}} s",
    "x": 780, "y": 60, "wires": [] },
  { "id": "d_log",      "type": "function","z": "lab_tab_door","name": "append event",
    "func": "const ctx = flow.get('doorLog') || [];\nconst ts = new Date(msg.payload.ts*1000).toISOString().substring(11,19);\nconst row = { time: ts, event: msg.payload.state === 'open' ? 'OPEN' : 'CLOSED ('+msg.payload.open_duration_s+'s)' };\nctx.push(row);\nwhile (ctx.length > 20) ctx.shift();\nflow.set('doorLog', ctx);\nmsg.payload = ctx;\nreturn msg;",
    "outputs": 1, "x": 780, "y": 140, "wires": [["d_table"]] },
  { "id": "d_table",    "type": "ui_table","z": "lab_tab_door","name": "Door events",
    "group": "grp_door", "order": 3, "width": "8", "height": "6",
    "columns": "[{\"field\":\"time\",\"title\":\"Time\"},{\"field\":\"event\",\"title\":\"Event\"}]",
    "x": 990, "y": 140, "wires": [] },
  { "id": "d_dbg",      "type": "debug",  "z": "lab_tab_door", "name": "door",
    "active": true, "tosidebar": true, "console": false, "complete": "payload",
    "x": 520, "y": 200, "wires": [] },

  { "id": "l_in",       "type": "mqtt in","z": "lab_tab_latch", "name": "lab/latch",
    "topic": "lab/latch", "qos": "0", "datatype": "auto", "broker": "lab_mqtt_cfg",
    "x": 150, "y": 80, "wires": [["l_json"]] },
  { "id": "l_json",     "type": "json",   "z": "lab_tab_latch", "name": "",
    "property": "payload", "action": "", "pretty": false,
    "x": 330, "y": 80, "wires": [["l_status_txt","l_indicator"]] },
  { "id": "l_status_txt","type": "ui_text","z":"lab_tab_latch","name": "Latch status",
    "group": "grp_latch", "order": 1, "width": "6", "height": "2",
    "format": "{{msg.payload.locked ? 'LOCKED' : 'UNLOCKED'}}",
    "x": 570, "y": 40, "wires": [] },
  { "id": "l_indicator","type": "ui_switch","z":"lab_tab_latch","name": "Locked",
    "group": "grp_latch", "order": 2, "width": "6", "height": "2",
    "label": "Locked", "tooltip": "", "passthru": false,
    "onvalue": "true", "offvalue": "false", "style": "",
    "oncolor": "#1e90ff", "offcolor": "#cccccc",
    "x": 560, "y": 100, "wires": [[]] },
  { "id": "l_btn_lock", "type": "ui_button","z":"lab_tab_latch","name": "LOCK",
    "group": "grp_latch", "order": 3, "width": "3", "height": "2",
    "label": "LOCK", "tooltip": "", "color": "red", "bgcolor": "#a02020",
    "payload": "lock", "payloadType": "str", "passthru": false,
    "topic": "", "topicType": "str",
    "x": 540, "y": 180, "wires": [["l_lock_chg"]] },
  { "id": "l_btn_unlock","type":"ui_button","z":"lab_tab_latch","name": "UNLOCK",
    "group": "grp_latch", "order": 4, "width": "3", "height": "2",
    "label": "UNLOCK", "tooltip": "", "color": "green", "bgcolor": "#208020",
    "payload": "unlock", "payloadType": "str", "passthru": false,
    "topic": "", "topicType": "str",
    "x": 540, "y": 240, "wires": [["l_unlock_chg"]] },
  { "id": "l_lock_chg", "type": "change","z": "lab_tab_latch", "name": "payload=lock",
    "rules": [{"t":"set","p":"payload","pt":"msg","to":"lock","tot":"str"}],
    "action": "", "property": "", "from": "", "to": "", "reg": false,
    "x": 760, "y": 180, "wires": [["l_out"]] },
  { "id": "l_unlock_chg","type":"change","z": "lab_tab_latch","name": "payload=unlock",
    "rules": [{"t":"set","p":"payload","pt":"msg","to":"unlock","tot":"str"}],
    "action": "", "property": "", "from": "", "to": "", "reg": false,
    "x": 760, "y": 240, "wires": [["l_out"]] },
  { "id": "l_out",      "type": "mqtt out","z":"lab_tab_latch", "name": "lab/latch/set",
    "topic": "lab/latch/set", "qos": "0", "retain": false, "broker": "lab_mqtt_cfg",
    "x": 990, "y": 210, "wires": [] },

  { "id": "x_in",       "type": "mqtt in","z": "lab_tab_debug", "name": "lab/#",
    "topic": "lab/#", "qos": "0", "datatype": "auto", "broker": "lab_mqtt_cfg",
    "x": 130, "y": 80, "wires": [["x_dbg"]] },
  { "id": "x_dbg",      "type": "debug",  "z": "lab_tab_debug", "name": "all lab",
    "active": true, "tosidebar": true, "console": false, "complete": "payload",
    "x": 330, "y": 80, "wires": [] },

  { "id": "grp_gas",    "type": "ui_group","z": "", "name": "Gas sensor",
    "tab": "ui_tab_lab", "order": 1, "disp": true, "width": "12", "collapse": false },
  { "id": "grp_door",   "type": "ui_group","z": "", "name": "Door",
    "tab": "ui_tab_lab", "order": 2, "disp": true, "width": "12", "collapse": false },
  { "id": "grp_latch",  "type": "ui_group","z": "", "name": "Latch",
    "tab": "ui_tab_lab", "order": 3, "disp": true, "width": "6", "collapse": false },
  { "id": "ui_tab_lab", "type": "ui_tab", "z": "", "name": "Lab",
    "icon": "dashboard", "order": 1, "disabled": false, "hidden": false }
]
```

> **Note on the JSON above:** IDs are short and readable for docs.
> The dashboard groups/tab are declared inline; if you already have a
> dashboard tab you like (say "Plant" or "Home"), swap `ui_tab_lab` in
> the group definitions for your tab's ID, or import everything and let
> Node-RED remap. If you get an "unknown node type `ui_gauge`" error,
> your dashboard palette is missing — install `node-red-dashboard` as
> described in §1.

---

## 6. If your existing broker uses authentication

The firmware connects with **no credentials**, matching the prompt. If
your Mosquitto later adds users/passwords:

**Option A — open the lab topics.**
In `mosquitto.conf`:
```
allow_anonymous true
```
or with a per-user ACL file:
```
user lab_esp
topic readwrite lab/#
```
and a matching `password_file`. (Then add the username/password to
`MQTTClient(...)` in `main.py`.)

**Option B — bridge.**
Keep the firmware on an anonymous internal broker and bridge `lab/#` to
the authenticated one. Heavier; usually Option A is fine on a lab LAN.

---

## 7. Persisting history (optional but recommended)

Node-RED's dashboard history is in-memory only. To keep gas events:

1. Add an **influxdb out** node (or `node-red-contrib-influxdb`) on the
   `mq2` and `door` outputs.
2. Point it at InfluxDB 2.x, bucket `lab`, measurement `mq2` / `door`,
   `field`: `raw`, `open_duration_s`.
3. Add a **Grafana** dashboard on the same host for long-term plots.

For a quick start, `node-red-contrib-influxdb` with **InfluxDB 1.8**
is simplest:
```
[function: build influx payload] ──► [influxdb out]
   msg.measurement = 'mq2';
   msg.payload = [{ raw: msg.payload.raw, ts: msg.payload.ts*1000 }];
   return msg;
```

---

## 8. End-to-end verification checklist

1. **Broker sniff** — `mosquitto_sub -h 192.168.0.114 -t 'lab/#' -v`
   shows the four topics. ✔
2. **`mosquitto_pub -t lab/latch/set -m lock`** moves the servo. ✔
3. **Node-RED → Debug tab** shows `mq2 raw` every 2 s. ✔
4. **Dashboard → Lab tab** shows all three groups populated. ✔
5. **Press LOCK** on the dashboard → servo closes → `Locked` indicator
   flips to blue → `lab/latch` message seen in `mosquitto_sub`. ✔
6. **Open the door** → `Door state` turns "OPEN"; **close** → duration
   appears in the "Last open duration" widget and a row is added to the
   door events table. ✔
7. **Blow on the MQ2** (or wave a lighter near it) until `raw` >
   `MQ2_ALARM_THRESHOLD` → "⚠ GAS ALARM ⚠" appears. ✔

If any step fails, jump to §9.

---

## 9. Troubleshooting

| Symptom                                    | Likely cause / fix                                                      |
|--------------------------------------------|-------------------------------------------------------------------------|
| No `lab/*` messages at all                 | ESP32 WiFi/MQTT failure. Open REPL, check prints. Try pinging the broker. |
| `lab/mq2` never updates                    | Broker reachable from `mosquitto_sub` on the *broker host*, but not from the ESP32's subnet. Check VLAN/firewall. |
| `puback`/`OSError` on the ESP32            | MQTT keepalive too short or broker under load. Increase `keepalive` to 120 in `MQTTClient`. |
| Latch button does nothing                  | The `mqtt out` node isn't using the right broker config, or it's publishing to `lab/latch` (missing `/set`). Check the topic field. |
| Latch keeps resetting to unlocked          | ESP32 reboot loop (brownout). Use a 5 V supply with ≥1 A; don't power the servo from the ESP32's 3.3 V. |
| `open_duration_s` missing on close         | Switch debounce too tight, or the switch isn't pulled to GND on close. Check `DOOR_CLOSED_LEVEL` in `main.py`. |
| Timestamps are wrong                       | NTP didn't sync on boot. The firmware prints `NTP sync failed` — either open UDP 123 to `pool.ntp.org` or accept `uptime` timestamps. |
| Dashboard says `unknown node type ui_gauge`| `node-red-dashboard` (classic) not installed, or you only have dashboard 2.0. Install the classic package or remap nodes as noted in §1. |

---

## 10. What to change if the firmware is yours to modify

These are knobs on the **firmware** side, not the Node-RED side, but they
are the ones you'll most want to touch once the dashboard is running:

| Constant in `main.py`   | Effect                                                  |
|-------------------------|---------------------------------------------------------|
| `MQ2_ALARM_THRESHOLD`   | Raw ADC value where `alarm:true` fires. Calibrate against your chemicals. |
| `MQ2_REPORT_INTERVAL_MS`| How often `lab/mq2` is published. 2000 ms is safe.      |
| `LATCH_LOCK_ANGLE`      | Servo angle when locked. Tune for your latch geometry.  |
| `LATCH_UNLOCK_ANGLE`    | Servo angle when unlocked.                              |
| `DOOR_DEBOUNCE_MS`      | Debounce on the door reed switch. 100 ms handles typical switches. |
| `DOOR_CLOSED_LEVEL`     | `0` if the switch shorts to GND on close (pull-up), `1` if it shorts to 3V3. |

Everything else in the Node-RED flow can be tweaked live without
re-flashing the ESP32.