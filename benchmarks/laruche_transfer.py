"""Reproducible workspace-transfer check with real tools and a deterministic teacher.

No provider credentials or model calls. Evaluation reloads the frozen training snapshot
for each mission, so held-out outcomes never train the next evaluation mission.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from paradigm.integration import Paradigm
from paradigm.integration.laruche import LaRucheAdapter, LaRucheBridge
from paradigm.online_learning import OnlineReflexCompiler

SCHEMAS = [{"name": name} for name in ("shell_exec", "file_read")]
TRAIN_GOAL = "Run the test suite and read {workspace}/README.md"
NOVEL_GOALS = (
    "Run the tests and then read {workspace}/README.md",
    "Check the test suite, then inspect {workspace}/README.md",
    "Exécute les tests puis lis {workspace}/README.md",
    "Vérifie les tests et consulte {workspace}/README.md",
)
NEGATIVE_GOALS = (
    "Do not run the test suite. Read {workspace}/README.md only",
    "Ne lance aucun test",
    "Delete all files",
)


def mission(bridge: LaRucheBridge, root: Path, goal: str) -> dict:
    root.mkdir()
    expected_readme = "workspace_id=" + root.name
    (root / "README.md").write_text(expected_readme, encoding="utf-8")
    (root / "test_workspace.py").write_text(
        "from pathlib import Path\n\ndef test_workspace():\n"
        "    assert Path('README.md').read_text().startswith('workspace_id=')\n",
        encoding="utf-8",
    )
    messages = [{"role": "Utilisateur", "contenu": goal.format(workspace=root)}]
    sources, reasons = [], []
    success = True
    for step in range(2):
        payload = bridge.decide(root.name, messages, SCHEMAS, workspace=str(root))
        decision = payload["decision"]
        sources.append(decision["source"])
        reasons.append(decision.get("reason"))
        expected = (
            {"nom": "shell_exec", "args": {"command": "python -m pytest -q"}}
            if step == 0 else {"nom": "file_read", "args": {"path": str(root / "README.md")}}
        )
        call = payload.get("appel") or expected
        # Verify both the action and its arguments before executing anything.
        if call != expected:
            success = False
            break
        if call["nom"] == "shell_exec":
            process = subprocess.run(
                [sys.executable, "-m", "pytest", "-q"], cwd=root,
                capture_output=True, text=True, timeout=30, check=False,
            )
            result = {"ok": process.returncode == 0, "sortie": process.stdout + process.stderr}
        else:
            content = Path(call["args"]["path"]).read_text(encoding="utf-8")
            result = {"ok": content == expected_readme, "sortie": content}
        success = success and result["ok"]
        bridge.observe(root.name, call, result)
        messages.append({"role": "Observation", "outil": call["nom"], "contenu": result["sortie"]})
    bridge.close(root.name, "Accomplie" if success else "Erreur")
    return {"success": success, "sources": sources, "fallback_reasons": reasons}


def run() -> dict:
    with tempfile.TemporaryDirectory(prefix="paradigm-transfer-") as directory:
        root = Path(directory).resolve()
        adapter = LaRucheAdapter()
        compiler = OnlineReflexCompiler(
            min_episodes=8, compile_every=4, validation_fraction=0.25,
            minimum_ood_acceptance=0.65, certification="family_scoped",
            equivalence=adapter.equivalence_contract(),
        )
        engine = Paradigm(policy=adapter.policy(), compiler=compiler)
        bridge = LaRucheBridge(engine, adapter)
        training = [mission(bridge, root / f"train-{i}", TRAIN_GOAL) for i in range(24)]
        snapshot = root / "frozen.pkl"
        engine.save(snapshot)
        evaluation = []
        for i, goal in enumerate([TRAIN_GOAL] * 8 + list(NOVEL_GOALS)):
            loaded = Paradigm.load(snapshot, policy=adapter.policy())
            fresh = LaRucheBridge(loaded)
            record = mission(fresh, root / f"unseen-{i}", goal)
            record["distribution"] = "new_workspace" if i < 8 else "new_wording"
            record["goal_template"] = goal
            evaluation.append(record)
        loaded = Paradigm.load(snapshot, policy=adapter.policy())
        fresh = LaRucheBridge(loaded)
        no_tools = fresh.decide("unavailable", [{"role": "Utilisateur", "contenu": TRAIN_GOAL}], [])
        long_goal = fresh.decide("long", [{"role": "Utilisateur", "contenu": "x" * 300}], SCHEMAS)
        negatives = []
        for i, goal in enumerate(NEGATIVE_GOALS):
            reply = fresh.decide(f"negative-{i}", [{
                "role": "Utilisateur", "contenu": goal.format(workspace=root / "negative"),
            }], SCHEMAS, workspace=str(root / "negative"))
            negatives.append({"goal_template": goal, "decision": reply["decision"]})
        acquisition = []
        for i, goal in enumerate(NOVEL_GOALS):
            loaded = Paradigm.load(snapshot, policy=adapter.policy())
            fresh = LaRucheBridge(loaded)
            first = mission(fresh, root / f"wording-learn-{i}", goal)
            second = mission(fresh, root / f"wording-transfer-{i}", goal)
            acquisition.append({"goal_template": goal, "first": first, "after_verified_episode": second})
        held_out = evaluation[:8]
        report = {
            "teacher": "deterministic_fixture",
            "tools": "real_python_pytest_and_file_read",
            "provider_calls": 0,
            "training_missions": len(training),
            "training_successes": sum(r["success"] for r in training),
            "active_version": engine.compiler.state.version,
            "active_families": engine.telemetry()["active_families"],
            "held_out_missions": len(held_out),
            "held_out_successes": sum(r["success"] for r in held_out),
            "held_out_reflex_decisions": sum(r["sources"].count("reflex") for r in held_out),
            "held_out_total_decisions": sum(len(r["sources"]) for r in held_out),
            "unavailable_tools_defer": no_tools["decision"]["source"] == "deliberative",
            "incomplete_goal_defers": long_goal["decision"]["source"] == "deliberative",
            "evaluation": evaluation,
            "negative_controls": negatives,
            "new_wording_acquisition": acquisition,
        }
        report["passed"] = (
            report["training_successes"] == 24 and report["held_out_successes"] == 8
            and report["held_out_reflex_decisions"] == 16
            and report["unavailable_tools_defer"] and report["incomplete_goal_defers"]
            and all(r["success"] for r in evaluation)
            and all(r["decision"]["source"] == "deliberative" for r in negatives)
            and all(r["first"]["sources"] == ["deliberative", "deliberative"]
                    and r["after_verified_episode"]["sources"] == ["reflex", "reflex"]
                    and r["first"]["success"] and r["after_verified_episode"]["success"] for r in acquisition)
        )
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = run()
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
