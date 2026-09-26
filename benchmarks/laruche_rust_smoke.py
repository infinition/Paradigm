"""Run LaRuche's Rust integration test against a fresh, ephemeral Paradigm service."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import threading
from pathlib import Path

from paradigm.integration import Paradigm
from paradigm.integration.laruche import LaRucheAdapter
from paradigm.integration.service import ParadigmService, serve
from paradigm.online_learning import OnlineReflexCompiler


def run(workspace: Path) -> dict:
    adapter = LaRucheAdapter()
    compiler = OnlineReflexCompiler(
        min_episodes=8, compile_every=4, validation_fraction=0.25,
        minimum_ood_acceptance=0.65, certification="family_scoped",
        equivalence=adapter.equivalence_contract(),
    )
    engine = Paradigm(policy=adapter.policy(), compiler=compiler)
    server = serve(ParadigmService(engine, adapter=adapter), port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        result = subprocess.run(
            ["cargo", "test", "-p", "laruche-essaim", "--test", "paradigm_smoke",
             "--offline", "--", "--nocapture"],
            cwd=workspace, env={**os.environ, "PARADIGM_SMOKE_URL": url},
            capture_output=True, text=True, timeout=300, check=False,
        )
        telemetry = engine.telemetry()
        return {
            "teacher": "deterministic_fixture", "tools": "mock",
            "agent_loop": "real_laruche_butinage_rust", "exit_code": result.returncode,
            "stdout": result.stdout, "stderr": result.stderr, "telemetry": telemetry,
            "passed": result.returncode == 0 and telemetry["reflex_decisions"] > 0,
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = run(args.workspace)
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
