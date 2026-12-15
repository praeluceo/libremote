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
