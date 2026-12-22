# Disney Infinity base on the Reachy Mini

A Disney Infinity base (PDP/Logic3, USB `0e6f:0129`) plugged into a USB hub on the Reachy Mini Wireless.

- **No driver needed.** The kernel's `usbhid` binds it and it appears as `/dev/hidrawN`.
- **Permission:** hidraw nodes are root-only by default. `99-libremote-infinity-base.rules` gives group `plugdev`
  read/write (the robot's `pollen` user is in it). Install:
  `sudo install -m 644 99-libremote-infinity-base.rules /etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=hidraw --action=add`
- **Tool:** `infinity_base.py`, Python standard library only.

```
python3 infinity_base.py color left red
python3 infinity_base.py fade all 00ffcc
python3 infinity_base.py flash center yellow
python3 infinity_base.py off
python3 infinity_base.py demo
python3 infinity_base.py tags        # which pad, slot and UID for each tag on the base
```

The base answers each command with a packet starting `aa`, echoing the sequence number (checked on the robot, 2026-12-15).

## The watcher: `base_watch.py`

Keeps the base dimly lit and reacts to tags. Every change is a fade.

| What happens | What the base does |
|---|---|
| Nothing | All pads glow dim teal |
| A known tag is placed | Its pad goes full blue, a blue chase runs, then the pad turns green |
| A never-seen tag is placed | All pads swell gold, a faster gold chase runs, then the pad turns green |
| A tag is removed | Its pad goes red, a red chase runs the other way, then the pads settle |
| A phone or random-ID card is placed | Its pad glows soft violet; nothing is logged |

A pad stays green while its tag is on it, and only turns green once `act()` has succeeded. For now `act()` logs to SQLite
(`~/libremote/data/tags.db`): `tags` has one row per tag (`uid` is the primary key), `reads` has one row per placement with
`placed_at` and `removed_at` (UTC). Put new behaviour in `act()`. Each intent is also a JSON line on stdout.

Two things the hardware does that the watcher allows for:

- Phones make up a new ID (`08xxxxxx`) for every read, so they cannot be used as a tag. Use NFC stickers or cards with a
  fixed ID.
- The base loses sight of a resting tag for about 0.7 s now and then, so a tag counts as removed only after 1.2 s.

Install on the robot, after the udev rule and with the files in `/home/pollen/libremote`:

```
sudo install -m 644 libremote-base.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now libremote-base
journalctl -u libremote-base -f -o cat     # watch the intents
python3 base_watch.py --history            # print the log
```

Only one program can use the base at a time: stop the service before using `infinity_base.py`.
Tests need no hardware: `python3 -m unittest test_base_watch`.
