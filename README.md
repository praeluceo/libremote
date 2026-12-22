# libremote

An open-source remote, audiobook shelf and emote box for the [Reachy Mini](https://huggingface.co/docs/reachy_mini/index)
(wireless version) from Pollen Robotics and Hugging Face.

The name: **libre** (open source, and a library of books), **remote** (interactive control), and **emote** (the Reachy is
an expressive robot).

## Status

Early. So far:

- A network inventory of a Reachy Mini Wireless running daemon 1.16.0 (REST API on port 8000).
- Planned: driving a Disney Infinity base (USB HID) plugged into the robot as a light-up "shelf", a remote for emotes
  and photos, and a local, self-hosted conversation stack.

## Follow along

`docs/conversations.md` records the prompts this project is built from, in order. Fork it to adapt it to your own robot.

## A word on safety

The Reachy Mini's REST API on port 8000 has no login: anyone on your LAN can move the motors, run apps and update the
software. Keep it off the open internet.

## License

MIT. See [LICENSE](LICENSE).

## Building for the robot

Do not build on the robot: its disk is small (14 GB). Build elsewhere for Linux aarch64 and copy the finished files over.
If you must install Python packages on it, use `uv pip install --no-cache`.

The robot is a Raspberry Pi CM4 (4 GB RAM) with no AI accelerator, but its app environment may contain about 3.4 GB of
NVIDIA libraries that came with the default PyTorch build. Replacing torch, torchvision and torchaudio with the same
versions from `https://download.pytorch.org/whl/cpu` and uninstalling `nvidia-*`, `cuda-*` and `triton` gets that back.
