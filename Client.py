#!/usr/bin/env python3
"""
SMT Alarm Client (Modern UI with persistent unresolved alarm tracking)
"""

import json
import sys
import logging
import threading
import time
import socket
from pathlib import Path
from configparser import ConfigParser
from typing import List, Tuple, Optional, Dict, Any
from functools import lru_cache
import platform

import customtkinter as ctk
from tkinter import messagebox
from mutagen import File

# Windows-specific: prevent multiple instances via mutex
if platform.system() == "Windows":
    import win32event
    import win32api
    import winerror

    _mutex = win32event.CreateMutex(None, False, "Global\\SMT_Alarm_Client_Mutex")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        messagebox.showerror("Already Running", "Another instance of the SMT Alarm Client is already running.")
        sys.exit(0)

# ── Configuration ───────────────────────────────────────────────────
BASE_DIR = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).parent
CONFIG_PATH = BASE_DIR / 'client_config.ini'
ALARMS_FILE = BASE_DIR / 'config.txt'
UNRESOLVED_FILE = BASE_DIR / 'unresolved_alarms.json'
LOG_FILE = BASE_DIR / "client.log"

COLUMNS = 2
MAX_BUTTONS = 14
TIMEOUT = 7200
MANUAL_INPUT = False
CHAR_LENGTH = 12

# ── Theme Configuration ─────────────────────────────────────────────
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

COLORS = {
    "bg_primary": "#0f0f0f",
    "bg_secondary": "#1a1a1a",
    "bg_card": "#242424",
    "accent": "#3b82f6",
    "accent_hover": "#2563eb",
    "success": "#22c55e",
    "success_hover": "#16a34a",
    "warning": "#f59e0b",
    "danger": "#ef4444",
    "text_primary": "#ffffff",
    "text_secondary": "#a1a1aa",
    "text_muted": "#71717a",
    "border": "#3f3f46",
}

BUTTON_STATES = {
    "idle": {"fg_color": COLORS["accent"], "hover_color": COLORS["accent_hover"]},
    "sending": {"fg_color": COLORS["warning"], "hover_color": COLORS["warning"]},
    "waiting": {"fg_color": COLORS["warning"], "hover_color": COLORS["warning"]},
    "solved": {"fg_color": COLORS["success"], "hover_color": COLORS["success_hover"]},
}

# ── Logging setup ───────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler(sys.stdout)]
)

# ── Thread-safe file lock ───────────────────────────────────────────
_file_lock = threading.Lock()


def read_unresolved() -> List[Dict[str, Any]]:
    """Thread-safe read of unresolved alarms."""
    with _file_lock:
        try:
            return json.loads(UNRESOLVED_FILE.read_text()) if UNRESOLVED_FILE.exists() else []
        except Exception:
            return []


def write_unresolved(data: List[Dict[str, Any]]) -> None:
    """Thread-safe write of unresolved alarms."""
    with _file_lock:
        UNRESOLVED_FILE.write_text(json.dumps(data))


@lru_cache(maxsize=32)
def get_audio_duration(path: str) -> int:
    """Get audio duration with caching."""
    try:
        audio = File(path)
        if audio and audio.info.length:
            return int(audio.info.length)
    except Exception as e:
        logging.warning(f"Failed to get duration for {path}: {e}")
    return 10


def send_to_server(host: str, port: int, payload: Dict[str, Any], timeout: int = 15) -> Tuple[bool, str]:
    """Send payload to server and return (success, response)."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.sendall(json.dumps(payload).encode())
            return True, sock.recv(1024).decode().strip()
    except Exception as err:
        return False, str(err)


class ModernAlarmButton(ctk.CTkButton):
    """Custom alarm button with status states."""

    def __init__(self, master, alarm_name: str, **kwargs):
        self.alarm_name = alarm_name
        self._start_ts: Optional[float] = None

        super().__init__(
            master,
            text=alarm_name,
            font=ctk.CTkFont(family="Segoe UI", size=16, weight="bold"),
            corner_radius=12,
            height=80,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color=COLORS["text_primary"],
            border_width=0,
            **kwargs
        )

    def set_state(self, state: str) -> None:
        texts = {
            "idle": self.alarm_name,
            "sending": "⏳ Sending...",
            "waiting": f"⏱️ {self.alarm_name}\nWaiting for response...",
            "solved": f"✓ {self.alarm_name}",
        }
        config = BUTTON_STATES.get(state, BUTTON_STATES["idle"])
        self.configure(text=texts.get(state, self.alarm_name), **config)


class StatusBar(ctk.CTkFrame):
    """Modern status bar with animated feedback."""

    ICONS = {"info": "ℹ️", "success": "✓", "error": "✗", "warning": "⚠"}
    TYPE_COLORS = {
        "info": COLORS["text_secondary"],
        "success": COLORS["success"],
        "error": COLORS["danger"],
        "warning": COLORS["warning"],
    }

    def __init__(self, master):
        super().__init__(master, fg_color=COLORS["bg_secondary"], corner_radius=8, height=40)

        self.status_icon = ctk.CTkLabel(self, text="", font=ctk.CTkFont(size=14), text_color=COLORS["text_secondary"])
        self.status_icon.pack(side="left", padx=(15, 5))

        self.status_label = ctk.CTkLabel(
            self, text="Ready", font=ctk.CTkFont(family="Segoe UI", size=13), text_color=COLORS["text_secondary"]
        )
        self.status_label.pack(side="left", padx=5)

        self._clear_job = None

    def show(self, message: str, status_type: str = "info", duration: int = 3000) -> None:
        self.status_icon.configure(text=self.ICONS.get(status_type, ""))
        self.status_label.configure(text=message, text_color=self.TYPE_COLORS.get(status_type, COLORS["text_secondary"]))

        if self._clear_job:
            self.after_cancel(self._clear_job)
        if duration > 0:
            self._clear_job = self.after(duration, self._clear)

    def _clear(self) -> None:
        self.status_icon.configure(text="")
        self.status_label.configure(text="Ready", text_color=COLORS["text_secondary"])


class AlarmClientApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        if not self._load_config():
            return

        self.title(f"SMT Alarm Client — {self.line_name}")
        self.configure(fg_color=COLORS["bg_primary"])

        icon_path = BASE_DIR / "alarm.ico"
        if icon_path.exists():
            self.iconbitmap(str(icon_path))

        self._buttons: List[ModernAlarmButton] = []
        self._button_map: Dict[str, ModernAlarmButton] = {}
        self.solve_window: Optional[ctk.CTkToplevel] = None

        if not self._build_ui():
            return

        threading.Thread(target=self._timeout_monitor, daemon=True).start()

        self.update_idletasks()
        self._center_window()
        self.mainloop()

    def _center_window(self) -> None:
        w, h = self.winfo_width(), self.winfo_height()
        x = (self.winfo_screenwidth() - w) // 2
        y = (self.winfo_screenheight() - h) // 2
        self.geometry(f"+{x}+{y}")

    def _load_config(self) -> bool:
        global TIMEOUT, MANUAL_INPUT, CHAR_LENGTH

        if not CONFIG_PATH.exists():
            messagebox.showerror("Missing Config", f"Config file not found at {CONFIG_PATH}")
            self.destroy()
            return False

        cfg = ConfigParser()
        cfg.read(CONFIG_PATH)

        try:
            self.server_host = cfg['Server']['host']
            self.server_port = cfg.getint('Server', 'port')
            self.line_name = cfg['Client']['line']
            self.require_employee = cfg.getboolean('Client', 'require_employee', fallback=True)
            TIMEOUT = cfg.getint('Timeout', 'seconds', fallback=7200)
            MANUAL_INPUT = cfg.getboolean('Manual Input', 'manual_input', fallback=False)
            CHAR_LENGTH = cfg.getint('Char Lenght', 'lenght_char', fallback=12)
            return True
        except Exception as e:
            messagebox.showerror("Config Error", str(e))
            self.destroy()
            return False

    def _timeout_monitor(self) -> None:
        while True:
            time.sleep(5)
            now = time.time()

            unresolved = read_unresolved()
            if not unresolved:
                continue

            expired = [item for item in unresolved if now - item.get("timestamp", now) >= TIMEOUT]
            if not expired:
                continue

            still_pending = [item for item in unresolved if now - item.get("timestamp", now) < TIMEOUT]
            write_unresolved(still_pending)

            for item in expired:
                alarm = item.get("alarm")
                logging.info(f"[Client Timeout] Auto-solving alarm: {alarm}")

                btn = self._button_map.get(alarm)
                if btn:
                    self.after(0, lambda a=alarm, b=btn: self._send_solve_payload(a, b, "auto-timeout"))
                    if self.solve_window and self.solve_window.winfo_exists():
                        self.after(0, self.solve_window.destroy)

    def _load_alarms(self) -> List[Tuple[str, Path]]:
        if not ALARMS_FILE.exists():
            messagebox.showerror("Config Error", f"{ALARMS_FILE} not found.")
            return []

        alarms = []
        for line in ALARMS_FILE.read_text().splitlines():
            row = line.strip()
            if not row or row.startswith("#"):
                continue
            try:
                ln, name, path_str = (x.strip() for x in row.split(","))
                path = Path(path_str)
                if ln == self.line_name and path.is_file():
                    alarms.append((name, path))
            except ValueError:
                continue

        if not alarms:
            messagebox.showwarning("No Alarms", f"No alarms configured for '{self.line_name}'.")

        return alarms[:MAX_BUTTONS]

    def _build_ui(self) -> bool:
        alarms = self._load_alarms()
        if not alarms:
            self.destroy()
            return False

        cols = min(COLUMNS, len(alarms))
        rows = (len(alarms) + cols - 1) // cols
        width = 450 if len(alarms) == 1 else 850
        height = min(200 + rows * 110, 850)
        self.geometry(f"{width}x{height}")
        self.resizable(False, False)

        self._build_header()
        self._build_button_grid(alarms, cols, rows)

        self.status_bar = StatusBar(self)
        self.status_bar.pack(fill="x", padx=30, pady=(15, 25))

        self._check_unresolved()
        return True

    def _build_header(self) -> None:
        header_frame = ctk.CTkFrame(self, fg_color="transparent")
        header_frame.pack(fill="x", padx=30, pady=(25, 15))

        logo_frame = ctk.CTkFrame(header_frame, fg_color=COLORS["accent"], corner_radius=10, width=45, height=45)
        logo_frame.pack(side="left")
        logo_frame.pack_propagate(False)
        ctk.CTkLabel(logo_frame, text="🔔", font=ctk.CTkFont(size=22)).place(relx=0.5, rely=0.5, anchor="center")

        title_frame = ctk.CTkFrame(header_frame, fg_color="transparent")
        title_frame.pack(side="left", padx=15)
        ctk.CTkLabel(
            title_frame, text=self.line_name,
            font=ctk.CTkFont(family="Segoe UI", size=24, weight="bold"), text_color=COLORS["text_primary"]
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_frame, text="Alarm Control Panel",
            font=ctk.CTkFont(family="Segoe UI", size=13), text_color=COLORS["text_muted"]
        ).pack(anchor="w")

        conn_frame = ctk.CTkFrame(header_frame, fg_color="transparent")
        conn_frame.pack(side="right")
        ctk.CTkLabel(conn_frame, text="●", font=ctk.CTkFont(size=10), text_color=COLORS["success"]).pack(side="left", padx=(0, 5))
        ctk.CTkLabel(
            conn_frame, text=f"{self.server_host}:{self.server_port}",
            font=ctk.CTkFont(family="Consolas", size=11), text_color=COLORS["text_muted"]
        ).pack(side="left")

        ctk.CTkFrame(self, fg_color=COLORS["border"], height=1).pack(fill="x", padx=30, pady=(5, 20))

    def _build_button_grid(self, alarms: List[Tuple[str, Path]], cols: int, rows: int) -> None:
        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(expand=True, fill="both", padx=30)

        for r in range(rows):
            btn_frame.grid_rowconfigure(r, weight=1)
        for c in range(cols):
            btn_frame.grid_columnconfigure(c, weight=1)

        for idx, (name, path) in enumerate(alarms):
            r, c = divmod(idx, cols)
            btn = ModernAlarmButton(btn_frame, alarm_name=name)
            btn.grid(row=r, column=c, sticky="nsew", padx=8, pady=8)
            btn.configure(command=lambda n=name, p=path, b=btn: self._trigger(n, p, b))
            self._buttons.append(btn)
            self._button_map[name] = btn

    def _set_buttons_state(self, state: str) -> None:
        for b in self._buttons:
            b.configure(state=state)

    def _trigger(self, alarm_name: str, path: Path, btn: ModernAlarmButton) -> None:
        self._set_buttons_state("disabled")
        btn.set_state("sending")
        btn._start_ts = time.time()

        threading.Thread(target=self._send_alarm_request, args=(alarm_name, path, btn), daemon=True).start()

    def _send_alarm_request(self, alarm_name: str, path: Path, btn: ModernAlarmButton) -> None:
        success, resp = send_to_server(self.server_host, self.server_port, {"line": self.line_name, "alarm": alarm_name})

        if not success:
            self.after(0, lambda: (
                self.status_bar.show(f"Network Error: {resp}", "error", 5000),
                btn.set_state("idle"),
                self._set_buttons_state("normal")
            ))
            return

        if resp == "OK":
            self._mark_alarm_unresolved(alarm_name)
            duration = get_audio_duration(str(path)) * 1000
            self.after(0, lambda: (btn.set_state("waiting"), self.status_bar.show("Alarm sent successfully!", "success", 3000)))
            self.after(duration, lambda: self._on_play_finished(alarm_name, btn))
        else:
            self.after(0, lambda: (
                messagebox.showerror("Server Error", resp),
                btn.set_state("idle"),
                self._set_buttons_state("normal")
            ))

    def _on_play_finished(self, alarm_name: str, btn: ModernAlarmButton) -> None:
        if self.require_employee:
            self._show_solve_dialog(alarm_name, btn)
        else:
            self._send_solve_payload(alarm_name, btn, None)

    def _send_solve_payload(self, alarm_name: str, btn: ModernAlarmButton, employee: Optional[str]) -> None:
        elapsed = time.time() - (btn._start_ts or time.time())
        employee_value = "alarma cancelada" if not employee or employee.strip() == "0" else employee.strip()

        payload = {
            "line": self.line_name,
            "alarm": alarm_name,
            "solved": True,
            "elapsed": elapsed,
            "employee": employee_value,
        }

        success, resp = send_to_server(self.server_host, self.server_port, payload, timeout=5)

        if not success or resp != "OK":
            messagebox.showerror("Error", resp)
            return

        self._unmark_alarm(alarm_name)
        btn.set_state("idle")
        self._set_buttons_state("normal")
        self.status_bar.show("Alarm resolved", "success", 2000)

    def _show_solve_dialog(self, alarm_name: str, btn: ModernAlarmButton) -> None:
        self.deiconify()
        self.lift()
        self.attributes('-topmost', True)
        self.after(100, lambda: self.attributes('-topmost', False))

        self.solve_window = win = ctk.CTkToplevel(self)
        win.title("Resolve Alarm")
        win.configure(fg_color=COLORS["bg_primary"])

        icon_path = BASE_DIR / "alarm.ico"
        if icon_path.exists():
            win.after(200, lambda: win.iconbitmap(str(icon_path)))

        win.transient(self)
        win.grab_set()
        win.protocol("WM_DELETE_WINDOW", lambda: None)
        win.resizable(False, False)

        content = ctk.CTkFrame(win, fg_color="transparent")
        content.pack(fill="both", expand=True, padx=30, pady=25)

        icon_frame = ctk.CTkFrame(content, fg_color=COLORS["accent"], corner_radius=25, width=50, height=50)
        icon_frame.pack(pady=(0, 15))
        icon_frame.pack_propagate(False)
        ctk.CTkLabel(icon_frame, text="🔐", font=ctk.CTkFont(size=24)).place(relx=0.5, rely=0.5, anchor="center")

        ctk.CTkLabel(
            content, text=f"Resolve: {alarm_name}",
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"), text_color=COLORS["text_primary"]
        ).pack(pady=(0, 5))

        ctk.CTkLabel(
            content, text="Enter employee number to confirm",
            font=ctk.CTkFont(family="Segoe UI", size=13), text_color=COLORS["text_muted"]
        ).pack(pady=(0, 20))

        entry = ctk.CTkEntry(
            content,
            font=ctk.CTkFont(family="Consolas", size=16),
            height=45, corner_radius=8, border_width=2,
            border_color=COLORS["border"], fg_color=COLORS["bg_secondary"],
            text_color=COLORS["text_primary"], placeholder_text="Employee ID", show="●"
        )
        entry.pack(fill="x", pady=(0, 20))
        entry.focus_set()

        btn_frame = ctk.CTkFrame(content, fg_color="transparent")
        btn_frame.pack(fill="x")

        last_char_time = [0.0]

        def submit() -> None:
            val = entry.get().strip()
            if not val:
                self.status_bar.show("Employee ID required", "warning")
                entry.focus_set()
                return
            if len(val) >= CHAR_LENGTH:
                self.status_bar.show("Invalid employee ID format", "error")
                entry.delete(0, "end")
                entry.focus_set()
                return
            self._send_solve_payload(alarm_name, btn, val)
            win.destroy()

        def on_key(event) -> Optional[str]:
            if not MANUAL_INPUT:
                now = time.time()
                if now - last_char_time[0] > 0.1:
                    entry.delete(0, "end")
                last_char_time[0] = now

            if event.keysym == 'Return':
                submit()
                return "break"
            return None

        entry.bind("<Key>", on_key)

        ctk.CTkButton(
            btn_frame, text="Submit",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            fg_color=COLORS["success"], hover_color=COLORS["success_hover"],
            corner_radius=8, height=42, command=submit
        ).pack(fill="x")

        win.update_idletasks()
        w, h = 380, 320
        x = self.winfo_x() + (self.winfo_width() - w) // 2
        y = self.winfo_y() + (self.winfo_height() - h) // 2
        win.geometry(f"{w}x{h}+{x}+{y}")

        win.lift()
        win.attributes('-topmost', True)
        win.after(100, lambda: win.attributes('-topmost', False))

    def _mark_alarm_unresolved(self, alarm_name: str) -> None:
        unresolved = read_unresolved()
        if not any(x['alarm'] == alarm_name for x in unresolved):
            unresolved.append({"alarm": alarm_name, "timestamp": time.time()})
            write_unresolved(unresolved)

    def _unmark_alarm(self, alarm_name: str) -> None:
        unresolved = read_unresolved()
        write_unresolved([x for x in unresolved if x['alarm'] != alarm_name])

    def _check_unresolved(self) -> None:
        for item in read_unresolved():
            btn = self._button_map.get(item['alarm'])
            if btn:
                self._on_play_finished(item['alarm'], btn)
                break


if __name__ == "__main__":
    AlarmClientApp()
