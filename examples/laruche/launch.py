"""Start the persistent Paradigm service and LaRuche with the bridge enabled."""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / '.venv/bin/python'
BINARY = Path(os.environ.get('LARUCHE_BIN', str(ROOT.parent / 'laruche/laruche/target/debug/laruche')))
URL = 'http://127.0.0.1:8765'


def healthy():
    try:
        with urllib.request.urlopen(URL + '/v1/health', timeout=1) as response:
            return response.status == 200
    except OSError:
        return False


def main():
    if not BINARY.is_file():
        raise SystemExit('laruche_binary_missing: cargo build -p laruche-bureau --offline')
    state_dir = ROOT / 'checkpoints/laruche-live'
    state_dir.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, 'LARUCHE_PARADIGM_URL': URL}
    service = None
    if not healthy():
        service = subprocess.Popen([
            str(PYTHON), '-m', 'paradigm.cli', 'serve', '--port', '8765',
            '--state-file', str(state_dir / 'engine.pkl'), '--certification', 'family_scoped',
            '--equivalence', 'laruche', '--shadow-schedule', '1-1000000000:0.05',
        ], cwd=ROOT, env=env)
        for _ in range(50):
            if healthy():
                break
            if service.poll() is not None:
                raise SystemExit('paradigm_service_failed')
            time.sleep(.1)
        if not healthy():
            service.terminate()
            raise SystemExit('paradigm_service_timeout')
    try:
        subprocess.run([str(BINARY)], env=env, check=False)
    finally:
        if service is not None:
            # SIGINT lets the Python service persist its completed evidence.
            import signal
            service.send_signal(signal.SIGINT)
            try:
                service.wait(timeout=10)
            except subprocess.TimeoutExpired:
                service.terminate()


if __name__ == '__main__':
    main()
