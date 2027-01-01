# ESP USB Claude Status

**A small USB light that shows what Claude Code is doing.**

<p align="center"><img src="photos/status-light.webp" width="420" alt="Status light glowing green on a laptop"></p>

- Green: Claude is working
- Orange: Claude is waiting for you
- Blue: finished
- Magenta: a script started by Claude is still running
- Red: error, or the PC program is not running
- Off: the Claude window is in front and you are at the keyboard. A question in a session you don't have open still shows orange.

With several sessions the most urgent one wins: error, waiting, working, script, finished. If one session is waiting for you while others carry on, orange alternates with their colour: green, magenta or blue.

A session started by another Claude session reports back to that one, so a question at its end counts as finished. A permission prompt there still shows orange. An offer to archive a finished session is not a question either.

Only status and time are stored, nothing of your conversations.

## Hardware

Seeed Studio XIAO ESP32S3 · 5 mm RGB LED, common cathode · resistors 220 Ω and 2× 100 Ω · 3D-printed case

The LED sits in four pins in a row: D10 red (220 Ω) · D9 cathode · D8 green (100 Ω) · D7 blue (100 Ω)

## Build

Windows only, needs Python.

1. Print the parts in [`case`](case) and wire the LED to the board.
2. Flash with [PlatformIO](https://platformio.org): `pio run -d firmware -t upload`
3. Install the serial library: `pip install pyserial`
4. Add the hooks to Claude Code: `python pc/hooks_einrichten.py`
5. Start with Windows: `.\pc\autostart.ps1`

## License

Code: [GPL-3.0](LICENSE). Case and photo: [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).

A hobby project, not affiliated with Anthropic.
