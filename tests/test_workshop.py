import json
from dataclasses import replace

import numpy as np
import pytest

from paradigm.certification import calibrate_threshold, certify_threshold
from paradigm.reflex import CompiledReflex
from paradigm.runtime import ParadigmRuntime
from paradigm.workshop import Memory, Workshop, features
from paradigm.workshop_provider import WorkshopProvider


class FixedModel:
    classes_ = np.asarray(["east", "north", "south", "west"])

    def predict_proba(self, x):
        return np.tile([1.0, 0.0, 0.0, 0.0], (len(x), 1))


def fixed_memory():
    return Memory(CompiledReflex(FixedModel()), .9, {}, frozenset(), {})


@pytest.fixture(scope="module")
def learned():
    workshop = Workshop()
    workshop.train(40)
    return workshop


def test_relative_representation_transfers_without_scene_identity():
    a = features((4, 4), (7, 6), {(5, 5), (3, 3)})
    b = features((5, 4), (8, 6), {(6, 5), (4, 3)})
    np.testing.assert_array_equal(a, b)


def test_certification_is_not_calibration():
    confidence = np.full(300, .95)
    selected = calibrate_threshold(confidence, np.ones(300, dtype=bool))
    assert selected.certified
    shifted = certify_threshold(confidence, np.zeros(300, dtype=bool), selected.threshold)
    assert not shifted.certified


def test_infeasible_selection_cannot_execute_even_when_confident():
    reflex = CompiledReflex(FixedModel(), metadata={"selection_feasible": False})
    decision = ParadigmRuntime(reflex, lambda _: "north").decide(np.zeros(2))
    assert decision.action == "north"
    assert decision.reason == "uncertified_reflex"
    assert not decision.accepted


def test_invalid_action_and_recovery_force_fallback():
    runtime = ParadigmRuntime(CompiledReflex(FixedModel()), lambda _: "north",
                              action_validator=lambda _, action: action != "east")
    assert runtime.decide(np.zeros(2)).reason == "invalid_action"
    assert runtime.decide(np.zeros(2), force_deliberation="loop").reason == "loop"


def test_audit_does_not_secretly_fix_a_wrong_reflex():
    workshop = Workshop()
    workshop.memory = fixed_memory()
    d = workshop.decide({"position": [4, 4], "goal": [2, 4], "walls": []})
    assert d["source"] == "reflex"
    assert d["position"] == [5, 4]
    assert d["correct"] is False


def test_blocked_action_and_loop_are_recovered():
    workshop = Workshop()
    workshop.memory = fixed_memory()
    d = workshop.decide({"position": [4, 4], "goal": [2, 4], "walls": [[5, 4]]})
    assert d["reason"] == "blocked" and d["source"] == "planner"
    assert d["position"] != [5, 4]
    d = workshop.decide({"position": [4, 4], "goal": [2, 4], "walls": [], "repeated": True})
    assert d["reason"] == "loop" and d["source"] == "planner"


def test_unreachable_and_invalid_scene():
    workshop = Workshop()
    d = workshop.decide({"position": [0, 0], "goal": [2, 2], "walls": [[1, 0], [0, 1]]})
    assert d["action"] == "unreachable"
    with pytest.raises(ValueError):
        workshop.decide({"position": [-1, 0], "goal": [2, 2]})
    with pytest.raises(ValueError):
        workshop.decide({"position": [1, 0], "goal": [2, 2], "caution": float("nan")})


def test_frozen_model_generalizes_to_complete_unseen_missions(learned):
    before = learned.memory
    report = learned.benchmark(8)
    hybrid = report["rows"][-1]
    assert hybrid["success"] == 8
    assert hybrid["coverage"] > .6
    assert hybrid["accuracy"] > .95
    assert hybrid["planner"] < report["rows"][0]["planner"]
    assert learned.memory is before
    assert before.report["calibrationSeed"] != before.report["validationSeed"]


def test_provider_parses_real_usage_and_hides_key():
    def transport(url, payload, key):
        assert url == "http://localhost:11434/v1/chat/completions"
        assert key == "private-test-key"
        return {"choices": [{"message": {"content": '{"action":"north"}'}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 9}}
    provider = WorkshopProvider(transport)
    provider.configure({"provider": "ollama", "endpoint": "http://localhost:11434/v1",
                        "model": "test", "key": "private-test-key"})
    assert "private-test-key" not in json.dumps(provider.public())
    action, usage = provider.decide({}, ["north"])
    assert action == "north" and usage["tokens"] == 109 and usage["calls"] == 1


def test_provider_invalid_action_and_network_error_preserve_recovery():
    provider = WorkshopProvider(lambda *_: {"choices": [{"message": {"content": '{"action":"explode"}'}}]})
    provider.configure({"provider": "ollama", "endpoint": "http://localhost:11434/v1", "model": "test"})
    assert provider.decide({}, ["north"])[0] is None
    def failure(*_):
        raise TimeoutError()
    provider.transport = failure
    assert provider.decide({}, ["north"])[1]["errors"] == 1


def test_benchmark_never_calls_configured_provider(learned):
    calls = []
    provider = learned.provider
    provider.configure({"provider": "ollama", "endpoint": "http://localhost:11434/v1", "model": "test"})
    provider.transport = lambda *args: calls.append(args)
    learned.benchmark(1)
    assert calls == []
    provider.configure({"provider": "local"})


def test_exact_cache_requires_exact_scene_and_context():
    workshop = Workshop()
    workshop.memory = replace(fixed_memory(), cache={})
    d = workshop.decide({"position": [4, 4], "goal": [6, 4], "walls": [], "mode": "cache"})
    assert d["source"] == "planner" and d["reason"] == "cache_miss"
