# main.py
#
# G26 - MQ2 (quimicos feos)
# G25 - Puerta (Hasta ahora tenemos un boton pero es lo mismo :vvv)
# G33 - servomotor 
#
#   lab/mq2          -> {"raw": int, "alarm": bool, "ts": epoch}
#   lab/door         -> {"state": "open"|"closed", "ts": epoch, ...}
#   lab/latch        -> {"locked": bool, "ts": epoch}

import time
import network
import ujson
import ntptime
from machine import Pin, PWM, ADC
from umqtt.simple import MQTTClient

#//////// CONFIG
WIFI_SSID   = "YOUR_SSID"
WIFI_PASS   = "YOUR_PASS"
MQTT_BROKER = "192.168.0.114"
MQTT_PORT   = 1883
CLIENT_ID   = b"g26-g25-g33-lab"

TOPIC_MQ2       = b"lab/mq2"
TOPIC_DOOR      = b"lab/door"
TOPIC_LATCH     = b"lab/latch"
TOPIC_LATCH_SET = b"lab/latch/set"

#//// PINS
PIN_MQ2   = 26
PIN_DOOR  = 25
PIN_SERVO = 33

#////// TUNEO DE MQ2
MQ2_SAMPLES           = 8
MQ2_ALARM_THRESHOLD   = 2500          # calibrate for your sensor
MQ2_REPORT_INTERVAL_MS = 2000

#///// TUNEO DE PUERTA / BOTON POWER LEVEL
DOOR_CLOSED_LEVEL      = 0            # 0 = switch to GND w/ pull-up
DOOR_DEBOUNCE_MS       = 100
DOOR_REPORT_INTERVAL_MS = 5000

#/////// TUNEO DE SERVO
#(50 Hz, 0.5ms..2.5ms -> 0..180 deg)
SERVO_FREQ        = 50
SERVO_MIN_DUTY    = 1638
SERVO_MAX_DUTY    = 8191
LATCH_LOCK_ANGLE  = 10
LATCH_UNLOCK_ANGLE = 90
SERVO_SETTLE_MS   = 400




#/////////// HARDWARE
mq2 = ADC(Pin(PIN_MQ2))
mq2.atten(ADC.ATTN_11DB)

door_pin = Pin(PIN_DOOR, Pin.IN, Pin.PULL_UP)

servo = PWM(Pin(PIN_SERVO), freq=SERVO_FREQ)

# ------------------------------------------------------------------
# Shared state
# ------------------------------------------------------------------
client            = None
latch_locked      = False
door_open         = False
door_open_since_ms = None
door_last_change_ms = 0
_pending_latch    = None      # action requested by Node-RED

# ------------------------------------------------------------------
# Servo / latch
# ------------------------------------------------------------------
def _angle_to_duty(angle):
    if angle < 0:   angle = 0
    if angle > 180: angle = 180
    return SERVO_MIN_DUTY + int((SERVO_MAX_DUTY - SERVO_MIN_DUTY) * angle / 180)


def publish_latch():
    if client is None:
        return
    try:
        client.publish(TOPIC_LATCH,
                       ujson.dumps({"locked": latch_locked, "ts": time.time()}))
    except OSError as e:
        print("publish_latch failed:", e)


def set_latch(locked):
    global latch_locked
    latch_locked = locked
    angle = LATCH_LOCK_ANGLE if locked else LATCH_UNLOCK_ANGLE
    servo.duty_u16(_angle_to_duty(angle))
    time.sleep_ms(SERVO_SETTLE_MS)
    print("Latch ->", "LOCKED" if locked else "UNLOCKED")
    publish_latch()


# ------------------------------------------------------------------
# MQ2 sensor
# ------------------------------------------------------------------
def read_mq2():
    total = 0
    for _ in range(MQ2_SAMPLES):
        total += mq2.read()
        time.sleep_ms(2)
    return total // MQ2_SAMPLES


def publish_mq2():
    if client is None:
        return
    val = read_mq2()
    payload = ujson.dumps({
        "raw":   val,
        "alarm": val >= MQ2_ALARM_THRESHOLD,
        "ts":    time.time(),
    })
    try:
        client.publish(TOPIC_MQ2, payload)
    except OSError as e:
        print("publish_mq2 failed:", e)


# ------------------------------------------------------------------
# Door switch
# ------------------------------------------------------------------
def publish_door(state, extra=None):
    if client is None:
        return
    payload = {"state": state, "ts": time.time()}
    if extra:
        payload.update(extra)
    try:
        client.publish(TOPIC_DOOR, ujson.dumps(payload))
    except OSError as e:
        print("publish_door failed:", e)


def process_door():
    """Detect open/close edges with simple debounce and publish durations."""
    global door_open, door_open_since_ms, door_last_change_ms

    now_ms = time.ticks_ms()
    closed = (door_pin.value() == DOOR_CLOSED_LEVEL)

    # ignore changes inside debounce window
    if time.ticks_diff(now_ms, door_last_change_ms) < DOOR_DEBOUNCE_MS:
        return

    if closed and door_open:
        # --- door just closed ---
        duration_s = time.ticks_diff(now_ms, door_open_since_ms) / 1000.0
        door_open = False
        door_open_since_ms = None
        door_last_change_ms = now_ms
        print("Door closed; was open for %.2f s" % duration_s)
        publish_door("closed", {"open_duration_s": round(duration_s, 2)})

    elif (not closed) and (not door_open):
        # --- door just opened ---
        door_open = True
        door_open_since_ms = now_ms
        door_last_change_ms = now_ms
        print("Door opened")
        publish_door("open")


def publish_door_heartbeat():
    extra = {}
    if door_open and door_open_since_ms is not None:
        extra["open_for_s"] = round(
            time.ticks_diff(time.ticks_ms(), door_open_since_ms) / 1000.0, 2)
    publish_door("open" if door_open else "closed", extra)


# ------------------------------------------------------------------
# MQTT callback (just sets a flag; main loop applies it)
# ------------------------------------------------------------------
def on_mqtt_message(topic, msg):
    global _pending_latch
    print("MQTT rx:", topic, msg)
    if topic != TOPIC_LATCH_SET:
        return

    action = None
    try:
        data = ujson.loads(msg)
        if isinstance(data, dict):
            action = str(data.get("action", "")).lower()
    except Exception:
        action = msg.decode().strip().lower()

    if action in ("lock", "close", "closed", "1", "true"):
        _pending_latch = True
    elif action in ("unlock", "open", "opened", "0", "false"):
        _pending_latch = False


# ------------------------------------------------------------------
# WiFi / MQTT plumbing
# ------------------------------------------------------------------
def wifi_connect():
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if not wlan.isconnected():
        print("Connecting WiFi...")
        wlan.connect(WIFI_SSID, WIFI_PASS)
        for _ in range(30):
            if wlan.isconnected():
                break
            time.sleep(1)

    if not wlan.isconnected():
        print("WiFi failed")
        return False

    print("WiFi up:", wlan.ifconfig())
    try:
        ntptime.settime()
        print("NTP synced:", time.localtime())
    except Exception as e:
        print("NTP sync failed (timestamps will be uptime):", e)
    return True


def mqtt_connect():
    c = MQTTClient(CLIENT_ID, MQTT_BROKER, port=MQTT_PORT, keepalive=60)
    c.set_callback(on_mqtt_message)
    c.connect()
    c.subscribe(TOPIC_LATCH_SET)
    print("MQTT connected to", MQTT_BROKER)
    return c


def mqtt_ensure():
    """Block until we have a live MQTT client."""
    global client
    while client is None:
        if not wifi_connect():
            time.sleep(3)
            continue
        try:
            client = mqtt_connect()
        except OSError as e:
            print("MQTT connect error:", e)
            time.sleep(3)


#       .............
#       :   MAIN    :\
#       :............\
#       \\\\\\\\\\\\\
def main():
    global client, _pending_latch

    mqtt_ensure()
    set_latch(False)                      # start unlocked

    last_mq2_ms      = 0
    last_door_hb_ms  = 0

    while True:
        try:
            client.check_msg()            # non-blocking poll
            now = time.ticks_ms()

            # apply any requested latch change
            if _pending_latch is not None:
                set_latch(_pending_latch)
                _pending_latch = None

            # periodic MQ2 report
            if time.ticks_diff(now, last_mq2_ms) >= MQ2_REPORT_INTERVAL_MS:
                publish_mq2()
                last_mq2_ms = now

            # door edge detection
            process_door()

            # periodic door heartbeat
            if time.ticks_diff(now, last_door_hb_ms) >= DOOR_REPORT_INTERVAL_MS:
                publish_door_heartbeat()
                last_door_hb_ms = now

            time.sleep_ms(20)

        except OSError as e:
            print("Loop error:", e)
            try:
                client.disconnect()
            except Exception:
                pass
            client = None
            mqtt_ensure()
            # restore servo to last known latch state
            set_latch(latch_locked)


if __name__ == "__main__":
    main()
