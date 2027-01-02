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

The light stores only status and time, nothing of your conversations.

## Hardware

Seeed Studio XIAO ESP32S3 · 5 mm RGB LED, common cathode · resistors 220 Ω and 2× 100 Ω · 3D-printed case

The LED sits in four pins in a row: D10 red (220 Ω) · D9 cathode · D8 green (100 Ω) · D7 blue (100 Ω)

## Display

A second firmware targets the LILYGO T-Dongle-S3 with its 160×80 display. It adds pages for sessions, context fill, today's tokens and the plan limits. It builds, but has not run on the device yet: `pio run -d firmware -e tdongle`

Until then the same pages run on the PC. `pythonw pc/anzeige.py` puts a circle in the notification area as the light, and a click on it shows the display. It draws with the firmware's font, so build that firmware once first.

- Plan limits come from `claude -p /usage`, so the Claude Code CLI has to be signed in
- A session can write a line to the display with the `display_note` MCP tool, an experiment
- The display on the PC records session names and notes in `state/`, which stays on your PC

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
