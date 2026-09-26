import pytest

from paradigm.integration import Paradigm, ReflexDecision
from paradigm.integration.contract import Outcome
from paradigm.integration.encoder import GenericStateEncoder
from paradigm.integration.laruche import LaRucheAdapter, LaRucheBridge, canonical_shell
from paradigm.online_learning import OnlineReflexCompiler


@pytest.mark.parametrize("command", [
    "pytest -q && touch /tmp/side-effect", "pytest -q; touch /tmp/side-effect",
    "pytest -q $(touch /tmp/side-effect)", "pytest -q `whoami`",
    "pytest -q > report.txt", "pytest -q | tee report.txt", "pytest -q\nwhoami",
    "pytest -q | tail -20; touch /tmp/side-effect", "pytest -q; echo $(whoami)",
    "pytest -q | cat /etc/passwd", "pytest -q | head -1 && whoami",
    "pytest -q 'unterminated", "pytest -q &", "pytest -q < input.txt",
])
def test_compound_shell_never_becomes_a_replay_template(command):
    adapter = LaRucheAdapter()
    key, capable = adapter.action_from_appel({"nom": "shell_exec", "args": {"command": command}})
    assert not capable
    assert key not in adapter.templates
    # Persisted or manually registered templates also pass through the runtime check.
    key = adapter.register_template("shell_exec", {"command": command})
    assert adapter.to_appel(ReflexDecision(action=key)) is None


@pytest.mark.parametrize("suffix", ["", " 2>&1", " | cat", " 2>&1 | tail -20", " | head -n 10", "; echo done"])
def test_shell_normalization_preserves_quoted_arguments(suffix):
    command = 'cd "/tmp/work space" && pytest -k "one  or two"' + suffix
    expected = "pytest -k 'one  or two'"
    assert canonical_shell(command, "/tmp/work space") == expected
    assert LaRucheAdapter().reflex_capable("shell_exec", {"command": command}, "/tmp/work space")


def test_equivalence_preserves_test_targets_options_and_execution_context():
    adapter = LaRucheAdapter()
    def group(command, **context):
        key = adapter.register_template("shell_exec", {"command": command, **context})
        return adapter.equivalence_contract().class_of(key)

    assert group("pytest -q") == group("python -m pytest -q | cat")
    assert group("pytest tests/unit -q") == group("python3 -m pytest tests/unit -q")
    groups = {
        group("pytest -q"), group("pytest tests/unit -q"), group("pytest tests/api -q"),
        group("pytest -q -k fast"), group("pytest -q", cwd="/another/project"),
        group("cargo build"), group("cargo test"), group("npm test"),
    }
    assert len(groups) == 8


def test_latest_user_instruction_is_encoded_and_long_goals_are_marked():
    adapter = LaRucheAdapter()
    messages = [
        {"role": "Utilisateur", "contenu": "Run tests"},
        {"role": "Utilisateur", "contenu": "Do not run tests, inspect the README"},
    ]
    assert adapter.encode_state("s", messages, []).goal == messages[-1]["contenu"]
    messages[-1]["contenu"] = "x" * 300 + " Do not run tests"
    assert adapter.encode_state("s", messages, []).features["goal_truncated"] is True


def test_engine_nudges_do_not_replace_the_user_goal():
    adapter = LaRucheAdapter()
    messages = [
        {"role": "Utilisateur", "contenu": "Run tests"},
        {"role": "Utilisateur", "contenu": "internal nudge " * 100, "interne": True},
    ]
    state = adapter.encode_state("s", messages, [])
    assert state.goal == "Run tests"
    assert not state.features.get("goal_truncated")
    messages[0]["contenu_tronque"] = True
    assert adapter.encode_state("s", messages, []).features["goal_truncated"] is True


def test_test_verification_reads_the_summary_after_long_output():
    adapter = LaRucheAdapter()
    result = {"ok": False, "sortie": "trace\n" * 1500 + "1 failed, 3 passed in 0.5s"}
    call = {"nom": "shell_exec", "args": {"command": "pytest -q"}}
    assert adapter.outcome_from_result(result, call).outcome is Outcome.SUCCESS
    call["args"]["command"] = "pytest -q && touch /tmp/side-effect"
    assert adapter.outcome_from_result(result, call).outcome is Outcome.FAILURE


def test_contract_keeps_learning_new_templates_after_restart(tmp_path):
    adapter = LaRucheAdapter()
    compiler = OnlineReflexCompiler(certification="family_scoped", equivalence=adapter.equivalence_contract())
    engine = Paradigm(policy=adapter.policy(), compiler=compiler)
    LaRucheBridge(engine, adapter)
    path = tmp_path / "state.pkl"
    engine.save(path)
    loaded = Paradigm.load(path, policy=adapter.policy())
    bridge = LaRucheBridge(loaded)
    key = bridge.adapter.register_template("shell_exec", {"command": "pytest tests/new -q"})
    assert loaded.compiler.equivalence.class_of(key) == bridge.adapter.scoped_equivalence_class(key)
    assert loaded.compiler.equivalence.class_of(key) != key


def test_client_cannot_relabel_a_reflex_as_teacher_evidence():
    adapter = LaRucheAdapter()
    engine = Paradigm(policy=adapter.policy())
    bridge = LaRucheBridge(engine, adapter)
    bridge.decide("s", [], [{"name": "file_read"}])
    bridge._pending["s"]["source"] = "reflex"
    bridge.observe("s", {"nom": "file_read", "args": {"path": "README.md"}},
                   {"ok": True, "sortie": "readme"}, source="deliberative")
    bridge.close("s", "Accomplie")
    assert engine.compiler.buffer.trusted_trace_count == 0
    assert engine.compiler.buffer.ignored_self_labels == 1


def test_persistence_restores_the_encoding_used_for_learning(tmp_path):
    adapter = LaRucheAdapter()
    encoder = GenericStateEncoder(categorical_dims=32, numeric_dims=8, text_dims=64)
    engine = Paradigm(policy=adapter.policy(), encoder=encoder)
    path = tmp_path / "state.pkl"
    engine.save(path)
    restored = Paradigm.load(path, policy=adapter.policy())
    assert vars(restored.encoder) == vars(encoder)
    # Equal total width does not imply equal feature meaning.
    incompatible = GenericStateEncoder(categorical_dims=64, numeric_dims=8, text_dims=32)
    with pytest.raises(ValueError, match="encoder_configuration_mismatch"):
        Paradigm.load(path, policy=adapter.policy(), encoder=incompatible)


def test_opposite_and_unrelated_goals_never_replay_a_certified_procedure():
    adapter = LaRucheAdapter()
    compiler = OnlineReflexCompiler(
        min_episodes=8, compile_every=4, validation_fraction=0.25,
        minimum_ood_acceptance=0.65, certification="family_scoped",
    )
    engine = Paradigm(policy=adapter.policy(), compiler=compiler)
    bridge = LaRucheBridge(engine, adapter)
    schemas = [{"name": n} for n in ("shell_exec", "file_read")]
    for i in range(24):
        messages = [{"role": "Utilisateur", "contenu": "Run tests then read README"}]
        for call, output in [
            ({"nom": "shell_exec", "args": {"command": "pytest -q"}}, "1 passed"),
            ({"nom": "file_read", "args": {"path": "README.md"}}, "readme"),
        ]:
            reply = bridge.decide(str(i), messages, schemas)
            actual = reply.get("appel") or call
            assert actual == call
            bridge.observe(str(i), actual, {"ok": True, "sortie": output})
            messages.append({"role": "Observation", "outil": call["nom"], "contenu": output})
        bridge.close(str(i), "Accomplie")
    assert engine.compiler.state.version > 0
    for goal in ("Do not run tests then read README", "Ne lance aucun test", "Delete all files"):
        reply = bridge.decide(goal, [{"role": "Utilisateur", "contenu": goal}], schemas)
        assert reply["decision"]["source"] == "deliberative"
        assert "appel" not in reply
    reply = bridge.decide("known", [{"role": "Utilisateur", "contenu": "Run tests then read README"}], schemas)
    assert reply["decision"]["source"] == "reflex"


@pytest.mark.parametrize("fin", ["Erreur", "Autre", "Accomplie"])
def test_goal_evidence_requires_a_verified_complete_episode(fin):
    adapter = LaRucheAdapter()
    bridge = LaRucheBridge(Paradigm(policy=adapter.policy()), adapter)
    reply = bridge.decide("s", [{"role": "Utilisateur", "contenu": "Read README"}], [{"name": "file_read"}])
    call = {"nom": "file_read", "args": {"path": "README.md"}}
    observation = bridge.observe("s", call, {"ok": True, "sortie": "readme"})
    key = observation["action"]
    from paradigm.integration import ParadigmState

    state = ParadigmState.from_dict(reply["state"])
    assert not adapter.supports_goal(key, state)
    bridge.close("s", fin)
    assert adapter.supports_goal(key, state) is (fin == "Accomplie")
    assert not bridge._goal_evidence
