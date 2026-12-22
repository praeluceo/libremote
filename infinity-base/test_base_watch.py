"""Run: python3 -m unittest test_base_watch (no hardware needed)."""
import os, sqlite3, tempfile, time, unittest
import base_watch as bw


class FakeLink:
    def __init__(self):
        self.on, self.changed, self.sent = set(), True, []

    def scan(self):
        self.changed = False
        return set(self.on)

    def read(self, timeout):
        time.sleep(max(0, min(timeout, 0.01)))

    def request(self, cmd, payload):
        self.sent.append((payload[0], tuple(payload[1:])))
        return b""


def dominant(rgb):
    r, g, b = rgb
    return "red" if r > 200 and g < 60 else "gold" if r > 200 else "blue" if b > 200 else "green" if g > 200 else None


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        bw.DB = os.path.join(self.dir.name, "t.db")
        bw.init_db()
        self.link = FakeLink()
        self.w = bw.Watcher(self.link)

    def tearDown(self):
        self.w.pool.shutdown()
        self.dir.cleanup()

    def settle(self, *on):
        self.link.on, self.link.changed, self.link.sent = set(on), True, []
        self.w.step()
        end = time.monotonic() + 15
        while self.w.effect or self.w.queue or self.w.lights.fades or self.w.missing:
            self.assertLess(time.monotonic(), end, "never settled")
            self.w.step()
        peaks = []
        for pad, rgb in self.link.sent:
            c = dominant(rgb)
            if c and (not peaks or peaks[-1] != (pad, c)):
                peaks.append((pad, c))
        return peaks

    def rows(self, sql):
        with bw.closing(sqlite3.connect(bw.DB)) as db:
            return db.execute(sql).fetchall()

    def test_new_known_removed(self):
        a = (1, "aa")
        seen = self.settle(a)
        self.assertIn((1, "gold"), seen)
        self.assertEqual(seen[-1], (1, "green"))
        removed = self.settle()
        self.assertEqual([p for p, c in removed if c == "red"][:3], [1, 2, 3])   # reverse of the ring
        self.assertEqual(self.w.lights.now[1], bw.TEAL)
        known = self.settle(a)
        self.assertEqual([p for p, c in known if c == "blue"][:3], [1, 3, 2])    # forward
        self.assertNotIn("gold", [c for _, c in known])
        self.assertEqual(self.rows("SELECT count(*) FROM tags"), [(1,)])
        self.assertEqual(self.rows("SELECT count(*), count(removed_at) FROM reads"), [(2, 1)])

    def test_fades_are_gradual(self):
        self.settle((2, "bb"))
        last = {}
        for pad, rgb in self.link.sent:
            if pad in last:
                self.assertLess(max(abs(x - y) for x, y in zip(rgb, last[pad])), 130)
            last[pad] = rgb

    def test_restart_does_not_log_again(self):
        self.settle((3, "cc"))
        self.w.pool.shutdown()
        self.w = bw.Watcher(self.link)
        self.settle((3, "cc"))
        self.assertEqual(self.rows("SELECT count(*) FROM reads"), [(1,)])

    def run_for(self, seconds, each=lambda t: None):
        t0 = time.monotonic()
        while (t := time.monotonic() - t0) < seconds:
            each(t)
            self.w.step()

    def test_brief_dropout_is_not_a_removal(self):
        a = (1, "aa")
        self.settle(a)
        self.link.sent = []
        def each(t):
            on = set() if 0.2 < t < 0.95 else {a}
            if on != self.link.on:
                self.link.on, self.link.changed = on, True
        self.run_for(2, each)
        self.assertEqual(self.link.sent, [])
        self.assertEqual(self.rows("SELECT count(*), count(removed_at) FROM reads"), [(1, 0)])

    def test_phone_is_calm_and_not_logged(self):
        self.settle()
        self.link.sent = []
        def each(t):
            n = int(t / 0.35)
            on = {(p, f"08{n:06x}000000") for p in (1, 3)} if n % 2 == 0 else set()
            if on != self.link.on:
                self.link.on, self.link.changed = on, True
        self.run_for(4, each)
        self.assertEqual({c for _, rgb in self.link.sent if (c := dominant(rgb))}, set())
        self.assertEqual([self.w.lights.now[p] for p in (1, 2, 3)], [bw.VIOLET, bw.TEAL, bw.VIOLET])
        self.settle()
        self.run_for(2.5)
        self.assertEqual(set(self.w.lights.now.values()), {bw.TEAL})
        self.assertEqual(self.rows("SELECT count(*) FROM tags"), [(0,)])

    def test_flood_catches_up_quickly(self):
        self.settle(*[(p, f"{p}{i}") for p in (1, 2, 3) for i in range(5)])
        t = time.monotonic()
        self.settle()
        self.assertLess(time.monotonic() - t, 6)
        self.assertEqual(set(self.w.lights.now.values()), {bw.TEAL})
        self.assertEqual(self.rows("SELECT count(*), count(removed_at) FROM reads"), [(15, 15)])

    def test_failed_action_is_not_green(self):
        real, bw.act = bw.act, lambda intent: 1 / 0
        try:
            self.assertNotIn("green", [c for _, c in self.settle((1, "dd"))])
        finally:
            bw.act = real


if __name__ == "__main__":
    unittest.main()
