"""
EMG Data Collection Tool — Raspberry Pi Pico
=============================================
Requirements:
    pip install pyserial

Pico-side: stream raw ADC readings over USB serial, one integer per line.
    e.g.  print(adc.read_u16())   in a tight loop at ~1 kHz

Output CSV columns:
    timestamp_ms, raw_adc, user_id, gesture, phase, window_id, sample_index
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import serial
import serial.tools.list_ports
import threading
import csv
import time
import os
from datetime import datetime
from collections import deque
import math


# ── Tuneable constants ────────────────────────────────────────────────────────
SAMPLE_RATE_HZ   = 1000      # expected Pico sampling rate
BAUD_RATE        = 115200
CLENCH_DURATION  = 3.0       # seconds — hold clench
REST_DURATION    = 2.0       # seconds — rest between reps
REPS_PER_SESSION = 10        # repetitions to collect
COUNTDOWN_HOLD   = 1.5       # "get ready" pause before each rep
PLOT_WINDOW_MS   = 2000      # how many ms of signal to show in live plot
PLOT_WIDTH       = 580       # canvas px
PLOT_HEIGHT      = 110       # canvas px
# ─────────────────────────────────────────────────────────────────────────────


PHASES = {
    "idle":    {"label": "—",            "color": "#4a4a5a", "text": "#9999aa"},
    "ready":   {"label": "GET READY",    "color": "#2d4a3e", "text": "#4ecca3"},
    "clench":  {"label": "CLENCH",       "color": "#3a1f3a", "text": "#e040fb"},
    "hold":    {"label": "HOLD",         "color": "#1f3050", "text": "#40c4ff"},
    "release": {"label": "RELEASE",      "color": "#3a2a10", "text": "#ffab40"},
    "rest":    {"label": "REST",         "color": "#1a2a1a", "text": "#69f0ae"},
    "done":    {"label": "SESSION DONE", "color": "#1a2a1a", "text": "#69f0ae"},
}


class EMGCollector:
    def __init__(self, root):
        self.root = root
        self.root.title("EMG Data Collector")
        self.root.configure(bg="#0e0e14")
        self.root.resizable(False, False)

        # State
        self.ser            = None
        self.recording      = False
        self.session_active = False
        self.current_phase  = "idle"
        self.current_rep    = 0
        self.window_id      = 0
        self.sample_index   = 0
        self.csv_writer     = None
        self.csv_file       = None
        self.output_path    = ""
        self.plot_buffer    = deque(maxlen=int(SAMPLE_RATE_HZ * PLOT_WINDOW_MS / 1000))
        self.serial_thread  = None
        self.session_thread = None
        self.stop_event     = threading.Event()

        # UI
        self._build_ui()
        self._refresh_ports()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self):
        PAD = dict(padx=12, pady=6)

        # ── Top bar: connection ───────────────────────────────────────────────
        top = tk.Frame(self.root, bg="#0e0e14")
        top.pack(fill="x", padx=20, pady=(18, 0))

        tk.Label(top, text="EMG DATA COLLECTOR", font=("Courier", 14, "bold"),
                 bg="#0e0e14", fg="#e040fb").pack(side="left")

        conn_frame = tk.Frame(top, bg="#0e0e14")
        conn_frame.pack(side="right")

        tk.Label(conn_frame, text="PORT", font=("Courier", 9),
                 bg="#0e0e14", fg="#555566").pack(side="left", padx=(0, 6))

        self.port_var = tk.StringVar()
        self.port_cb  = ttk.Combobox(conn_frame, textvariable=self.port_var,
                                      width=16, state="readonly",
                                      font=("Courier", 9))
        self.port_cb.pack(side="left", padx=4)

        self.refresh_btn = self._btn(conn_frame, "↻", self._refresh_ports,
                                      fg="#9999aa", width=2)
        self.refresh_btn.pack(side="left", padx=2)

        self.connect_btn = self._btn(conn_frame, "CONNECT", self._toggle_connect,
                                      fg="#4ecca3")
        self.connect_btn.pack(side="left", padx=(6, 0))

        self.conn_dot = tk.Label(conn_frame, text="●", font=("Courier", 12),
                                  bg="#0e0e14", fg="#333344")
        self.conn_dot.pack(side="left", padx=6)

        # ── Divider ───────────────────────────────────────────────────────────
        tk.Frame(self.root, height=1, bg="#222233").pack(fill="x", padx=20, pady=10)

        # ── Session config ────────────────────────────────────────────────────
        cfg = tk.Frame(self.root, bg="#0e0e14")
        cfg.pack(fill="x", padx=20, pady=(0, 8))

        # User ID
        self._label(cfg, "USER ID").grid(row=0, column=0, sticky="w", pady=4)
        self.user_var = tk.StringVar(value="user_01")
        self._entry(cfg, self.user_var).grid(row=0, column=1, sticky="w", padx=(8, 24))

        # Gesture
        self._label(cfg, "GESTURE").grid(row=0, column=2, sticky="w")
        self.gesture_var = tk.StringVar(value="fist_clench")
        gesture_options  = ["fist_clench", "wrist_flex", "wrist_extend",
                             "finger_spread", "pinch"]
        self.gesture_cb  = ttk.Combobox(cfg, textvariable=self.gesture_var,
                                          values=gesture_options, width=16,
                                          font=("Courier", 10), state="readonly")
        self.gesture_cb.grid(row=0, column=3, padx=(8, 24))

        # Output file
        self._label(cfg, "OUTPUT FILE").grid(row=1, column=0, sticky="w", pady=4)
        self.path_var = tk.StringVar(value="emg_data.csv")
        self._entry(cfg, self.path_var, width=30).grid(row=1, column=1, columnspan=2,
                                                        sticky="w", padx=(8, 8))
        self._btn(cfg, "BROWSE", self._browse_path).grid(row=1, column=3, padx=(0, 0))

        # Reps / durations
        self._label(cfg, "REPS").grid(row=2, column=0, sticky="w", pady=4)
        self.reps_var = tk.IntVar(value=REPS_PER_SESSION)
        tk.Spinbox(cfg, from_=1, to=50, textvariable=self.reps_var, width=5,
                   font=("Courier", 10), bg="#16161f", fg="#c0c0d0",
                   buttonbackground="#222233", relief="flat",
                   insertbackground="#e040fb").grid(row=2, column=1, sticky="w",
                                                    padx=(8, 24))

        self._label(cfg, "CLENCH (s)").grid(row=2, column=2, sticky="w")
        self.clench_dur_var = tk.DoubleVar(value=CLENCH_DURATION)
        tk.Spinbox(cfg, from_=1.0, to=10.0, increment=0.5,
                   textvariable=self.clench_dur_var, width=5,
                   font=("Courier", 10), bg="#16161f", fg="#c0c0d0",
                   buttonbackground="#222233", relief="flat",
                   insertbackground="#e040fb").grid(row=2, column=3, sticky="w",
                                                    padx=(8, 0))

        # ── Divider ───────────────────────────────────────────────────────────
        tk.Frame(self.root, height=1, bg="#222233").pack(fill="x", padx=20, pady=6)

        # ── Phase display ─────────────────────────────────────────────────────
        self.phase_frame = tk.Frame(self.root, bg="#0e0e14")
        self.phase_frame.pack(fill="x", padx=20, pady=(0, 6))

        self.phase_bg = tk.Frame(self.phase_frame, bg="#0e0e14",
                                  highlightthickness=1,
                                  highlightbackground="#222233")
        self.phase_bg.pack(fill="x")

        self.phase_label = tk.Label(self.phase_bg, text="—",
                                     font=("Courier", 36, "bold"),
                                     bg="#0e0e14", fg="#4a4a5a",
                                     pady=12)
        self.phase_label.pack()

        # Timer bar
        self.timer_canvas = tk.Canvas(self.phase_frame, height=6,
                                       bg="#0e0e14", highlightthickness=0)
        self.timer_canvas.pack(fill="x", pady=(2, 0))
        self.timer_bar = self.timer_canvas.create_rectangle(
            0, 0, 0, 6, fill="#e040fb", outline="")

        # ── Countdown / status text ───────────────────────────────────────────
        status_row = tk.Frame(self.root, bg="#0e0e14")
        status_row.pack(fill="x", padx=20)

        self.timer_label = tk.Label(status_row, text="",
                                     font=("Courier", 22, "bold"),
                                     bg="#0e0e14", fg="#ffffff")
        self.timer_label.pack(side="left")

        self.rep_label = tk.Label(status_row, text="",
                                   font=("Courier", 11),
                                   bg="#0e0e14", fg="#555566")
        self.rep_label.pack(side="right")

        # ── Live plot ─────────────────────────────────────────────────────────
        self.plot_canvas = tk.Canvas(self.root, width=PLOT_WIDTH, height=PLOT_HEIGHT,
                                      bg="#0a0a10", highlightthickness=0)
        self.plot_canvas.pack(padx=20, pady=(8, 0))
        # Axis line
        self.plot_canvas.create_line(0, PLOT_HEIGHT // 2, PLOT_WIDTH, PLOT_HEIGHT // 2,
                                      fill="#1a1a28", width=1)
        self.plot_line = self.plot_canvas.create_line(0, 0, 0, 0,
                                                        fill="#e040fb", width=1,
                                                        smooth=False)

        # ── Sample rate display ───────────────────────────────────────────────
        self.rate_label = tk.Label(self.root, text="",
                                    font=("Courier", 9),
                                    bg="#0e0e14", fg="#333344")
        self.rate_label.pack(anchor="e", padx=22)

        # ── Divider ───────────────────────────────────────────────────────────
        tk.Frame(self.root, height=1, bg="#222233").pack(fill="x", padx=20, pady=8)

        # ── Bottom controls ───────────────────────────────────────────────────
        ctrl = tk.Frame(self.root, bg="#0e0e14")
        ctrl.pack(pady=(0, 18))

        self.start_btn = self._btn(ctrl, "START SESSION", self._start_session,
                                    fg="#0e0e14", bg="#e040fb",
                                    font=("Courier", 12, "bold"),
                                    padx=24, pady=8, state="disabled")
        self.start_btn.pack(side="left", padx=8)

        self.stop_btn = self._btn(ctrl, "STOP", self._stop_session,
                                   fg="#ff5252", state="disabled")
        self.stop_btn.pack(side="left", padx=8)

        # Stats row
        self.stats_label = tk.Label(self.root, text="",
                                     font=("Courier", 9),
                                     bg="#0e0e14", fg="#555566")
        self.stats_label.pack(pady=(0, 10))

        # Plot update loop
        self._update_plot()

    # ── Widget helpers ────────────────────────────────────────────────────────

    def _btn(self, parent, text, cmd, fg="#c0c0d0", bg="#16161f",
             font=("Courier", 10), padx=12, pady=4, **kw):
        state = kw.pop("state", "normal")
        b = tk.Button(parent, text=text, command=cmd, fg=fg, bg=bg,
                      font=font, padx=padx, pady=pady,
                      relief="flat", cursor="hand2",
                      activebackground="#2a2a38", activeforeground=fg,
                      disabledforeground="#333344", state=state, **kw)
        return b

    def _label(self, parent, text):
        return tk.Label(parent, text=text, font=("Courier", 9),
                        bg="#0e0e14", fg="#555566")

    def _entry(self, parent, var, width=18):
        return tk.Entry(parent, textvariable=var, font=("Courier", 10),
                        bg="#16161f", fg="#c0c0d0", insertbackground="#e040fb",
                        relief="flat", width=width,
                        highlightthickness=1, highlightbackground="#222233",
                        highlightcolor="#e040fb")

    # ── Serial connection ─────────────────────────────────────────────────────

    def _refresh_ports(self):
        ports = [p.device for p in serial.tools.list_ports.comports()]
        # Prefer Pico (shows as USB Serial Device or ttyACM)
        self.port_cb["values"] = ports
        if ports:
            pico_ports = [p for p in ports if "ACM" in p or "usbmodem" in p
                          or "COM" in p]
            self.port_var.set(pico_ports[0] if pico_ports else ports[0])

    def _toggle_connect(self):
        if self.ser and self.ser.is_open:
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        port = self.port_var.get()
        if not port:
            messagebox.showerror("Error", "Select a serial port first.")
            return
        try:
            self.ser = serial.Serial(port, BAUD_RATE, timeout=0.1)
            time.sleep(0.5)
            self.ser.reset_input_buffer()
            self.conn_dot.config(fg="#4ecca3")
            self.connect_btn.config(text="DISCONNECT")
            self.start_btn.config(state="normal")
            # Start serial reader thread
            self.stop_event.clear()
            self.serial_thread = threading.Thread(target=self._serial_reader,
                                                   daemon=True)
            self.serial_thread.start()
        except Exception as e:
            messagebox.showerror("Connection Error", str(e))

    def _disconnect(self):
        self.stop_event.set()
        if self.ser:
            self.ser.close()
        self.conn_dot.config(fg="#333344")
        self.connect_btn.config(text="CONNECT")
        self.start_btn.config(state="disabled")

    # ── Serial reader (background thread) ────────────────────────────────────

    def _serial_reader(self):
        """Continuously reads lines from Pico, parses raw ADC values."""
        sample_count  = 0
        rate_t0       = time.time()
        self._sample_rate = 0

        while not self.stop_event.is_set():
            try:
                if not self.ser or not self.ser.is_open:
                    break
                line = self.ser.readline().decode("utf-8", errors="ignore").strip()
                if not line:
                    continue
                try:
                    raw = int(line)
                except ValueError:
                    continue

                ts_ms = int(time.time() * 1000)
                self.plot_buffer.append((ts_ms, raw))

                if self.recording and self.csv_writer:
                    self.csv_writer.writerow([
                        ts_ms,
                        raw,
                        self.user_var.get().strip(),
                        self.gesture_var.get().strip(),
                        self.current_phase,
                        self.window_id,
                        self.sample_index,
                    ])
                    self.sample_index += 1

                sample_count += 1
                elapsed = time.time() - rate_t0
                if elapsed >= 1.0:
                    self._sample_rate = sample_count / elapsed
                    sample_count = 0
                    rate_t0 = time.time()
                    self.root.after(0, self._update_rate_label)

            except Exception:
                break

    def _update_rate_label(self):
        self.rate_label.config(
            text=f"sample rate  {self._sample_rate:.0f} Hz   "
                 f"buffer  {len(self.plot_buffer)} pts",
            fg="#333355")

    # ── Session sequencer (background thread) ─────────────────────────────────

    def _start_session(self):
        path = self.path_var.get().strip()
        if not path:
            messagebox.showerror("Error", "Set an output file path.")
            return
        if not self.ser or not self.ser.is_open:
            messagebox.showerror("Error", "Connect to the Pico first.")
            return

        # Open CSV (append mode so multiple sessions can share a file)
        write_header = not os.path.exists(path) or os.path.getsize(path) == 0
        self.csv_file   = open(path, "a", newline="")
        self.csv_writer = csv.writer(self.csv_file)
        if write_header:
            self.csv_writer.writerow([
                "timestamp_ms", "raw_adc", "user_id",
                "gesture", "phase", "window_id", "sample_index"
            ])

        self.current_rep  = 0
        self.window_id    = int(time.time())   # unique per session
        self.sample_index = 0
        self.session_active = True

        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")

        self.session_thread = threading.Thread(target=self._run_session, daemon=True)
        self.session_thread.start()

    def _run_session(self):
        reps         = self.reps_var.get()
        clench_dur   = self.clench_dur_var.get()
        total_samples = 0

        for rep in range(1, reps + 1):
            if not self.session_active:
                break

            self.current_rep = rep
            self.window_id  += 1

            # GET READY
            self._set_phase("ready")
            self._countdown(COUNTDOWN_HOLD)
            if not self.session_active:
                break

            # CLENCH
            self._set_phase("clench")
            self.recording    = True
            self.sample_index = 0
            self._countdown(clench_dur)
            self.recording = False
            total_samples += self.sample_index

            if not self.session_active:
                break

            # REST  (skip rest after last rep)
            if rep < reps:
                self._set_phase("rest")
                self._countdown(REST_DURATION)

        # Done
        self.root.after(0, self._session_complete, total_samples)

    def _countdown(self, duration):
        """Block the session thread while updating the timer display."""
        steps  = int(duration * 20)   # 50 ms ticks → smooth bar
        t0     = time.time()
        width  = self.timer_canvas.winfo_width() or PLOT_WIDTH

        for i in range(steps):
            if not self.session_active:
                return
            elapsed  = time.time() - t0
            remain   = max(0.0, duration - elapsed)
            fraction = elapsed / duration
            bar_w    = int(fraction * width)
            self.root.after(0, self._update_timer_ui, remain, bar_w, width)
            time.sleep(0.05)

        self.root.after(0, self._update_timer_ui, 0.0, width, width)

    def _update_timer_ui(self, remain, bar_w, total_w):
        self.timer_label.config(text=f"{remain:.1f}s")
        self.timer_canvas.coords(self.timer_bar, 0, 0, bar_w, 6)
        phase_info = PHASES.get(self.current_phase, PHASES["idle"])
        self.timer_canvas.itemconfig(self.timer_bar, fill=phase_info["text"])
        rep_text = (f"REP  {self.current_rep} / {self.reps_var.get()}"
                    if self.current_rep else "")
        self.rep_label.config(text=rep_text)

    def _set_phase(self, phase):
        self.current_phase = phase
        info = PHASES.get(phase, PHASES["idle"])
        self.root.after(0, self._apply_phase_ui, info)

    def _apply_phase_ui(self, info):
        self.phase_label.config(text=info["label"], fg=info["text"],
                                 bg=info["color"])
        self.phase_bg.config(bg=info["color"])

    def _session_complete(self, total_samples):
        self.session_active = False
        self.recording      = False
        if self.csv_file:
            self.csv_file.flush()
            self.csv_file.close()
            self.csv_file   = None
            self.csv_writer = None

        self._set_phase("done")
        self.timer_label.config(text="")
        self.rep_label.config(text="")
        self.stats_label.config(
            text=f"✓  session complete   {total_samples} samples saved → {self.path_var.get()}",
            fg="#4ecca3")
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")

    def _stop_session(self):
        self.session_active = False
        self.recording      = False
        if self.csv_file:
            self.csv_file.flush()
            self.csv_file.close()
            self.csv_file   = None
            self.csv_writer = None
        self._set_phase("idle")
        self.timer_label.config(text="")
        self.rep_label.config(text="")
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.stats_label.config(text="Session stopped.", fg="#ff5252")

    # ── Live plot ─────────────────────────────────────────────────────────────

    def _update_plot(self):
        buf = list(self.plot_buffer)
        if len(buf) >= 2:
            vals     = [v for _, v in buf]
            mn, mx   = min(vals), max(vals)
            rng      = max(mx - mn, 100)
            n        = len(vals)
            coords   = []
            for i, v in enumerate(vals):
                x = int(i * PLOT_WIDTH / n)
                y = int(PLOT_HEIGHT - (v - mn) / rng * PLOT_HEIGHT)
                y = max(2, min(PLOT_HEIGHT - 2, y))
                coords.extend([x, y])
            if len(coords) >= 4:
                self.plot_canvas.coords(self.plot_line, *coords)
                phase_info = PHASES.get(self.current_phase, PHASES["idle"])
                self.plot_canvas.itemconfig(self.plot_line, fill=phase_info["text"])

        self.root.after(50, self._update_plot)   # ~20 fps

    # ── File browser ─────────────────────────────────────────────────────────

    def _browse_path(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            initialfile="emg_data.csv")
        if path:
            self.path_var.set(path)

    # ── Cleanup ───────────────────────────────────────────────────────────────

    def _on_close(self):
        self.session_active = False
        self.stop_event.set()
        if self.csv_file:
            self.csv_file.close()
        if self.ser and self.ser.is_open:
            self.ser.close()
        self.root.destroy()


# ── Pico-side code reminder ────────────────────────────────────────────────────
PICO_CODE = """
# ── Copy this to your Raspberry Pi Pico (main.py) ──────────────────────────
from machine import ADC, Pin
import utime

adc = ADC(Pin(26))          # GP26 = ADC0 — connect EMG signal here

while True:
    print(adc.read_u16())   # 0–65535, 16-bit
    utime.sleep_us(1000)    # 1 ms → 1000 Hz sample rate
# ───────────────────────────────────────────────────────────────────────────
"""


def main():
    print(PICO_CODE)
    root = tk.Tk()

    # Style ttk comboboxes to match dark theme
    style = ttk.Style()
    style.theme_use("clam")
    style.configure("TCombobox",
                     fieldbackground="#16161f",
                     background="#16161f",
                     foreground="#c0c0d0",
                     selectbackground="#2a2a3a",
                     selectforeground="#c0c0d0",
                     bordercolor="#222233",
                     arrowcolor="#9999aa")
    style.map("TCombobox",
              fieldbackground=[("readonly", "#16161f")],
              selectbackground=[("readonly", "#16161f")],
              foreground=[("readonly", "#c0c0d0")])

    app = EMGCollector(root)
    root.mainloop()


if __name__ == "__main__":
    main()