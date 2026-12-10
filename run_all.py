"""All-in-one local launcher: starts Mock Registrar API (:8001) + Hub Server (:8000) and opens browser."""

import os
from pathlib import Path
import subprocess
import sys
import time
import webbrowser
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def main() -> None:
    env = os.environ.copy()
    if not env.get("REGISTRAR_API_KEY"):
        raise SystemExit("REGISTRAR_API_KEY missing. Copy .env.example to .env first.")

    python_exe = sys.executable
    reg_proc = subprocess.Popen([python_exe, str(BASE_DIR / "starter_kit" / "registrar_mock_api.py")], env=env)
    hub_proc = subprocess.Popen(
        [python_exe, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
        env=env,
    )

    time.sleep(2.0)
    print("DNSC e-Clearance Hub running at http://127.0.0.1:8000 (Mock Registrar at :8001)")
    print("Press Ctrl+C to stop both services.")
    webbrowser.open("http://127.0.0.1:8000")

    try:
        hub_proc.wait()
    except KeyboardInterrupt:
        print("\nShutting down services...")
    finally:
        for proc in (hub_proc, reg_proc):
            if proc.poll() is None:
                proc.terminate()
        for proc in (hub_proc, reg_proc):
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
