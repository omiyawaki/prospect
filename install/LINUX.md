# Linux Installation Guide

This guide covers installing Prospect as systemd user services on Linux. The macOS
installation (`install.sh`) uses LaunchAgents and ToolsPythonRunner.app and is
documented in the main README.

## Prerequisites

- Python 3.11 or later
- systemd (user services)
- LLM CLI tools in PATH (at minimum: `grok`; optionally: `codex`, `claude`, `gemini`)
- Network connectivity for polling job sources

## Installation

### 1. Install Prospect Python package

From a virtualenv or as a user package:

```bash
cd ~/tools/prospect  # or wherever you cloned this repo
pip install -e .
```

Or system-wide (not recommended):

```bash
sudo pip install -e .
```

Verify the installation:

```bash
python3 -c "import prospect"
prospect --help
```

### 2. Run the Linux installer

```bash
cd ~/tools/prospect/install
./install-linux.sh
```

This script will:

- Copy systemd service units to `~/.config/systemd/user/`
- Create a default environment file at `~/.config/prospect/env`
- Enable and start `prospect-web.service` (HTTP API)
- Enable and start `prospect-poll.timer` (daily job polling at 7:30 AM)

### 3. Configure environment variables

Edit `~/.config/prospect/env` to customize:

```bash
# Job library directory (default: ~/Documents/prospect)
PROSPECT_LIBRARY=/path/to/your/job/library

# SQLite index path (default: ~/Library/Caches/prospect/index.sqlite on macOS,
# recommended ~/.cache/prospect/index.sqlite on Linux)
PROSPECT_INDEX=/path/to/your/index.sqlite

# LLM backends (grok, consensus, codex, claude, gemini, none)
PROSPECT_SCREEN_BACKEND=grok
PROSPECT_TOPIC_BACKEND=grok

# Paper intake profile paths (for topic classification)
PROSPECT_INTERESTS=/path/to/your/interests.md
PROSPECT_CONTEXT=/path/to/your/interests_context.md

# PATH must include LLM CLI tools
PATH=/usr/local/bin:/usr/bin:/bin:/home/youruser/.local/bin
```

After editing the environment file, restart the services:

```bash
systemctl --user daemon-reload
systemctl --user restart prospect-web
```

### 4. Initialize the job library

If this is your first time running Prospect, initialize the library and index:

```bash
prospect init
```

This creates `~/Documents/prospect/` (or your configured `PROSPECT_LIBRARY`) and the
SQLite index.

Optionally, copy the example source registry:

```bash
mkdir -p ~/Documents/prospect
cp install/prospect-sources.yaml ~/Documents/prospect/sources.yaml
```

## Service Management

### Check service status

```bash
systemctl --user status prospect-web
systemctl --user status prospect-poll
systemctl --user list-timers prospect-poll.timer
```

### View logs

```bash
journalctl --user -u prospect-web -f       # Follow web service logs
journalctl --user -u prospect-poll         # View poll service logs
journalctl --user -u prospect-poll --since today
```

### Stop/Start/Restart services

```bash
systemctl --user stop prospect-web
systemctl --user start prospect-web
systemctl --user restart prospect-web
```

### Disable services

```bash
systemctl --user disable --now prospect-web
systemctl --user disable --now prospect-poll.timer
```

### Run poll manually

```bash
systemctl --user start prospect-poll
```

Or directly via the CLI:

```bash
prospect poll --verbose
```

## Differences from macOS install.sh

| Feature | macOS (`install.sh`) | Linux (`install-linux.sh`) |
|---------|----------------------|----------------------------|
| Service manager | launchd LaunchAgents | systemd user services |
| Python runner | ToolsPythonRunner.app | `python3 -m prospect.cli` |
| Default library | `~/Documents/prospect` | `~/Documents/prospect` |
| Default index | `~/Library/Caches/prospect/index.sqlite` | (no default override; recommend `~/.cache/prospect/index.sqlite`) |
| Env file | Inline in `.plist` | `~/.config/prospect/env` |
| Poll schedule | `StartCalendarInterval` at 7:30 | `OnCalendar=07:30` (systemd timer) |
| Host check | Installs only on `fractus` or `mm` | Installs on any Linux host |
| Pixi/bringup integration | Yes (uses `~/tools/bringup`) | No (expects system Python or venv) |

The macOS install remains unchanged and is the production deployment on `fractus`.

## Troubleshooting

### Service fails to start

Check the journal for errors:

```bash
journalctl --user -u prospect-web -n 50
```

Common issues:

- `prospect` module not installed: `pip install -e ~/tools/prospect`
- LLM CLI tools not in PATH: edit `~/.config/prospect/env` to include correct PATH
- Missing job library: run `prospect init`
- Port 8776 already in use: check `ss -tlnp | grep 8776`

### Poll timer not running

Check timer status:

```bash
systemctl --user list-timers prospect-poll.timer
```

Enable the timer if disabled:

```bash
systemctl --user enable --now prospect-poll.timer
```

### Environment variables not loaded

Verify the environment file exists and is readable:

```bash
cat ~/.config/prospect/env
```

Reload the systemd daemon and restart services after editing:

```bash
systemctl --user daemon-reload
systemctl --user restart prospect-web
```

## Uninstallation

```bash
systemctl --user disable --now prospect-web
systemctl --user disable --now prospect-poll.timer
rm ~/.config/systemd/user/prospect-{web,poll}.{service,timer}
systemctl --user daemon-reload
```

Optionally remove configuration and data:

```bash
rm -rf ~/.config/prospect
rm -rf ~/Documents/prospect
```
