#!/usr/bin/env python3
"""
AURA runner (Windows, Mac, Linux).

    python run.py                 set up and start the local dashboard (http://127.0.0.1:8000)
    python run.py init            create your data folder and profile
    python run.py status          show which brains are ready
    python run.py ask "..."       ask AURA from the command line
    python run.py serve           server only, in the background (no browser, no window); used by autostart
    (more commands: python run.py --help)
"""
import os
import platform
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).parent
VENV_DIR = ROOT / ".venv"
BACKEND_DIR = ROOT / "backend"
REQUIREMENTS = BACKEND_DIR / "requirements.txt"
HOST, PORT = "127.0.0.1", 8000  # localhost only: never exposed to the network


def venv_bin(name):
    if platform.system() == "Windows":
        return VENV_DIR / "Scripts" / f"{name}.exe"
    return VENV_DIR / "bin" / name


def check_python():
    if sys.version_info < (3, 10):
        sys.exit(f"Python 3.10+ required. Found: {sys.version}")


def setup():
    if not VENV_DIR.exists():
        print("Creating virtual environment...")
        subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)], check=True)
    print("Installing dependencies...")
    subprocess.run([str(venv_bin("python")), "-m", "pip", "install", "-q", "-r", str(REQUIREMENTS)], check=True)


def run_cli(args):
    os.chdir(BACKEND_DIR)
    return subprocess.run([str(venv_bin("python")), "-m", "app.cli", *args]).returncode


def run_server():
    url = f"http://{HOST}:{PORT}/"
    threading.Thread(target=lambda: (time.sleep(2), webbrowser.open(url)), daemon=True).start()
    print(f"AURA running at {url}  (Ctrl+C to stop)")
    os.chdir(BACKEND_DIR)
    try:
        subprocess.run([str(venv_bin("uvicorn")), "app.main:app", "--host", HOST, "--port", str(PORT),
                        "--reload", "--reload-dir", "app"], check=True)
    except KeyboardInterrupt:
        print("\nStopped")


def run_background_server():
    """Server only: no browser, no auto-reload, no console window; output goes to logs/server.log.
    This is what the autostart task runs."""
    import socket

    with socket.socket() as s:
        s.settimeout(1)
        if s.connect_ex((HOST, PORT)) == 0:
            print(f"AURA is already running on http://{HOST}:{PORT}/")
            return
    data_dir = Path(os.environ.get("AURA_DATA_DIR") or ROOT.parent / "AURA-data")
    (data_dir / "logs").mkdir(parents=True, exist_ok=True)
    flags = subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0
    os.chdir(BACKEND_DIR)
    with open(data_dir / "logs" / "server.log", "ab") as log:
        subprocess.run([str(venv_bin("uvicorn")), "app.main:app", "--host", HOST, "--port", str(PORT), "--log-level", "warning"],
                       stdout=log, stderr=log, creationflags=flags)


def main():
    check_python()
    if not venv_bin("python").exists():
        setup()
    args = sys.argv[1:]
    if args == ["serve"]:
        return run_background_server()
    if args:
        sys.exit(run_cli(args))
    setup()
    run_server()


if __name__ == "__main__":
    main()
