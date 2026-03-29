"""
emg_controller.py — Hidden Controller
=======================================
Run this FIRST on the second / hidden PC.
It will print this machine's LAN IP — enter that into emg_auth_demo.py.

Controls:
    a  →  Accept
    r  →  Reject
    q  →  Quit
"""

import socket
import sys
import tty
import termios
import time

PORT = 9999

def get_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()

def getch():
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        return sys.stdin.read(1).lower()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)

def main():
    ip = get_ip()
    print("\n  EMG Auth — Controller")
    print("  ======================")
    print(f"\n  Your LAN IP  :  {ip}")
    print(f"  Port         :  {PORT}")
    print("\n  Enter this IP into emg_auth_demo.py on the demo PC.")
    print("  Waiting for demo PC to connect...\n")

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("0.0.0.0", PORT))
    server.listen(1)

    while True:
        try:
            conn, addr = server.accept()
            print(f"  Demo PC connected from {addr[0]}\n")

            while True:
                try:
                    conn.settimeout(120)
                    data_raw = conn.recv(1024).decode().strip()
                    if not data_raw:
                        break

                    # Splitting by newline in case multiple commands arrive together
                    for data in data_raw.split("\n"):
                        data = data.strip()
                        if not data: continue

                        if data.startswith("VERIFYING:"):
                            user = data.split(":", 1)[1]
                            print(f"\n  [!] Auth request for: {user}")
                            print("  Press  [a] Accept   [r] Reject   [q] Quit")
                            print()

                            while True:
                                key = getch()
                                if key == "a":
                                    conn.sendall(b"ACCEPT\n")
                                    print("  >> Sent: ACCEPT\n")
                                    break
                                elif key == "r":
                                    conn.sendall(b"REJECT\n")
                                    print("  >> Sent: REJECT\n")
                                    break
                                elif key == "q":
                                    print("\n  Quitting.\n")
                                    conn.close()
                                    server.close()
                                    sys.exit(0)

                        elif data == "IDLE" or data.startswith("IDLE"):
                            print("  [.] Waiting for next auth request...")
                except socket.timeout:
                    continue
                except (ConnectionResetError, BrokenPipeError):
                    break

            print("  Demo PC disconnected. Waiting for reconnect...\n")
            conn.close()

        except KeyboardInterrupt:
            print("\n  Controller stopped.\n")
            server.close()
            sys.exit(0)

if __name__ == "__main__":
    main()