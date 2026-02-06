# SMT Alarm Client

A modern desktop client for triggering and resolving alarms on SMT production lines. Connects to the SMT Alarm Monitor Server over TCP, with a dark-themed UI built on CustomTkinter.

## Features

- **One-click alarm triggers** — large, color-coded buttons for each configured alarm
- **Employee verification** — optional solve dialog requiring employee ID (supports barcode scanner input)
- **Persistent unresolved tracking** — unresolved alarms survive app restarts via `unresolved_alarms.json`
- **Auto-timeout** — alarms that go unresolved past a configurable timeout are automatically solved
- **Single instance enforcement** — prevents duplicate instances on Windows (via mutex)
- **Status feedback** — animated status bar with success/error/warning indicators

## Requirements

- Python 3.8+
- `customtkinter` — modern UI framework
- `mutagen` — audio file duration detection
- Windows only: `pywin32` (for single-instance mutex)

```
pip install customtkinter mutagen pywin32
```

## Configuration Files

| File | Purpose |
|---|---|
| `client_config.ini` | Server connection, line name, timeout, input settings |
| `config.txt` | Maps `line, alarm_name, sound_file_path` (one per line) |
| `alarm.ico` | Optional window icon |

### `client_config.ini` example

```ini
[Server]
host = 192.168.1.100
port = 9999

[Client]
line = Line1
require_employee = true

[Timeout]
seconds = 7200

[Manual Input]
manual_input = false

[Char Lenght]
lenght_char = 12
```

| Setting | Description |
|---|---|
| `host` / `port` | Address of the SMT Alarm Monitor Server |
| `line` | Production line this client represents |
| `require_employee` | If `true`, a solve dialog prompts for an employee ID before resolving |
| `seconds` | Timeout (in seconds) after which unresolved alarms auto-solve |
| `manual_input` | If `false`, the employee ID field auto-clears between keystrokes (optimized for barcode scanners) |
| `lenght_char` | Maximum character length for employee ID validation |

### `config.txt` example

```
Line1, Stencil, C:\Sounds\stencil.wav
Line1, Feeder, C:\Sounds\feeder.wav
Line2, Stencil, C:\Sounds\stencil.wav
```

Only alarms matching the configured `line` are shown as buttons (up to 14).

## Usage

```bash
python smt_alarm_client.py
```

## Workflow

1. Operator presses an alarm button → client sends a trigger to the server
2. Server plays the alarm sound; button enters "waiting" state
3. After the sound duration elapses, a solve dialog appears (if `require_employee` is enabled)
4. Operator scans or types their employee ID → client sends a solve message to the server
5. Button returns to idle; alarm is removed from unresolved tracking

If the app is closed while alarms are unresolved, they are restored on next launch.

## Output Files

- `unresolved_alarms.json` — persisted list of currently unresolved alarms
- `client.log` — application log
