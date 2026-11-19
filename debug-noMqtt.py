# main.py  — shell-sim mode (no MQTT, no WiFi, no broker)
#
# Hardware:
#   G26  ADC   MQ2 gas sensor
#   G25  Pin   door switch (to GND, internal pull-up)
#   G33  PWM   servo latch
#
# Every publish is printed as:   [MQTT] <topic> <json>
# To command the latch, type ONE letter in the REPL (no Enter needed):
#   l = lock    u = unlock    t = toggle

import time
import sys
import ujson
import uselect
from machine import Pin, PWM, ADC

# ------------------------- config ---------------------------------
PIN_MQ2, PIN_DOOR, PIN_SERVO = 26, 25, 33

MQ2_SAMPLES            = 8
MQ2_ALARM_THRESHOLD    = 2500
MQ2_REPORT_INTERVAL_MS = 2000

DOOR_CLOSED_LEVEL       = 0
DOOR_DEBOUNCE_MS        = 100
DOOR_REPORT_INTERVAL_MS = 5000

LATCH_LOCK_ANGLE   = 10
LATCH_UNLOCK_ANGLE = 90
SERVO_SETTLE_MS    = 400

SERVO_FREQ     = 50
SERVO_MIN_DUTY = 1638
SERVO_MAX_DUTY = 8191

# ------------------------- hardware -------------------------------
mq2 = ADC(Pin(PIN_MQ2))
mq2.atten(ADC.ATTN_11DB)

door_pin = Pin(PIN_DOOR, Pin.IN, Pin.PULL_UP)
servo    = PWM(Pin(PIN_SERVO), freq=SERVO_FREQ)

# ------------------------- state ----------------------------------
latch_locked        = False
door_open           = False
door_open_since_ms  = None
door_last_change_ms = 0

# --------------------- simulated MQTT -----------------------------
def publish(topic, payload_dict):
    print("[MQTT] %s %s" % (topic, ujson.dumps(payload_dict)))

# ------------------------ servo -----------------------------------
def _angle_to_duty(a):
    a = 0 if a < 0 else (180 if a > 180 else a)
    return SERVO_MIN_DUTY + int((SERVO_MAX_DUTY - SERVO_MIN_DUTY) * a / 180)

def set_latch(locked):
    global latch_locked
    latch_locked = locked
    angle = LATCH_LOCK_ANGLE if locked else LATCH_UNLOCK_ANGLE
    servo.duty_u16(_angle_to_duty(angle))
    time.sleep_ms(SERVO_SETTLE_MS)
    print("[LATCH] ->", "LOCKED" if locked else "UNLOCKED")
    publish("lab/latch", {"locked": locked, "ts": time.time()})

# -------------------------- MQ2 -----------------------------------
def publish_mq2():
    total = 0
    for _ in range(MQ2_SAMPLES):
        total += mq2.read()
        time.sleep_ms(2)
    val = total // MQ2_SAMPLES
    publish("lab/mq2",
            {"raw": val, "alarm": val >= MQ2_ALARM_THRESHOLD, "ts": time.time()})

# -------------------------- door ----------------------------------
def publish_door(state, extra=None):
    p = {"state": state, "ts": time.time()}
    if extra:
        p.update(extra)
    publish("lab/door", p)

def process_door():
    global door_open, door_open_since_ms, door_last_change_ms
    now_ms = time.ticks_ms()
    closed = (door_pin.value() == DOOR_CLOSED_LEVEL)

    if time.ticks_diff(now_ms, door_last_change_ms) < DOOR_DEBOUNCE_MS:
        return

    if closed and door_open:
        dur = time.ticks_diff(now_ms, door_open_since_ms) / 1000.0
        door_open = False
        door_open_since_ms = None
        door_last_change_ms = now_ms
        print("[DOOR] closed after %.2f s" % dur)
        publish_door("closed", {"open_duration_s": round(dur, 2)})

    elif (not closed) and (not door_open):
        door_open = True
        door_open_since_ms = now_ms
        door_last_change_ms = now_ms
        print("[DOOR] opened")
        publish_door("open")

def publish_door_heartbeat():
    extra = {}
    if door_open and door_open_since_ms is not None:
        extra["open_for_s"] = round(
            time.ticks_diff(time.ticks_ms(), door_open_since_ms) / 1000.0, 2)
    publish_door("open" if door_open else "closed", extra)

# ------------------- REPL keyboard input --------------------------
poll = uselect.poll()
poll.register(sys.stdin, uselect.POLLIN)

def handle_input():
    global latch_locked
    if not poll.poll(0):
        return
    ch = sys.stdin.read(1)
    if ch == "l":
        set_latch(True)
    elif ch == "u":
        set_latch(False)
    elif ch == "t":
        set_latch(not latch_locked)

# -------------------------- main ----------------------------------
def main():
    print("=== shell-sim mode (no MQTT broker) ===")
    print("keys: l=lock  u=unlock  t=toggle")
    set_latch(False)

    last_mq2_ms     = 0
    last_door_hb_ms = 0

    while True:
        handle_input()
        now = time.ticks_ms()

        if time.ticks_diff(now, last_mq2_ms) >= MQ2_REPORT_INTERVAL_MS:
            publish_mq2()
            last_mq2_ms = now

        process_door()

        if time.ticks_diff(now, last_door_hb_ms) >= DOOR_REPORT_INTERVAL_MS:
            publish_door_heartbeat()
            last_door_hb_ms = now

        time.sleep_ms(20)

main()