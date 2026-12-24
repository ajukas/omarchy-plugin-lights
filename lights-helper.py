#!/usr/bin/env python3
"""Drive the lights of the Avell keyboard and lightbar and the Logitech mouse.

Every command prints one JSON object on stdout, so the widget never has to
parse tool output itself.

  lights-helper.py status                         what is connected and the saved state
  lights-helper.py set <device>[,<device>…] <json>  merge <json> into the devices and apply it
  lights-helper.py set-all <json>                 same, for every device that is present
  lights-helper.py apply                          re-apply the saved state (boot, resume, replug)
  lights-helper.py aula-daemon                    keep the Aula F75 on the saved state (see below)
  lights-helper.py force-off                      turn every light off without touching the saved state
  lights-helper.py release                        undo force-off and put the saved state back

<device> is keyboard, lightbar, mouse or aula. <json> may hold any of:
  {"on": true, "color": "#rrggbb", "brightness": 0-100, "effect": "static", "speed": 1-10,
   "theme": false}
"theme" only marks that the widget keeps "color" on the Omarchy theme's accent.

The Avell's ITE 8291 (048d:ce00, rev 0.02: four RGB zones) and ITE 8233
lightbar (048d:7000; rev 0.03 drives a front and a rear bar) are written
through hidraw feature reports; the protocol comes from tuxedo-drivers (src/ite_8291, src/ite_8291_lb). The mouse goes
through solaar's HID++ RGB effects.

The Aula F75 (2.4G receiver 3554:fa09) only takes per-key colors in a direct
mode that it leaves about 1-4 s after the last frame, going back to its own
effect. So `set` only saves its state and `aula-daemon`, which the bar widget
keeps running, streams frames (and draws the effects) from that state.
"""

import colorsys
import fcntl
import math
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

STATE_DIR = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "ajukas-lights")
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "ajukas-lights")
CONFIG_FILE = os.path.join(CONFIG_DIR, "lights.json")
# While this file exists (the widget makes it after a long screen lock) every
# light is driven off, whatever the saved state says.
FORCED_OFF_FILE = os.path.join(STATE_DIR, "forced-off")

DEFAULTS = {
    "keyboard": {"on": True, "color": "#ffffff", "brightness": 60, "effect": "static", "speed": 5, "theme": False},
    "lightbar": {"on": True, "color": "#ffffff", "brightness": 60, "effect": "static", "speed": 5, "theme": False},
    "mouse": {"on": True, "color": "#ffffff", "brightness": 100, "effect": "static", "speed": 5, "theme": False},
    "aula": {"on": True, "color": "#ffffff", "brightness": 60, "effect": "static", "speed": 5, "theme": True},
}

EFFECTS = {
    "keyboard": ["static", "breathe", "wave", "rainbow"],
    "lightbar": ["static", "breathe", "wave"],
    "mouse": ["static", "breathe", "cycle"],
    "aula": ["static", "breathe", "cycle"],
}

RAINBOW = ["#ff0000", "#ff8000", "#ffff00", "#00ff00", "#00ffff", "#0000ff", "#ff00ff"]

# _IOC(_IOC_READ | _IOC_WRITE, 'H', 0x06, len): HIDIOCSFEATURE
def HIDIOCSFEATURE(length):
    return (3 << 30) | (length << 16) | (ord("H") << 8) | 0x06


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def run(argv, timeout=20):
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return out.returncode, out.stdout, out.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


class Lock:
    """One bar widget runs per monitor, so serialize device writes."""

    def __enter__(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        self.f = open(os.path.join(STATE_DIR, "lock"), "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        self.f.close()


def load_config():
    saved = load_json(CONFIG_FILE, {})
    return {dev: {**DEFAULTS[dev], **saved.get(dev, {})} for dev in DEFAULTS}


def forced_off():
    return os.path.exists(FORCED_OFF_FILE)


def effective(cfg):
    return {**cfg, "on": False} if forced_off() else cfg


def rgb(color):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(color))
    value = int(m.group(1), 16) if m else 0xFFFFFF
    return (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF


def clamp(value, low, high):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return low


# ---------------------------------------------------------------- ITE (Avell)

def hidraw_node(vendor, product):
    for node in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        hid_id = read(os.path.join(node, "device", "uevent"))
        m = re.search(r"HID_ID=\w+:0*([0-9A-Fa-f]+):0*([0-9A-Fa-f]+)", hid_id)
        if m and int(m.group(1), 16) == vendor and int(m.group(2), 16) == product:
            return "/dev/" + os.path.basename(node)
    return None


class Ite:
    """Feature-report writer for the ITE controllers (8-byte control packets)."""

    def __init__(self, product):
        self.node = hidraw_node(0x048D, product)

    @property
    def present(self):
        return self.node is not None

    @property
    def writable(self):
        return self.node is not None and os.access(self.node, os.W_OK)

    def write(self, packets):
        with open(self.node, "rb+", buffering=0) as f:
            for packet in packets:
                # No report ids on these devices: the kernel sends the 8 bytes
                # as-is, exactly like tuxedo-drivers' hid_hw_raw_request.
                buf = bytearray(packet)
                fcntl.ioctl(f, HIDIOCSFEATURE(len(buf)), buf)


def keyboard_scale(r, g, b):
    # tuxedo-drivers' default white balance for ITE 8291 keyboards: without it
    # "white" comes out clearly blue-green.
    return r, g * 126 // 255, b * 120 // 255


def keyboard_packets(cfg):
    off = [
        [0x09, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00],
        [0x12, 0x00, 0x03, 0x00, 0x00, 0x00, 0x00, 0x00],
        [0x08, 0x05, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00],
        [0x08, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00],
        [0x1A, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01],
    ]
    if not cfg["on"] or cfg["brightness"] <= 0:
        return off
    brightness = round(clamp(cfg["brightness"], 0, 100) * 0x32 / 100)
    speed = 11 - clamp(cfg["speed"], 1, 10)  # device: 0x01 fastest, 0x0a slowest
    r, g, b = keyboard_scale(*rgb(cfg["color"]))
    packets = [[0x1A, 0x00, 0x01, 0x04, 0x00, 0x00, 0x00, 0x01]]
    # Zones 1-4 for static; the animated modes cycle through palette slots 1-7.
    if cfg["effect"] == "wave":
        palette = [keyboard_scale(*rgb(c)) for c in RAINBOW]
    else:
        palette = [(r, g, b)] * (4 if cfg["effect"] == "static" else 7)
    packets += [[0x14, 0x00, i + 1, *c, 0x00, 0x00] for i, c in enumerate(palette)]
    mode, behaviour = {
        "static": (0x01, 0x00),
        "breathe": (0x02, 0x00),
        "wave": (0x03, 0x01),
        "rainbow": (0x05, 0x00),
    }.get(cfg["effect"], (0x01, 0x00))
    if cfg["effect"] == "static":
        speed = 0x03
    packets.append([0x08, 0x02, mode, speed, brightness, 0x08, behaviour, 0x00])
    return packets


def lightbar_rev():
    """bcdDevice of the lightbar's USB device, e.g. 0x0003, or 0 if unknown."""
    for node in glob.glob("/sys/class/hidraw/hidraw*"):
        if "048D:00007000" in read(os.path.join(node, "device", "uevent")).upper():
            try:
                return int(read(os.path.join(node, "device", "..", "..", "bcdDevice"), "0"), 16)
            except ValueError:
                return 0
    return 0


def lightbar_packets(cfg):
    # tuxedo-drivers knows two lightbar firmwares and tells them apart by
    # product id (7000 and 7001). The Avell's 7000 at rev 0.03 drives two
    # bars: the front one answers the 7001 commands and the rear one the 7000
    # ones, so both get written. Rev 0.02 and older only take the 7000 ones.
    # (channel, color list, mode register)
    bars = [(0x01, 0x01, 0x21)]
    if lightbar_rev() >= 0x0003:
        bars.append((0x02, 0x00, 0x22))
    if not cfg["on"] or cfg["brightness"] <= 0:
        packets = [
            [0x12, 0x00, 0x03, 0x00, 0x00, 0x00, 0x00, 0x00],
            [0x08, 0x05, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00],
        ]
        for ch, cl, reg in bars:
            packets.append([0x08, 0x01, ch, 0x00, 0x00, 0x00, 0x00, 0x00])
            packets.append([0x1A, ch, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01])
        return packets
    brightness = round(clamp(cfg["brightness"], 0, 100) * 0x64 / 100)
    speed = 11 - clamp(cfg["speed"], 1, 10)
    r, g, b = rgb(cfg["color"])
    packets = []
    for ch, cl, reg in bars:
        packets.append([0x1A, ch, 0x01, 0x04, 0x00, 0x00, 0x00, 0x01])
        if cfg["effect"] == "breathe":
            packets += [[0x14, cl, i, r, g, b, 0x00, 0x00] for i in range(1, 8)]
            packets.append([0x08, reg, 0x02, speed, brightness, 0x08, 0x00, 0x00])
        elif cfg["effect"] == "wave":
            packets.append([0x08, reg, 0x03, speed, brightness, 0x01, 0x00, 0x00])
        else:
            packets.append([0x14, cl, 0x01, r, g, b, 0x00, 0x00])
            packets.append([0x08, reg, 0x01, 0x01, brightness, 0x01, 0x00, 0x00])
    return packets


ITE_DEVICES = {
    "keyboard": (0xCE00, keyboard_packets),
    "lightbar": (0x7000, lightbar_packets),
}


def ite_status(name):
    dev = Ite(ITE_DEVICES[name][0])
    return {"present": dev.present, "writable": dev.writable}


def ite_apply(name, cfg):
    product, packets = ITE_DEVICES[name]
    dev = Ite(product)
    if not dev.present:
        return "não encontrado"
    if not dev.writable:
        return "sem permissão (instale a regra udev, veja o README)"
    try:
        dev.write(packets(cfg))
    except OSError as e:
        return str(e)
    return ""


# ---------------------------------------------------------------- mouse (solaar)

def mouse_battery():
    for path in sorted(glob.glob("/sys/class/power_supply/hidpp_battery_*")):
        if read(os.path.join(path, "model_name")):
            return path
    return None


def mouse_name():
    path = mouse_battery()
    return read(os.path.join(path, "model_name")) if path else None


def mouse_online():
    # A wireless mouse that went to sleep stays listed but drops its link, and
    # comes back with the light on its own profile again.
    path = mouse_battery()
    return bool(path) and read(os.path.join(path, "online"), "1") != "0"


def solaar_device(name):
    # solaar matches a device by any word of its name; the model code is the safest.
    match = re.search(r"\b([A-Z]+\d+\w*)\b", name)
    return match.group(1) if match else name


def mouse_status():
    name = mouse_name()
    path = mouse_battery()
    # The kernel numbers the battery node anew on every connection (cable,
    # receiver, replug), so a new "link" means the mouse lost its light state.
    return {"present": name is not None, "online": mouse_online(), "name": name or "",
            "link": os.path.basename(path) if path else "", "solaar": shutil.which("solaar") is not None}


def solaar_open(device):
    """The mouse as a solaar device object, or None while it isn't answering."""
    from solaar import cli
    receivers = list(cli._receivers_and_devices())
    if not receivers:
        return None
    for dev in cli._find_device(receivers, device.lower()):
        if dev.ping():
            return dev
    return None


def solaar_write(device, effect):
    """Write `effect` to every RGB zone through solaar's library.

    `solaar config` can't be used: since solaar 1.1.20 a zone write is skipped
    unless rgb_control is on in the same process, and the command line never
    loads it, so it saves the color and sends nothing to the mouse."""
    try:
        from logitech_receiver import hidpp20
    except ImportError:
        return "solaar não está instalado"
    # A wireless mouse that just woke up is sometimes "not online" for a moment.
    dev = None
    for attempt in range(3):
        dev = solaar_open(device)
        if dev:
            break
        time.sleep(0.5)
    if not dev:
        return "mouse não respondeu"
    settings = {s.name: s for s in dev.settings}
    control = settings.get("rgb_control")
    zones = sorted(name for name in settings if name.startswith("rgb_zone_"))
    if control is None or not zones:
        return "o mouse não tem RGB pelo solaar"
    errors = []
    if control.write(True) is None:
        errors.append("rgb_control falhou")
    for zone in zones:
        if settings[zone].write(hidpp20.LEDEffectSetting(**effect)) is None:
            errors.append(zone + " falhou")
    return "; ".join(errors)


def mouse_apply(cfg):
    name = mouse_name()
    if not name:
        return "não encontrado"
    r, g, b = rgb(cfg["color"])
    color = (r << 16) | (g << 8) | b
    level = clamp(cfg["brightness"], 0, 100)
    period = 1000 + (10 - clamp(cfg["speed"], 1, 10)) * 900
    if not cfg["on"] or level <= 0:
        effect = {"ID": 0}
    elif cfg["effect"] == "breathe":
        effect = {"ID": 10, "color": color, "period": period, "form": 0, "intensity": level}
    elif cfg["effect"] == "cycle":
        effect = {"ID": 3, "period": period, "intensity": level}
    else:
        # Static has no intensity, so dim the color itself.
        sr, sg, sb = (round(c * level / 100) for c in (r, g, b))
        effect = {"ID": 1, "color": (sr << 16) | (sg << 8) | sb, "ramp": 0}
    return solaar_write(solaar_device(name), effect)


# ---------------------------------------------------------------- Aula F75 (2.4G)

AULA_IDS = (0x3554, 0xFA09)
# LED indexes of the per-key frame. The F75 uses 0-89 (OpenRGB's F75 keymap);
# sending the gaps too keeps one color group, 7 reports per frame.
AULA_KEYS = list(range(90))
AULA_KEEPALIVE = 0.5  # seconds between frames of an unchanging color
AULA_FPS = 15         # frames per second of the animated effects
AULA_GAP = 0.005      # seconds between the reports of one frame


def aula_node():
    """The receiver's vendor interface (usage page 0xff02), not the keyboard one."""
    for node in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent = read(os.path.join(node, "device", "uevent"))
        m = re.search(r"HID_ID=\w+:0*([0-9A-Fa-f]+):0*([0-9A-Fa-f]+)", uevent)
        if not m or (int(m.group(1), 16), int(m.group(2), 16)) != AULA_IDS:
            continue
        try:
            with open(os.path.join(node, "device", "report_descriptor"), "rb") as f:
                if f.read(3) == b"\x06\x02\xff":
                    return "/dev/" + os.path.basename(node)
        except OSError:
            pass
    return None


def aula_packets(r, g, b):
    """One frame painting every key r,g,b: 20-byte reports 0x13 0x88, sum checksum."""
    payload = [r, g, b, len(AULA_KEYS)] + AULA_KEYS
    chunks = [payload[i:i + 14] for i in range(0, len(payload), 14)]
    packets = []
    for i, chunk in enumerate(chunks):
        p = [0x13, 0x88, len(chunks), i, 0x10 + len(chunk)] + chunk + [0] * (14 - len(chunk))
        p.append(sum(p) & 0xFF)
        packets.append(bytes(p))
    return packets


def aula_color(cfg, now):
    level = clamp(cfg["brightness"], 0, 100) / 100
    if not cfg["on"] or level <= 0:
        return 0, 0, 0
    period = 1.0 + (10 - clamp(cfg["speed"], 1, 10)) * 0.9
    if cfg["effect"] == "cycle":
        r, g, b = (round(c * 255) for c in colorsys.hsv_to_rgb((now / (period * 4)) % 1, 1, 1))
    else:
        r, g, b = rgb(cfg["color"])
        if cfg["effect"] == "breathe":
            level *= (1 - math.cos(2 * math.pi * now / period)) / 2
    return tuple(round(c * level) for c in (r, g, b))


def aula_status():
    node = aula_node()
    return {"present": node is not None, "writable": node is not None and os.access(node, os.W_OK)}


def aula_apply(cfg):
    # The daemon picks the new state up from the config file.
    st = aula_status()
    if not st["present"]:
        return "não encontrado"
    if not st["writable"]:
        return "sem permissão (instale a regra udev, veja o README)"
    return ""


def aula_daemon():
    """Stream the saved state to the Aula until the parent (the shell) goes away.

    One bar widget runs per monitor and each starts a daemon; a lock keeps
    only one of them streaming, the others wait to take over."""
    parent = os.getppid()
    os.makedirs(STATE_DIR, exist_ok=True)
    lock = open(os.path.join(STATE_DIR, "aula.lock"), "w")
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if os.getppid() != parent:
                return 0
            time.sleep(2)
    fd = None
    mtime = None
    off = None
    cfg = None
    sent, sent_at = None, 0.0
    while os.getppid() == parent:
        try:
            current = os.stat(CONFIG_FILE).st_mtime
        except OSError:
            current = 0
        if current != mtime or forced_off() != off or cfg is None:
            mtime, off = current, forced_off()
            cfg = effective(load_config()["aula"])
            sent = None
        if fd is None:
            node = aula_node()
            try:
                fd = os.open(node, os.O_WRONLY) if node else None
            except OSError:
                fd = None
            if fd is None:
                time.sleep(2)
                continue
            sent = None
        now = time.time()
        color = aula_color(cfg, now)
        if color != sent or now - sent_at >= AULA_KEEPALIVE:
            try:
                for packet in aula_packets(*color):
                    os.write(fd, packet)
                    time.sleep(AULA_GAP)
            except OSError:
                # Receiver unplugged or suspended: find it again.
                os.close(fd)
                fd = None
                continue
            sent, sent_at = color, now
        animated = cfg["on"] and cfg["brightness"] > 0 and cfg["effect"] != "static"
        # Count the time spent sending, so the effects keep their frame rate.
        time.sleep(max(0.0, (1 / AULA_FPS if animated else 0.1) - (time.time() - now)))
    return 0


# ---------------------------------------------------------------- commands

APPLY = {
    "keyboard": lambda cfg: ite_apply("keyboard", cfg),
    "lightbar": lambda cfg: ite_apply("lightbar", cfg),
    "mouse": mouse_apply,
    "aula": aula_apply,
}


def status():
    return {
        "devices": {
            "keyboard": ite_status("keyboard"),
            "lightbar": ite_status("lightbar"),
            "mouse": mouse_status(),
            "aula": aula_status(),
        },
        "config": load_config(),
        "effects": EFFECTS,
        "forcedOff": forced_off(),
    }


def sanitize(changes):
    clean = {}
    if "on" in changes:
        clean["on"] = bool(changes["on"])
    if "color" in changes and re.fullmatch(r"#[0-9a-fA-F]{6}", str(changes["color"])):
        clean["color"] = changes["color"].lower()
    if "brightness" in changes:
        clean["brightness"] = clamp(changes["brightness"], 0, 100)
    if "speed" in changes:
        clean["speed"] = clamp(changes["speed"], 1, 10)
    if "effect" in changes:
        clean["effect"] = str(changes["effect"])
    if "theme" in changes:
        clean["theme"] = bool(changes["theme"])
    return clean


def set_devices(names, changes_json):
    try:
        changes = sanitize(json.loads(changes_json))
    except ValueError:
        return {"ok": False, "error": "JSON inválido"}
    present = status()["devices"]
    errors = {}
    with Lock():
        config = load_config()
        for name in names:
            cfg = {**config[name], **changes}
            if cfg["effect"] not in EFFECTS[name]:
                cfg["effect"] = "static"
            config[name] = cfg
            if present[name]["present"]:
                error = APPLY[name](effective(cfg))
                if error:
                    errors[name] = error
        save_json(CONFIG_FILE, config)
    return {"ok": not errors, "errors": errors}


def apply_saved():
    present = status()["devices"]
    errors = {}
    with Lock():
        config = load_config()
        for name, fn in APPLY.items():
            # An offline mouse gets its state back when it reconnects.
            if present[name]["present"] and present[name].get("online", True):
                error = fn(effective(config[name]))
                if error:
                    errors[name] = error
    return {"ok": not errors, "errors": errors}


def main(argv):
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, args = argv[0], argv[1:]
    if cmd == "status":
        result = status()
    elif cmd == "set" and len(args) == 2 and all(n in DEFAULTS for n in args[0].split(",")):
        result = set_devices(args[0].split(","), args[1])
    elif cmd == "set-all" and len(args) == 1:
        present = status()["devices"]
        result = set_devices([n for n in DEFAULTS if present[n]["present"]], args[0])
    elif cmd == "apply":
        result = apply_saved()
    elif cmd in ("force-off", "release"):
        if cmd == "force-off":
            os.makedirs(STATE_DIR, exist_ok=True)
            open(FORCED_OFF_FILE, "w").close()
        elif forced_off():
            os.remove(FORCED_OFF_FILE)
        result = apply_saved()
    elif cmd == "aula-daemon":
        return aula_daemon()
    else:
        print(__doc__, file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
