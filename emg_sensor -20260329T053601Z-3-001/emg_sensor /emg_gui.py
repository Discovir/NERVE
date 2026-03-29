import tkinter as tk
from tkinter import ttk
import threading
import socket
import serial
import serial.tools.list_ports
import time
from collections import deque

CONTROLLER_IP = "10.60.144.1"
PORT          = 9999
BAUD_RATE     = 115200
COLLECT_SEC   = 3
PLOT_POINTS   = 2000
RESP_TIMEOUT  = 120

USERS = {
    "Krrish  —  President & CEO": ("Krrish", "President & CEO"),
    "Naman   —  Senior Engineer":  ("Naman",  "Senior Engineer"),
}

BG     = "#0d0d0d"
PANEL  = "#111111"
BORDER = "#1c1c1c"
FG     = "#d8d8d8"
DIM    = "#3a3a3a"
GREEN  = "#00c47a"
RED    = "#e05555"
WAVE   = "#00c47a"
BTN    = "#181818"


def find_emg_port():
    for p in serial.tools.list_ports.comports():
        if any(k in p.device for k in ("ACM", "usbmodem")):
            return p.device
    return None


class EMGApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("EMG Biometric Authentication")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.geometry("720x480")

        self.emg_ser     = None
        self.sock        = None
        self.connected   = False
        self.stop_serial = threading.Event()
        self.plot_buffer = deque(maxlen=PLOT_POINTS)
        self.auth_active = False

        self._build_ui()
        self._connect_emg()
        self._connect_controller()
        self._animate()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=28, pady=(22, 0))

        tk.Label(top, text="EMG Biometric Authentication",
                 font=("Helvetica Neue", 14), bg=BG, fg=FG).pack(side="left")

        right = tk.Frame(top, bg=BG)
        right.pack(side="right")

        self.emg_dot = tk.Label(right, text="●", font=("Helvetica Neue", 10),
                                 bg=BG, fg=DIM)
        self.emg_dot.pack(side="left", padx=(0, 8))

        self.ctrl_dot = tk.Label(right, text="●", font=("Helvetica Neue", 10),
                                  bg=BG, fg=DIM)
        self.ctrl_dot.pack(side="left")

        tk.Frame(self, height=1, bg=BORDER).pack(fill="x", padx=28, pady=(16, 0))

        mid = tk.Frame(self, bg=BG)
        mid.pack(fill="x", padx=28, pady=18)

        tk.Label(mid, text="Identity", font=("Helvetica Neue", 10),
                 bg=BG, fg=DIM).grid(row=0, column=0, sticky="w")

        self.user_var = tk.StringVar(value=list(USERS.keys())[0])
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("D.TCombobox",
                        fieldbackground=PANEL, background=PANEL,
                        foreground=FG, selectbackground=PANEL,
                        selectforeground=FG, bordercolor=BORDER,
                        arrowcolor=DIM)
        style.map("D.TCombobox",
                  fieldbackground=[("readonly", PANEL)],
                  foreground=[("readonly", FG)],
                  selectbackground=[("readonly", PANEL)])

        self.dropdown = ttk.Combobox(mid, textvariable=self.user_var,
                                     values=list(USERS.keys()),
                                     state="readonly", width=34,
                                     style="D.TCombobox",
                                     font=("Helvetica Neue", 11))
        self.dropdown.grid(row=0, column=1, padx=(12, 0))

        self.auth_btn = tk.Button(mid, text="Authenticate",
                                  font=("Helvetica Neue", 11),
                                  bg=BTN, fg=FG, relief="flat",
                                  activebackground="#222", activeforeground=FG,
                                  cursor="hand2", padx=18, pady=6,
                                  command=self._authenticate)
        self.auth_btn.grid(row=0, column=2, padx=(16, 0))

        tk.Frame(self, height=1, bg=BORDER).pack(fill="x", padx=28)

        wave_wrap = tk.Frame(self, bg=PANEL, highlightthickness=1,
                              highlightbackground=BORDER)
        wave_wrap.pack(fill="both", expand=True, padx=28, pady=(14, 0))

        self.canvas = tk.Canvas(wave_wrap, bg=PANEL, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.wave_line = self.canvas.create_line(0, 0, 1, 1,
                                                  fill=WAVE, width=1, smooth=False)

        bot = tk.Frame(self, bg=BG)
        bot.pack(fill="x", padx=28, pady=(8, 18))

        self.status_lbl = tk.Label(bot, text="",
                                    font=("Helvetica Neue", 10),
                                    bg=BG, fg=DIM)
        self.status_lbl.pack(side="left")

        self.rate_lbl = tk.Label(bot, text="",
                                  font=("Helvetica Neue", 9),
                                  bg=BG, fg=DIM)
        self.rate_lbl.pack(side="right")

    def _connect_emg(self):
        def _run():
            port = find_emg_port()
            if not port:
                return
            try:
                ser = serial.Serial(port, BAUD_RATE, timeout=0.1)
                time.sleep(0.4)
                ser.reset_input_buffer()
                self.emg_ser = ser
                self.after(0, lambda: self.emg_dot.config(fg=GREEN))
                count, t0 = 0, time.time()
                while not self.stop_serial.is_set():
                    if not ser.is_open:
                        break
                    line = ser.readline().decode("utf-8", errors="ignore").strip()
                    if not line:
                        continue
                    try:
                        self.plot_buffer.append(int(line))
                        count += 1
                        elapsed = time.time() - t0
                        if elapsed >= 1.0:
                            r = count / elapsed
                            self.after(0, lambda r=r: self.rate_lbl.config(
                                text=f"{r:.0f} Hz"))
                            count, t0 = 0, time.time()
                    except ValueError:
                        continue
            except Exception:
                pass
        threading.Thread(target=_run, daemon=True).start()

    def _connect_controller(self):
        def _try():
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(5)
                s.connect((CONTROLLER_IP, PORT))
                s.settimeout(None)
                self.sock      = s
                self.connected = True
                self.after(0, lambda: self.ctrl_dot.config(fg=GREEN))
            except Exception:
                self.connected = False
        threading.Thread(target=_try, daemon=True).start()

    def _animate(self):
        buf = list(self.plot_buffer)
        if len(buf) >= 2:
            w   = self.canvas.winfo_width()  or 664
            h   = self.canvas.winfo_height() or 200
            mn, mx = min(buf), max(buf)
            rng = max(mx - mn, 50)
            n   = len(buf)
            pts = []
            for i, v in enumerate(buf):
                x = int(i * w / n)
                y = int(h - (v - mn) / rng * h)
                y = max(2, min(h - 2, y))
                pts.extend([x, y])
            if len(pts) >= 4:
                self.canvas.coords(self.wave_line, *pts)
        self.after(40, self._animate)

    def _authenticate(self):
        if self.auth_active:
            return
        self.auth_active = True
        self.auth_btn.config(state="disabled")
        self.dropdown.config(state="disabled")
        self.status_lbl.config(text="Collecting signal...", fg=FG)

        label = self.user_var.get()
        name, role = USERS[label]
        self.after(COLLECT_SEC * 1000, lambda: self._decide(name, role))

    def _decide(self, name, role):
        self.status_lbl.config(text="Analyzing...", fg=DIM)

        def _run():
            decision = "REJECT"
            if self.connected and self.sock:
                try:
                    self.sock.sendall(f"VERIFYING:{name}\n".encode())
                    self.sock.settimeout(RESP_TIMEOUT)
                    buf = b""
                    while b"\n" not in buf:
                        chunk = self.sock.recv(64)
                        if not chunk:
                            raise ConnectionError
                        buf += chunk
                    decision = buf.decode().strip().upper()
                    self.sock.settimeout(None)
                except Exception:
                    decision = "REJECT"
            self.after(0, lambda: self._show_result(name, role, decision))

        threading.Thread(target=_run, daemon=True).start()

    def _show_result(self, name, role, decision):
        self.auth_active = False
        self.auth_btn.config(state="normal")
        self.dropdown.config(state="readonly")
        self.status_lbl.config(text="", fg=DIM)

        try:
            if self.sock:
                self.sock.sendall(b"IDLE\n")
        except Exception:
            pass

        win = tk.Toplevel(self, bg=BG)
        win.title("Result")
        win.resizable(False, False)
        win.geometry("380x200")
        win.grab_set()

        if decision == "ACCEPT":
            color, header = GREEN, "Access Granted"
            lines = [f"User    :  {name}", f"Role    :  {role}", "Status  :  Authenticated"]
        else:
            color, header = RED, "Access Denied"
            lines = [f"User    :  {name}", "Reason  :  Biometric mismatch", "Status  :  Rejected"]

        tk.Label(win, text=header, font=("Helvetica Neue", 14),
                 bg=BG, fg=color).pack(pady=(24, 12))
        tk.Frame(win, height=1, bg=BORDER).pack(fill="x", padx=28)
        info = tk.Frame(win, bg=BG)
        info.pack(padx=32, pady=10, fill="x")
        for line in lines:
            tk.Label(info, text=line, font=("Helvetica Neue", 10),
                     bg=BG, fg=FG, anchor="w").pack(fill="x", pady=1)
        tk.Button(win, text="Close", font=("Helvetica Neue", 10),
                  bg=BTN, fg=DIM, relief="flat", cursor="hand2",
                  padx=14, pady=4, command=win.destroy).pack(pady=(6, 0))

    def _on_close(self):
        self.stop_serial.set()
        if self.emg_ser and self.emg_ser.is_open:
            self.emg_ser.close()
        if self.sock:
            self.sock.close()
        self.destroy()


if __name__ == "__main__":
    EMGApp().mainloop()
