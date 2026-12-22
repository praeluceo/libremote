#!/usr/bin/env python3
"""Light the pads of a Disney Infinity base through Linux hidraw. Python standard library only.

Packets are 32 bytes: 0xFF, length, command, sequence, payload..., checksum (sum of the bytes before it, mod 256),
then zero padding. Commands: 0x80 activate, 0x90 set colour, 0x92 fade, 0x93 flash, 0xA1 list tags, 0xB4 read a tag's UID.
Replies start 0xAA (length, sequence, payload, checksum). Unsolicited 0xAB packets report a tag placed or removed.
Pads: 1 = centre, 2 = left, 3 = right, 0 = all three (sent as three commands).
"""
import argparse, fcntl, glob, os, select, sys, time

VID, PID = "0E6F", "0129"
PADS = {"all": 0, "center": 1, "centre": 1, "left": 2, "right": 3}
NAMED = {"off": "000000", "red": "ff0000", "green": "00ff00", "blue": "0000ff", "white": "ffffff",
         "yellow": "ffc000", "purple": "8000ff", "cyan": "00ffff", "orange": "ff4000", "pink": "ff40a0"}


def find_device():
    for path in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        with open(os.path.join(path, "device", "uevent")) as f:
            if f":0000{VID}:0000{PID}" in f.read().upper():
                return "/dev/" + os.path.basename(path)
    sys.exit("No Disney Infinity base (0e6f:0129) found.")


class Base:
    def __init__(self, dev):
        self.fd = os.open(dev, os.O_RDWR)
        try:  # two programs talking at once would take each other's replies
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("The base is in use (is libremote-base.service running?).")
        self.seq = 0

    def write(self, cmd, payload=b""):
        self.seq = (self.seq + 1) & 0xFF
        body = bytes([0xFF, len(payload) + 2, cmd, self.seq]) + bytes(payload)
        pkt = body + bytes([sum(body) & 0xFF])
        os.write(self.fd, pkt.ljust(32, b"\0"))

    def send(self, cmd, payload=b""):
        self.write(cmd, payload)
        time.sleep(0.02)

    def reply(self, seq, timeout=1.0):
        end = time.time() + timeout
        while time.time() < end:
            if select.select([self.fd], [], [], 0.1)[0]:
                p = os.read(self.fd, 32)
                if p[0] == 0xAA and p[2] == seq:
                    return p[3:p[1] + 2]
        return None

    def tags(self):
        """Return [(pad, index, uid_hex)] for every tag on the base."""
        time.sleep(1.5)  # after activation the base needs a moment to detect every tag
        self.send(0xA1)
        listing = self.reply(self.seq) or b""
        found = []
        # The listing is byte pairs: (pad << 4 | index, flags).
        for b in listing[0::2]:
            if b & 0xF0:
                pad, idx = b >> 4, b & 0x0F
                self.send(0xB4, bytes([idx]))
                r = self.reply(self.seq)
                uid = r[1:8].hex() if r and r[0] == 0 else None
                found.append((pad, idx, uid))
        return found

    def activate(self):
        self.send(0x80, b"(c) Disney 2013")

    def pads(self, pad):
        return [1, 2, 3] if pad == 0 else [pad]

    def color(self, pad, rgb):
        for p in self.pads(pad):
            self.send(0x90, bytes([p, *rgb]))

    def fade(self, pad, rgb, speed=0x10, count=1):
        for p in self.pads(pad):
            self.send(0x92, bytes([p, speed, count, *rgb]))

    def flash(self, pad, rgb, on=0x08, off=0x08, count=6):
        for p in self.pads(pad):
            self.send(0x93, bytes([p, on, off, count, *rgb]))


def rgb(text):
    h = NAMED.get(text.lower(), text.lstrip("#"))
    if len(h) != 6:
        raise argparse.ArgumentTypeError(f"colour must be a name or RRGGBB, got {text!r}")
    return bytes.fromhex(h)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["color", "fade", "flash", "off", "demo", "tags"])
    ap.add_argument("pad", nargs="?", default="all", choices=list(PADS))
    ap.add_argument("colour", nargs="?", default="white", type=rgb, help="name or RRGGBB")
    a = ap.parse_args()
    base = Base(find_device())
    base.activate()
    pad = PADS[a.pad]
    if a.action == "color":
        base.color(pad, a.colour)
    elif a.action == "fade":
        base.fade(pad, a.colour)
    elif a.action == "flash":
        base.flash(pad, a.colour)
    elif a.action == "off":
        base.color(pad, b"\0\0\0")
    elif a.action == "tags":
        names = {1: "center", 2: "left", 3: "right"}
        found = base.tags()
        for pad, idx, uid in found:
            print(f"{names.get(pad, pad)} pad, slot {idx}, UID {uid}")
        if not found:
            print("No tags on the base.")
    else:
        for c in ("red", "green", "blue"):
            for p in (2, 1, 3):
                base.color(p, rgb(c)); time.sleep(0.25)
        base.color(0, rgb("purple"))


if __name__ == "__main__":
    main()
