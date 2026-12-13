# K40 Laser Web UI

A browser-based controller for K40 laser cutters with the stock **M2 Nano** controller board.
Open an SVG, drag it into place on a picture of the bed (or center it on the laser head), and run it.

It sits on top of [K40 Whisperer](https://www.scorchworks.com/K40whisperer/k40whisperer.html) by Scorch:
the code that turns your design into laser commands and talks to the board over USB is K40 Whisperer's own,
unchanged. Only the interface is new. Inkscape is not needed: your browser reads the SVG.

> **Safety.** This software fires a laser. Never leave a running job unattended, keep the lid closed,
> run air assist and fume extraction, and test new settings at low power on scrap first.
> The **STOP** button is always visible, but know where your machine's hardware stop is.

Tested on macOS with a stock K40. The Windows and Linux steps below follow K40 Whisperer's own setup notes
but haven't been tried with this project yet.

## What you need

- A K40 with the M2 Nano board (USB ID `1a86:5512`)
- [uv](https://docs.astral.sh/uv/getting-started/installation/), the Python project manager.
  It installs a suitable Python for you, so you don't need one already.
- A modern browser (Chrome, Edge, Firefox or Safari)
- The libusb USB driver for your OS:

| OS | How |
|---|---|
| **Windows** | Run [Zadig](https://zadig.akeo.ie/), pick the laser's USB device (`1A86 5512`), and install the **libusb-win32** driver. |
| **macOS** | `brew install libusb` (with [Homebrew](https://brew.sh)) |
| **Linux** | Install `libusb-1.0-0` from your package manager, then allow your user to access the laser (see below). |

<details>
<summary>Linux: USB permissions without sudo</summary>

```sh
sudo groupadd lasercutter
sudo usermod -a -G lasercutter "$USER"
echo 'SUBSYSTEM=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5512", ENV{DEVTYPE}=="usb_device", MODE="0664", GROUP="lasercutter"' \
  | sudo tee /etc/udev/rules.d/97-k40-laser.rules
```
Then log out and back in (or reboot) and re-plug the laser.
</details>

## Run

```sh
cd path/to/this/project
uv run laser_web/server.py
```

Then open **http://127.0.0.1:8040** in your browser. Stop the server with Ctrl+C. The command is the same on Windows, macOS and Linux.

The first run takes a little longer: uv sets up Python and the dependencies, and the server downloads
K40 Whisperer 0.71's source into `vendor/` (checked against a pinned SHA-256). If that download fails, for example
when you're offline, download [K40_Whisperer-0.71_src.zip](https://www.scorchworks.com/K40whisperer/K40_Whisperer-0.71_src.zip)
some other way and run `uv run laser_web/fetch_k40whisperer.py path/to/K40_Whisperer-0.71_src.zip`.

Only one program can use the laser at a time: close K40 Whisperer, MeerK40t, LightBurn and similar first.

## Run on a Raspberry Pi

A Raspberry Pi 3 or newer can sit next to the laser and serve the UI to your network, so any computer
on your Wi-Fi can open it.

1. On a Mac, put the SD card in and run `sh pi/write-card.sh`. It asks for your Wi-Fi name, password and
   country and which disk is the card, then downloads Raspberry Pi OS Lite (64-bit), writes it, and adds
   first-boot settings: hostname `k40`, user `pi` with your SSH key, and your Wi-Fi.
   A Pi 3 only sees **2.4 GHz** Wi-Fi.
2. Put the card in the Pi, plug in the laser and power it up. On first boot it joins your Wi-Fi, downloads this
   project from GitHub and installs it as a service that starts on every boot (about 10 minutes).
3. Open **http://k40.local:8040** from any computer on your network.

Already have a Pi running Raspberry Pi OS? Install over SSH instead:
`ssh pi@k40.local 'git clone https://github.com/raymond-devries/k40-laser-web k40 && sh k40/pi/install.sh'`

**Update from GitHub** in the UI pulls the latest `main` and restarts the server.
Logs: `ssh pi@k40.local journalctl -u k40-laser -f`.

> **Anyone on your network can run the laser** once the server is on the LAN: there is no login.
> Only do this on a network you trust.

## Using it

1. **Connect & home.** Connects over USB and moves the head to the home corner.
2. **Open an SVG** (or drag one onto the bed). Colors decide what happens, the same rules as K40 Whisperer:
   - **Red lines** (`#ff0000`): **cut**
   - **Blue lines** (`#0000ff`): **vector engrave**
   - **Anything else** (black fills, text, images): **raster engrave**
3. **Place it.** Drag it on the bed, type X/Y/width, use **Center on bed**, or:
   - **Center on laser head:** jog the head over the middle of your part (use the 0.1 and 0.5 mm steps
     for fine moves), then tick the box. The design's center follows the head. Handy for engraving discs and coasters.
4. **Set speeds and passes** for each operation. Power is set with the knob on the laser itself.
5. **Trace outline** runs the head around the design's box with the laser off, so you can check placement.
6. **Start job.** After the job (or a trace) the head returns to where it was parked, ready for the next part.

Set your machine's real working area under **Bed size** (stock K40: about 300 × 200 mm).
The server refuses any job or move outside it. After **Unlock** or **STOP**, press **Home** before moving again,
because the head's position is no longer known.

`examples/test_etch_25mm_disc.svg` is a small blue-line circle with "TEST" inside, good for a first low-power run.

## Development

```sh
uv run python -m unittest laser_web/test_engine.py   # builds jobs to EGV files without a laser
node laser_web/test_browser.mjs                      # SVG handling in headless Chrome (Node 22+, Chrome/Chromium)
```

| File | What it does |
|---|---|
| `laser_web/server.py` | Local web server (127.0.0.1 unless `HOST` is set) and JSON API |
| `pi/write-card.sh` | Write a Raspberry Pi SD card that sets itself up on first boot (macOS) |
| `pi/install.sh` | Install on a Raspberry Pi as a service that starts on boot |
| `laser_web/k40engine.py` | Loads K40 Whisperer's job code without its window; head position, bed limits, stop |
| `laser_web/static/index.html` | The whole browser UI: SVG parsing, bed view, controls |
| `laser_web/fetch_k40whisperer.py` | Pinned, checksum-verified download of K40 Whisperer's source (run automatically) |
| `pyproject.toml`, `uv.lock` | Dependencies, locked for uv |

## Credits and license

This project is licensed under the GNU General Public License v3.0 or later; see [LICENSE](LICENSE).
It runs K40 Whisperer's code, © Scorch, also GPL-3.0, which is downloaded on first run rather than included here.
