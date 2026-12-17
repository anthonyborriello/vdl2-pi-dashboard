# ✈ vdl2-pi-dashboard

A lightweight, real-time VDL2 monitoring station — Flask, SQLite, and Server-Sent Events (SSE), zero bloat.

![Python](https://img.shields.io/badge/Python-3.8+-blue)
![Flask](https://img.shields.io/badge/Flask-Web%20UI-green)
![SQLite](https://img.shields.io/badge/SQLite-WAL%20Mode-lightgrey)
![Platform](https://img.shields.io/badge/Platform-Raspberry%20Pi%20%2F%20Linux-red)
![License](https://img.shields.io/badge/License-MIT-yellow)

---

## What is this?

**vdl2-pi-dashboard** is a self-contained VDL Mode 2 logging and live web dashboard built around **`dumpvdl2`** and **`libacars`**.

No Docker. No Node.js. No external message brokers. Just Python, Flask, SQLite, and a browser.

- **`vdl2_dashboard.py`** — spawns and auto-restarts `dumpvdl2`, parses and summarizes decoded VDL2 frames, stores messages in daily SQLite databases (WAL mode), and pushes live events via SSE.
- **`templates/` & `static/`** — dark-themed live stream (`/`) and historical search UI (`/history`) with instant client-side filtering and one-click JSON export.

Tested on Raspberry Pi (Debian Trixie, 32-bit `armhf`), and works on any modern Linux system.

---

## Screenshots

<img width="1920" height="1080" alt="vdl2-pi" src="https://github.com/user-attachments/assets/66c0860d-c442-4ca5-84b6-1c925f77c72a" />

---

## Features

- **Live SSE dashboard (`/`)** — new messages appear instantaneously via Server-Sent Events with zero polling or page reloads.
- **Protocol filter toggles** — toggle `ACARS`, `CPDLC`, `ADS-C`, `CM`, `X.25`, `XID`, `NO TAG`, and `HAS MSG` on the fly.
- **Deep protocol summaries:**
  - **ACARS** — standard messages, flight plans, weather requests, `MIAM` (`acars` & `non_acars` payloads), `OHMA` (Boeing 737 MAX JSON telemetry), and `MEDIA` (`SA` Media Advisory).
  - **Reassembly badges** — automatic status tags (`FULL`, `PARTIAL`, `OOO`, `DUP`) across ACARS, MIAM, X.25, and COTP layers.
  - **CPDLC** — ATN-B1/B2 (including Protected Mode / `x227_apdu` / `x225_spdu`) and FANS-1/A messages with `[UL]` / `[DL]` direction and `#id->ref` tracking.
  - **ADS-C** — FANS-1/A (`B6`: position, speed/track/vertical rate, weather `WIND`, predicted route) and ATN-B2 (`adsc_v2`: wind/temperature, gross mass, and Extended Projected Profile `EPP`).
  - **CM (Context Management)** — ATN logon/contact messages extracting `Flight` ID and departure/destination airports.
  - **XID** — handoff initiation/responses (`[HO]`, `[HO RSP]`), destination airport (`DST`), aircraft coordinates, `autotune_freq`, alternate ground stations (`ALT_GS`), and `GSIF` beacons.
- **Ground Station & Aircraft enrichment:**
  - Resolves ground station hex IDs via `VDL2_Ground_Stations.txt` with color-coded **ARINC** (blue) and **SITA** (amber) badges.
  - Resolves aircraft registrations and ICAO type codes via `BaseStation.sqb` — even on non-ACARS frames (`CPDLC`, `ADS-C`, `CM`, `X.25`, `XID`).
  - Aircraft hex addresses link directly to ADS-B Exchange.
- **History & search (`/history`)** — browse and filter past messages by `SRC`, `DST`, `Reg`, `Flight`, `Text`, `Direction` (`Air → Air`, `Air → Ground`, `Ground → Air`, `Ground → Ground`), `Mode`, `Freq`, date range, and `Has message text`, with pagination.
- **Expandable detail panel** — click any row to inspect `MSG TEXT` and the full `dumpvdl2` `RAW JSON` with a one-click **`COPY JSON`** button (works over plain HTTP).
- **WAL mode SQLite** — daily partitioned databases (`vdl2_db/YYYY-MM/YYYY-MM-DD.db`) with batched/timed commits for SD card longevity and safe concurrent access.
- **Auto-restart** — automatically restarts `dumpvdl2` if the receiver process exits unexpectedly.

---

## Hardware

Tested with:

| Component | Model |
|---|---|
| SBC | Raspberry Pi (Debian Trixie) |
| SDR Dongle | RTL2832U / R820T |
| Antenna | VHF Airband Antenna (136–137 MHz) |

Any RTL-SDR compatible dongle will work. All 5 European VDL2 channels (`136.725` – `136.975` MHz) span just 250 kHz and fit comfortably inside a single RTL-SDR dongle's bandwidth.

---

## Requirements

### System dependencies

```bash
sudo apt update
sudo apt install -y git python3-flask rtl-sdr curl wget xz-utils
```

### Test the RTL-SDR dongle

Unplug and replug the dongle (or reboot), then run:

```bash
rtl_test -t
```

The dongle should be detected. If it is reported as busy or cannot be claimed, the kernel DVB-T driver is probably holding it. Blacklist it and reboot:

```bash
echo 'blacklist dvb_usb_rtl28xxu' | sudo tee /etc/modprobe.d/blacklist-rtl.conf
sudo reboot
```

### 1. `libacars`

`libacars` must be installed **before** compiling `dumpvdl2`. It provides full decoding for ACARS applications (ADS-C, CPDLC, MIAM, OHMA, Media Advisory) and multi-block reassembly.

```bash
sudo apt install -y cmake build-essential pkg-config zlib1g-dev libxml2-dev libjansson-dev
cd ~
git clone https://github.com/szpajder/libacars.git
cd libacars && mkdir build && cd build
cmake .. && make -j$(nproc) && sudo make install && sudo ldconfig
cd ~
```

After `cmake ..`, check the configuration summary: `zlib`, `libxml2`, and `jansson` should all show `enabled: TRUE`.

Verify the installation:

```bash
pkg-config --modversion libacars-2
```

### 2. `dumpvdl2`

Install the `dumpvdl2` dependencies and build from source:

```bash
sudo apt install -y libglib2.0-dev librtlsdr-dev libsqlite3-dev
cd ~
git clone https://github.com/szpajder/dumpvdl2.git
cd dumpvdl2 && mkdir build && cd build
cmake .. && make -j$(nproc) && sudo make install && sudo ldconfig
cd ~
```

*(Optional: install `libzmq3-dev` and `libprotobuf-c-dev` before running `cmake ..` if you also want ZeroMQ or binary raw output support in `dumpvdl2`.)*

Verify the installation:

```bash
/usr/local/bin/dumpvdl2 --version
```

---

## Installation

Clone the dashboard repository:

```bash
cd ~
git clone https://github.com/anthonyborriello/vdl2-pi-dashboard.git vdl2
cd vdl2
```

### Download enrichment databases (recommended)

**VDL2 Ground Stations (`VDL2_Ground_Stations.txt`):**
```bash
curl -fsSL https://raw.githubusercontent.com/xoolive/datalink/main/VDL2_Ground_Stations.txt -o VDL2_Ground_Stations.txt
```

**BaseStation Aircraft Database (`BaseStation.sqb`):**
```bash
wget https://github.com/varnav/BaseStation.sqb/releases/download/latest/BaseStation.sqb.tar.xz
tar xf BaseStation.sqb.tar.xz && rm -f BaseStation.sqb.tar.xz
```

Both files are read-only and optional — if missing, the dashboard runs normally without station/aircraft enrichment.

---

## Configuration

By default, `reader()` inside `vdl2_dashboard.py` launches `dumpvdl2` on RTL-SDR device `0` with the standard European VDL2 channels:

```python
cmd = [
    "/usr/local/bin/dumpvdl2",
    "--rtlsdr", "0",
    "--output", "decoded:json:file:path=-",
    "136725000",
    "136775000",
    "136825000",
    "136875000",
    "136975000",
]
```

> **Frequencies:** Adjust the channel list in `vdl2_dashboard.py` for your region (e.g., `136.650`, `136.800`, `136.975` MHz in North America). You can also add `--gain <dB>`, `--correction <ppm>`, or `--max-ppm <ppm>` if needed.

---

## Usage

### Manual start

```bash
cd ~/vdl2
python3 -u vdl2_dashboard.py
```

Or run in the background with `nohup`:

```bash
cd ~/vdl2
nohup python3 -u vdl2_dashboard.py > vdl2.log 2>&1 &
```

Then open your browser at:

```text
http://<your-pi-ip>:5000
```

> **Security:** the dashboard has no authentication and listens on all interfaces. Use it on your local network only and do not expose port `5000` to the Internet.

### Running as a `systemd` service

> **Note:** the examples below (`systemd` and `crontab`) use the user `pi`. Replace `pi` and `/home/pi` with your own username and home directory (check with `whoami` and `echo $HOME`).

Create the service file:

```bash
sudo nano /etc/systemd/system/vdl2-dashboard.service
```

```ini
[Unit]
Description=VDL2 Monitor Dashboard
After=network.target

[Service]
ExecStart=/usr/bin/python3 -u /home/pi/vdl2/vdl2_dashboard.py
WorkingDirectory=/home/pi/vdl2
Restart=always
RestartSec=5
User=pi

[Install]
WantedBy=multi-user.target
```

Enable and start the service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now vdl2-dashboard
```

Check status or logs:

```bash
sudo systemctl status vdl2-dashboard
journalctl -u vdl2-dashboard -f
```

### Alternative: start on boot with `crontab`

```bash
crontab -e
```

Add at the bottom:

```cron
@reboot sleep 60 && cd /home/pi/vdl2 && /usr/bin/python3 -u /home/pi/vdl2/vdl2_dashboard.py >> /home/pi/vdl2/vdl2.log 2>&1
```

---

## Dashboard Overview

| Column | Description |
|---|---|
| `Time` | Local timestamp of the message |
| `Freq` | Receiving frequency in MHz (color-coded by channel) |
| `SRC` | Source address — aircraft hex (links to ADS-B Exchange) or Ground Station badge (**ARINC** / **SITA**) |
| `DST` | Destination address — aircraft hex or Ground Station badge (**ARINC** / **SITA**) |
| `Type` | AVLC frame type (`I` = Information, `S` = Supervisory, `U` = Unnumbered) |
| `Mode` | Protocol badge (`ACARS`, `CPDLC`, `ADS-C`, `CM`, `X.25`, `XID`, or `—` for `NO TAG`) |
| `Label` | ACARS label + micro-badges (`sublabel`, `MEDIA`, `MIAM`, `OHMA`, and `FULL` / `PARTIAL` / `OOO` / `DUP`) |
| `Reg` | Aircraft tail number + ICAO aircraft type badge (e.g. `B738`, `A320`, `A388`) |
| `Flight` | Flight ID (from ACARS or ATN Context Management) |
| `Sig` | Signal level in dBFS |
| `Message` | Decoded/summarized message text |

---

## Database Structure

Messages are stored in daily SQLite databases organized by month:

```text
vdl2_db/
└── 2026-12/
    ├── 2026-12-14.db
    ├── 2026-12-15.db
    ├── 2026-12-15.db-wal    ← WAL journal (normal, safe)
    └── 2026-12-15.db-shm    ← shared memory (normal, safe)
```

### Schema

```sql
CREATE TABLE messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              INTEGER,
    freq            INTEGER,
    src             TEXT,
    dst             TEXT,
    is_src_aircraft INTEGER DEFAULT 0,
    is_dst_aircraft INTEGER DEFAULT 0,
    type            TEXT,
    mode            TEXT,
    label           TEXT,
    sublabel        TEXT,
    reg             TEXT,
    flight          TEXT,
    msg             TEXT,
    sig             REAL,
    reasm           TEXT DEFAULT '',
    raw             TEXT,
    has_msg         INTEGER DEFAULT 0
);
```

---

## API Endpoints

| Endpoint | Description |
|---|---|
| `GET /` | Live VDL2 dashboard |
| `GET /history` | Historical search & pagination UI |
| `GET /api/ram` | Recent in-memory messages (last 300) as JSON |
| `GET /api/search` | Paginated SQLite search API (`src`, `dst`, `reg`, `flight`, `text`, `mode`, `freq`, `dir`, `from`, `to`, `order`, `has_msg`, `page`, `per_page`) |
| `GET /stream` | Server-Sent Events (SSE) live stream |

---

## Compatibility

| System | Status |
|---|---|
| Raspberry Pi + Debian Trixie (32-bit `armhf`) | ✅ Tested |
| Raspberry Pi + Debian Trixie (64-bit `arm64`) | ✅ Expected to work |
| Raspberry Pi OS (Bookworm) | ✅ Expected to work |
| Ubuntu 22.04 / 24.04 & modern Linux | ✅ Expected to work |
| Windows / macOS | ❌ Not supported (`dumpvdl2` is Linux-only) |

---

## Tips

- **Antenna matters more than gain:** A proper VHF airband antenna (even a simple ground-plane or dipole tuned around 137 MHz) outperforms cranking RTL-SDR gain to maximum.
- **ACARS and VDL2 together:** A single RTL-SDR dongle cannot receive classic ACARS (~131 MHz) and VDL2 (~137 MHz) simultaneously because the ~6 MHz separation exceeds the dongle's ~2 MHz bandwidth. You need one dongle per band (`libacars` is shared, so it only needs to be installed once — see also [acars-pi-dashboard](https://github.com/anthonyborriello/acars-pi-dashboard)).
- **Multiple instances:** Only one process can open the same RTL-SDR device at a time. If `dumpvdl2` fails to start, check for running processes with `ps aux | grep dumpvdl2`.

---

## Credits

- [dumpvdl2](https://github.com/szpajder/dumpvdl2) by Tomasz Lemiech (`szpajder`)
- [libacars](https://github.com/szpajder/libacars) by Tomasz Lemiech (`szpajder`)
- [xoolive/datalink](https://github.com/xoolive/datalink) for `VDL2_Ground_Stations.txt`
- [varnav/BaseStation.sqb](https://github.com/varnav/BaseStation.sqb) for the aircraft SQLite database
- [airframes.io](https://airframes.io) for community aviation datalink references

---

## License

MIT License — free to use, modify, and distribute.
