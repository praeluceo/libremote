#!/usr/bin/env python3
"""Watch a Disney Infinity base: ambient light, tag intents, and a tag log. Python standard library only.

  idle            every pad glows dim teal
  known tag       its pad goes full blue, a blue chase runs round the base, then the pad turns green
  never-seen tag  all pads swell gold, a faster gold chase runs, then the pad turns green
  tag removed     its pad goes red, a red chase runs the other way, then everything settles
  phone or card    its pad glows soft violet; nothing is logged, because its ID is random on every read

A pad stays green while its tag is on it. The pad turns green only after act() has succeeded.
Each change is an intent: one JSON line on stdout, and a call to act(). Extend act() to do more than log.

  base_watch.py            run the watcher
  base_watch.py --history  print the tag log
"""
import argparse, collections, concurrent.futures, datetime, json, os, select, signal, sqlite3, sys, time
from contextlib import closing

from infinity_base import Base, find_device

DB = os.environ.get("LIBREMOTE_DB", os.path.expanduser("~/libremote/data/tags.db"))
TEAL, BLUE, GOLD = (0, 70, 60), (0, 0, 255), (255, 170, 0)  # perceptual values; gamma is applied on output
GREEN, RED = (0, 255, 0), (255, 0, 0)
VIOLET = (110, 0, 150)
GAMMA = 2.2
GONE_AFTER = 1.2  # seconds; the base loses sight of a resting tag for about 0.7 s now and then
MAX_QUEUE = 3     # more waiting effects than this are skipped, so the lights never lag far behind
RING = [2, 1, 3]  # left, centre, right: the forward direction of a chase
NAMES = {1: "center", 2: "left", 3: "right"}
FRAME = 0.025     # seconds per frame while something is fading
RESCAN = 2.0      # idle safety scan, in case a tag report was missed

SCHEMA = """
CREATE TABLE IF NOT EXISTS tags (uid TEXT PRIMARY KEY, first_seen TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reads (id INTEGER PRIMARY KEY, uid TEXT NOT NULL REFERENCES tags(uid),
    pad TEXT NOT NULL, placed_at TEXT NOT NULL, removed_at TEXT);
CREATE INDEX IF NOT EXISTS reads_uid ON reads(uid);
"""


def is_random(uid):
    """Phones and some cards make up a new 4-byte ID, starting 08, for each read (ISO 14443-3)."""
    return uid.startswith("08") and uid.endswith("000000")


def connect():
    db = sqlite3.connect(DB, timeout=10)
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db():
    os.makedirs(os.path.dirname(os.path.abspath(DB)), exist_ok=True)
    with closing(connect()) as db:
        db.executescript(SCHEMA)


def is_known(uid):
    with closing(connect()) as db:
        return db.execute("SELECT 1 FROM tags WHERE uid = ?", (uid,)).fetchone() is not None


def open_reads():
    """Tags the log says are still on the base, as {(pad number, uid)}."""
    pads = {name: number for number, name in NAMES.items()}
    with closing(connect()) as db:
        return {(pads[p], u) for p, u in db.execute("SELECT pad, uid FROM reads WHERE removed_at IS NULL")}


def act(intent):
    """Act on an intent. Runs in a worker thread, so it may be slow: the chase keeps running until it returns."""
    uid, pad, at = intent["uid"], intent["pad"], intent["at"]
    with closing(connect()) as db, db:
        if intent["intent"] == "tag_placed":
            db.execute("INSERT INTO tags VALUES (?, ?) ON CONFLICT(uid) DO NOTHING", (uid, at))
            db.execute("INSERT INTO reads (uid, pad, placed_at) VALUES (?, ?, ?)", (uid, pad, at))
        else:
            db.execute("UPDATE reads SET removed_at = ? WHERE uid = ? AND pad = ? AND removed_at IS NULL",
                       (at, uid, pad))


class Link(Base):
    """Base with acknowledged requests that never loses an unsolicited tag report."""

    def __init__(self, dev):
        super().__init__(dev)
        self.changed = True
        self.misses = 0

    def read(self, timeout):
        if not select.select([self.fd], [], [], max(0, timeout))[0]:
            return None
        packet = os.read(self.fd, 32)
        if packet[:1] == b"\xab":
            self.changed = True
        return packet

    def request(self, cmd, payload=b"", timeout=0.5):
        self.write(cmd, payload)
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            p = self.read(left)
            if p and p[0] == 0xAA and p[2] == self.seq:
                self.misses = 0
                return p[3:p[1] + 2]
        self.misses += 1
        if self.misses >= 10:
            raise OSError("the base stopped answering")
        return None

    def scan(self):
        """Return {(pad, uid)} on the base now, or None if it could not be read reliably."""
        self.changed = False
        listing = self.request(0xA1)
        if listing is None:
            return None
        found = set()
        for b in listing[0::2]:
            if b >> 4 in NAMES:
                r = self.request(0xB4, bytes([b & 0x0F]))
                if not r or r[0] != 0:
                    return None  # tag still settling or just lifted; scan again
                found.add((b >> 4, r[1:8].hex()))
        return found


class Lights:
    """Per-pad fades. Nothing sets a colour directly, so every change is gradual."""

    def __init__(self, link):
        self.link = link
        self.now = {p: (0.0, 0.0, 0.0) for p in RING}
        self.fades, self.sent, self.target = {}, {}, {}

    def fade(self, pad, colour, seconds):
        self.target[pad] = colour
        self.fades[pad] = (self.now[pad], colour, time.monotonic(), seconds)

    def frame(self):
        for pad, (start, end, t0, seconds) in list(self.fades.items()):
            t = min(1.0, (time.monotonic() - t0) / seconds)
            k = t * t * (3 - 2 * t)
            self.now[pad] = tuple(a + (b - a) * k for a, b in zip(start, end))
            out = bytes(round(255 * (c / 255) ** GAMMA) for c in self.now[pad])
            if out != self.sent.get(pad):
                if self.link.request(0x90, bytes([pad]) + out) is None:
                    continue  # not acknowledged: send again next frame
                self.sent[pad] = out
            if t >= 1:
                del self.fades[pad]


class Watcher:
    def __init__(self, link):
        self.link, self.lights = link, Lights(link)
        self.present = open_reads()   # so a restart does not log tags that never moved
        self.green = {p for p, _ in self.present}
        self.guests = {}              # pad -> when a phone or random-ID card was last read there
        self.missing = {}             # (pad, uid) -> when it was first missing
        self.queue, self.effect, self.wake = collections.deque(), None, 0.0
        self.next_scan = 0.0
        self.pool = concurrent.futures.ThreadPoolExecutor(1)  # one worker keeps the log in order
        self.running = True

    def rest(self, pad):
        return GREEN if pad in self.green else VIOLET if pad in self.guests else TEAL

    def intent(self, kind, pad, uid):
        at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")
        intent = {"intent": kind, "uid": uid, "pad": NAMES[pad], "at": at}
        if kind == "tag_placed":
            intent["new"] = not is_known(uid)
        print(json.dumps(intent), flush=True)
        job = self.pool.submit(act, intent)
        self.queue.append((kind, pad, intent.get("new"), job))

    def next_effect(self):
        if len(self.queue) > MAX_QUEUE:
            skipped = list(self.queue)
            self.queue.clear()
            return self.catch_up(skipped)
        kind, pad, new, job = self.queue.popleft()
        return self.placed(pad, new, job) if kind == "tag_placed" else self.removed(pad, job)

    def check_guests(self, pads, now):
        for pad in pads:
            if pad not in self.guests:
                print(json.dumps({"intent": "device_placed", "pad": NAMES[pad]}), flush=True)
            self.guests[pad] = now
        for pad, seen in list(self.guests.items()):
            if now - seen >= GONE_AFTER:
                del self.guests[pad]
                print(json.dumps({"intent": "device_removed", "pad": NAMES[pad]}), flush=True)

    def check_tags(self):
        now = time.monotonic()
        found = self.link.scan()
        self.next_scan = now + RESCAN
        if found is None:
            self.next_scan = now + 0.1
            return
        self.check_guests({p for p, uid in found if is_random(uid)}, now)
        found = {k for k in found if not is_random(k[1])}
        for key in sorted(found - self.present):
            self.present.add(key)
            self.intent("tag_placed", *key)
        self.missing = {k: self.missing.get(k, now) for k in self.present - found}
        for key, since in list(self.missing.items()):
            moved = any(uid == key[1] for _, uid in found)
            if moved or now - since >= GONE_AFTER:
                del self.missing[key]
                self.present.discard(key)
                self.intent("tag_removed", *key)
        if self.missing or self.guests:
            self.next_scan = now + 0.2

    # Effects are generators that start fades and yield how long to wait.
    def chase(self, pad, colour, step, laps, job, direction):
        ring = RING[::direction]
        start = ring.index(pad)
        lap = 0
        while lap < laps or not job.done():
            for i in (1, 2, 3):
                p = ring[(start + i) % 3]
                if p != pad:          # the tag's own pad holds steady
                    self.lights.fade(p, colour, step)
                yield step
                if p != pad:
                    self.lights.fade(p, self.rest(p), step * 1.8)
            lap += 1

    def succeeded(self, job):
        if job.exception():
            print(f"acting on the tag failed: {job.exception()!r}", file=sys.stderr, flush=True)
        return job.exception() is None

    def catch_up(self, skipped):
        """Too much happened at once: finish the actions and go straight to the final colours."""
        for kind, pad, _, job in skipped:
            while not job.done():
                yield 0.1
            if self.succeeded(job) and kind == "tag_placed":
                self.green.add(pad)
        self.green &= {p for p, _ in self.present}
        yield 0

    def placed(self, pad, new, job):
        colour = GOLD if new else BLUE
        if new:
            for p in RING:
                self.lights.fade(p, GOLD, 0.5)
            yield 0.6
            for p in RING:
                if p != pad:
                    self.lights.fade(p, self.rest(p), 0.5)
            yield 0.5
        else:
            self.lights.fade(pad, BLUE, 0.4)
            yield 0.4
        yield from self.chase(pad, colour, 0.13 if new else 0.2, 3 if new else 2, job, 1)
        if self.succeeded(job) and any(p == pad for p, _ in self.present):
            self.green.add(pad)
        self.lights.fade(pad, self.rest(pad), 0.6)
        yield 0.8

    def removed(self, pad, job):
        self.lights.fade(pad, RED, 0.4)
        yield 0.4
        yield from self.chase(pad, RED, 0.2, 2, job, -1)
        self.succeeded(job)
        if not any(p == pad for p, _ in self.present):
            self.green.discard(pad)
        for p in RING:
            self.lights.fade(p, self.rest(p), 0.9)
        yield 0.9

    def step(self):
        """One pass: read the base, advance the effect, draw a frame."""
        now = time.monotonic()
        busy = bool(self.effect or self.queue or self.lights.fades)
        if self.link.changed or now >= self.next_scan and (not busy or self.missing or self.guests):
            self.check_tags()
        if not self.effect and self.queue:
            self.effect, self.wake = self.next_effect(), 0.0
        if self.effect and time.monotonic() >= self.wake:
            try:
                self.wake = time.monotonic() + next(self.effect)
            except StopIteration:
                self.effect = None
        if not self.effect and not self.queue:
            for p in RING:            # settle any pad whose resting colour has changed
                if self.lights.target.get(p) != self.rest(p):
                    self.lights.fade(p, self.rest(p), 0.9)
        self.lights.frame()
        busy = bool(self.effect or self.queue or self.lights.fades)
        wait = FRAME - (time.monotonic() - now) if busy else self.next_scan - time.monotonic()
        self.link.read(min(wait, 0.25))

    def run(self):
        for p in RING:
            self.lights.fade(p, self.rest(p), 1.5)
        while self.running:
            self.step()
        for p in RING:
            self.lights.fade(p, (0, 0, 0), 0.6)
        while self.lights.fades:
            self.lights.frame()
            time.sleep(FRAME)
        self.pool.shutdown()


def history():
    with closing(connect()) as db:
        for row in db.execute("SELECT placed_at, coalesce(removed_at, 'still on the base'), pad, uid FROM reads ORDER BY id"):
            print("  ".join(row))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--history", action="store_true", help="print the tag log and exit")
    args = ap.parse_args()
    init_db()
    if args.history:
        return history()
    link = Link(find_device())
    link.activate()
    time.sleep(1.5)  # the base needs a moment after activation to detect every tag
    watcher = Watcher(link)
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: setattr(watcher, "running", False))
    watcher.run()


if __name__ == "__main__":
    main()
