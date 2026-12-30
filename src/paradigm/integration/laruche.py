from __future__ import annotations

import hashlib
import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .contract import DeliberateDecision, Outcome, ParadigmState, ReflexDecision, VerifiedOutcome
from .engine import Paradigm, ReflexPolicy

# LaRuche engine wire shapes (laruche-butinage): Message {role, contenu, outil?}, Appel {id, nom, args},
# ResultatOutil {ok, sortie, images, incertain}, Bilan.fin (FinDeVol variant name).

READ_ONLY_TOOLS = ("file_read", "read_extract", "file_list", "file_search", "lsp", "tool_search")
DEFAULT_SHELL_ALLOW = (
    r"^(python3? -m )?pytest(\s.*)?$",
    r"^cargo (test|check|build)(\s.*)?$",
    r"^npm (test|run test)(\s.*)?$",
    r"^go test(\s.*)?$",
)
FIN_SUCCESS = ("Accomplie",)
FIN_FAILURE = ("Erreur", "Plafond", "BoucleSterile", "Budget", "Escalade")


def _shell_argv(command: str, workspace: str | None = None) -> list[str] | None:
    """Parse one command and a small set of output-only decorations, never a script."""
    if re.search(r"[$`\n\r\\]", command):
        return None
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        words = list(lexer)
    except ValueError:
        return None
    if workspace and words[:3] == ["cd", workspace, "&&"]:
        words = words[3:]
    if ";" in words:
        index = words.index(";")
        suffix = words[index + 1:]
        if not suffix or suffix[0] != "echo" or any(re.search(r"[;&|<>()]", w) for w in suffix):
            return None
        words = words[:index]
    if "|" in words:
        index = words.index("|")
        suffix = words[index + 1:]
        if suffix != ["cat"] and not (
            len(suffix) == 2 and suffix[0] in {"head", "tail"} and re.fullmatch(r"-\d+", suffix[1])
        ) and not (
            len(suffix) == 3 and suffix[0] in {"head", "tail"}
            and suffix[1] == "-n" and suffix[2].isdigit()
        ):
            return None
        words = words[:index]
    if words[-3:] == ["2", ">&", "1"]:
        words = words[:-3]
    if not words or any(re.search(r"[;&|<>()]", w) for w in words):
        return None
    return words


def canonical_shell(command: str, workspace: str | None = None) -> str:
    """Preserve quoted argument contents while normalizing supported decorations."""
    words = _shell_argv(command, workspace)
    return shlex.join(words) if words is not None else command.strip()


def canonical_args(args: Any) -> str:
    return json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def action_key(nom: str, args: Any) -> str:
    """Stable label for a tool call: name plus a short hash of its canonical arguments."""
    digest = hashlib.blake2b(canonical_args(args).encode("utf-8"), digest_size=6).hexdigest()
    return f"{nom}#{digest}"


@dataclass(slots=True)
class LaRucheAdapter:
    """Translate LaRuche's engine shapes into the generic contract and back.

    Level 2 integration: a reflex may replay a whitelisted tool with the exact argument
    template it was validated with. Argument synthesis stays with the model. Tools outside
    the whitelist, shell commands outside the allowlist, and any call whose template is
    unknown deliberate by default.
    """

    # ``camera`` (native LaRuche tool: list, capture) is reflex-capable with its exact
    # validated template only; a capture is verified by the image it returns (run C1).
    reflex_tools: tuple[str, ...] = READ_ONLY_TOOLS + ("shell_exec", "camera", "task_complete", "mission_accomplie")
    shell_allow: tuple[str, ...] = DEFAULT_SHELL_ALLOW
    high_risk_tools: tuple[str, ...] = ("file_write", "file_edit", "git_push", "delegate", "computer", "browser")
    goal_chars: int = 200
    templates: dict[str, dict[str, Any]] = field(default_factory=dict)
    last_results: dict[str, dict[str, Any]] = field(default_factory=dict)

    # ----------------------------------------------------------- policy helpers

    def shell_command(self, args: Any) -> str | None:
        if isinstance(args, dict):
            for key in ("command", "cmd", "commande"):
                if isinstance(args.get(key), str):
                    return args[key].strip()
        return None

    def canonical_call(self, nom: str, args: Any, workspace: str | None = None) -> Any:
        """Arguments as the reflex would replay them."""
        if nom == "shell_exec" and isinstance(args, dict):
            cmd = self.shell_command(args)
            if cmd is not None:
                key = next(k for k in ("command", "cmd", "commande") if isinstance(args.get(k), str))
                return {**args, key: canonical_shell(cmd, workspace)}
        if nom in READ_ONLY_TOOLS and isinstance(args, dict) and workspace:
            # Bind the validated relative role to the current workspace at execution.
            # A file outside the workspace remains an exact, nonportable argument.
            root = Path(workspace).resolve()
            canonical = dict(args)
            for key in ("path", "file_path", "directory", "chemin"):
                value = args.get(key)
                if not isinstance(value, str) or value.startswith("workspace://"):
                    continue
                path = Path(value)
                path = path.resolve() if path.is_absolute() else (root / path).resolve()
                if path.is_relative_to(root):
                    canonical[key] = "workspace://" + path.relative_to(root).as_posix()
            return canonical
        return args

    def reflex_capable(self, nom: str, args: Any, workspace: str | None = None) -> bool:
        if nom not in self.reflex_tools or nom in self.high_risk_tools:
            return False
        if nom == "shell_exec":
            cmd = self.shell_command(self.canonical_call(nom, args, workspace))
            return bool(cmd) and _shell_argv(cmd) is not None and any(re.fullmatch(p, cmd) for p in self.shell_allow)
        return True

    # ------------------------------------------------------ behavioral equivalence

    TEST_EXECUTION = "TEST_EXECUTION"
    EQUIVALENCE_VERSION = "laruche-equivalence-2"

    def is_test_execution(self, key: str) -> bool:
        """An allowlisted test command that writes nothing: the guard hook's read-only rule
        (no file redirection, no tee; ``2>&1`` is not a file redirection) applied to the
        canonical template. Its postcondition is the test report the adapter already checks."""
        template = self.templates.get(key)
        if not template or template.get("nom") != "shell_exec":
            return False
        cmd = self.shell_command(template.get("args"))
        if not cmd or not any(re.fullmatch(p, cmd) for p in self.shell_allow):
            return False
        stripped = cmd.replace("2>&1", "")
        return not re.search(r">|\btee\b", stripped)

    def equivalence_class(self, key: str) -> str:
        # Retained for persisted version-1 bound methods and historical probes.
        return self.TEST_EXECUTION if self.is_test_execution(key) else key

    def scoped_equivalence_class(self, key: str) -> str:
        """Only pytest invocations with identical targets, options and execution context agree."""
        template = self.templates.get(key)
        if not template or template.get("nom") != "shell_exec":
            return key
        args = template.get("args")
        if not self.reflex_capable("shell_exec", args):
            return key
        words = _shell_argv(self.shell_command(args) or "")
        if words and words[:2] in (["python", "-m"], ["python3", "-m"]):
            words = words[2:]
        if not words or words[0] != "pytest":
            return key
        context = {k: v for k, v in args.items() if k not in {"command", "cmd", "commande"}}
        if words == ["pytest", "-q"] and not context:
            return self.TEST_EXECUTION
        return self.TEST_EXECUTION + ":" + canonical_args({"argv": words, "context": context})

    def equivalence_contract(self):
        """Minimal contract: one class, TEST_EXECUTION; every other key is literal. The
        classifier is a bound method, so the contract pickles with the adapter's templates."""
        from ..equivalence import EquivalenceContract

        return EquivalenceContract(version=self.EQUIVALENCE_VERSION, class_of=self.scoped_equivalence_class)

    def register_template(self, nom: str, args: Any) -> str:
        key = action_key(nom, args)
        self.templates.setdefault(key, {"nom": nom, "args": args})
        return key

    @staticmethod
    def context_key(state: ParadigmState) -> str:
        """Goal-conditioned evidence, invariant only to explicit workspace binding.

        Input geometry alone can accept opposite instructions. No lexical similarity
        or language heuristic is sufficient authorization for an unseen instruction.
        """
        context = canonical_args([state.domain, state.family, state.goal])
        return hashlib.sha256(context.encode("utf-8")).hexdigest()

    def supports_goal(self, action: str, state: ParadigmState) -> bool:
        return self.context_key(state) in self.templates.get(action, {}).get("verified_contexts", [])

    def verify_goal(self, action: str, state: ParadigmState) -> None:
        contexts = self.templates[action].setdefault("verified_contexts", [])
        key = self.context_key(state)
        if key not in contexts:
            contexts.append(key)

    def policy(self) -> ReflexPolicy:
        return ReflexPolicy(allowed_actions=tuple(re.escape(t) + r"#[0-9a-f]{12}" for t in self.reflex_tools), max_risk="low")

    # ----------------------------------------------------------- state encoding

    def encode_state(self, session: str, messages: list[dict[str, Any]], schemas: list[dict[str, Any]],
                     workspace: str | None = None) -> ParadigmState:
        instruction = next((m for m in reversed(messages)
                            if str(m.get("role", "")).lower() == "utilisateur" and not m.get("interne")), {})
        goal = str(instruction.get("contenu", ""))
        if workspace:
            goal = goal.replace(workspace, "workspace")
        goal_truncated = len(goal) > self.goal_chars or bool(instruction.get("contenu_tronque"))
        goal = goal[: self.goal_chars]
        observations = [m for m in messages if str(m.get("role", "")).lower() == "observation"]
        recent = tuple(str(m.get("outil") or "?") for m in observations[-3:])
        last = self.last_results.get(session)
        last_action = last["key"] if last else (recent[-1] if recent else None)
        if last is None:
            last_outcome = "none"
        elif last["incertain"]:
            last_outcome = "uncertain"
        else:
            last_outcome = "success" if last["ok"] else "failure"
        available = tuple(
            str(s.get("name") or (s.get("function") or {}).get("name") or "") for s in schemas
        )
        available = tuple(a for a in available if a)
        risk = "low"
        features: dict[str, Any] = {
            "consecutive_failures": int(last.get("consecutive_failures", 0)) if last else 0,
            "last_output_kind": ("image" if last.get("images") else last.get("output_kind", self._output_kind(last["sortie"]))) if last else "none",
        }
        if goal_truncated:
            features["goal_truncated"] = True
        return ParadigmState(
            domain="laruche",
            phase="start" if not observations else "after_tool",
            available_actions=available,
            goal=goal,
            last_action=last_action.split("#")[0] if last_action else None,
            last_outcome=last_outcome,
            recent_actions=recent,
            step=len(observations),
            features=features,
            risk=risk,
            family_hint=self.family_for(goal, last_action, last_outcome, features["last_output_kind"]),
            context_refs={"session": session},
        )

    @staticmethod
    def _output_kind(sortie: str) -> str:
        head = sortie[:800] + "\n" + sortie[-800:]
        for kind, pattern in (
            ("tests_failed", r"\b(FAILED|failed|AssertionError)\b"),
            ("missing_module", r"ModuleNotFoundError|No module named"),
            ("syntax_error", r"SyntaxError"),
            ("name_error", r"NameError"),
            ("import_error", r"ImportError"),
            ("not_found", r"No such file|not found|ENOENT"),
            ("tests_passed", r"\b(passed|ok)\b"),
        ):
            if re.search(pattern, head):
                return kind
        return "other"

    @staticmethod
    def family_for(goal: str, last_action: str | None, last_outcome: str, output_kind: str) -> str:
        """Behavior family: what just happened and how it went, not the goal text."""
        tool = (last_action or "start").split("#")[0]
        return f"laruche:{tool}:{last_outcome}:{output_kind}"

    # ------------------------------------------------------------ action side

    def to_appel(self, decision: ReflexDecision, workspace: str | None = None) -> dict[str, Any] | None:
        template = self.templates.get(decision.action)
        if template is None:
            return None
        args = template["args"]
        if isinstance(args, dict):
            args = dict(args)
            for key in ("path", "file_path", "directory", "chemin"):
                value = args.get(key)
                if isinstance(value, str) and value.startswith("workspace://"):
                    if not workspace:
                        return None
                    root = Path(workspace).resolve()
                    path = (root / value[len("workspace://"):]).resolve()
                    if not path.is_relative_to(root):
                        return None
                    args[key] = str(path)
        if not self.reflex_capable(template["nom"], args, workspace):
            return None
        return {"nom": template["nom"], "args": args}

    def action_from_appel(self, appel: dict[str, Any], workspace: str | None = None) -> tuple[str, bool]:
        """Label for an executed call and whether that call is reflex-capable at all."""
        nom, args = str(appel.get("nom")), appel.get("args", {})
        capable = self.reflex_capable(nom, args, workspace)
        canon = self.canonical_call(nom, args, workspace) if capable else args
        key = self.register_template(nom, canon) if capable else action_key(nom, canon)
        return key, capable

    TEST_REPORT = re.compile(r"\b\d+ (passed|failed|error|errors)\b|\bno tests ran\b|FAILED|PASSED")

    def outcome_from_result(self, result: dict[str, Any], appel: dict[str, Any] | None = None, workspace: str | None = None) -> VerifiedOutcome:
        """Step-level verification from the tool result.

        ``incertain`` is UNKNOWN. For an allowlisted diagnostic test command the verdict is
        the report, not the exit code: a test run that reports failures executed correctly
        and is a verified observation; a test command that produced no report (interpreter
        missing, syntax error in the command) is UNKNOWN. For every other call ``ok`` is
        SUCCESS and anything else FAILURE.
        """
        if result.get("incertain"):
            return VerifiedOutcome.unknown("laruche:ResultatOutil", incertain=True)
        if appel is not None and str(appel.get("nom")) == "camera":
            args = appel.get("args") if isinstance(appel.get("args"), dict) else {}
            if str(args.get("action", "capture")) == "capture":
                # The postcondition of a capture is the image it returns, not its ok flag.
                images = int(result.get("images", 0) or 0)
                if result.get("ok") and images >= 1:
                    return VerifiedOutcome.success("laruche:camera_image", images=images)
                return VerifiedOutcome.failure("laruche:camera_image", images=images) if result.get("ok") else VerifiedOutcome.failure("laruche:ResultatOutil")
        if appel is not None and str(appel.get("nom")) == "shell_exec":
            cmd = self.shell_command(self.canonical_call("shell_exec", appel.get("args", {}), workspace))
            if cmd and self.reflex_capable("shell_exec", appel.get("args", {}), workspace):
                if self.TEST_REPORT.search(str(result.get("sortie", ""))):
                    return VerifiedOutcome.success("laruche:test_report", exit_ok=bool(result.get("ok")))
                return VerifiedOutcome.unknown("laruche:test_report", reason="no test report in output")
        if result.get("ok"):
            return VerifiedOutcome.success("laruche:ResultatOutil")
        return VerifiedOutcome.failure("laruche:ResultatOutil")

    def outcome_from_fin(self, fin: str) -> VerifiedOutcome:
        """Episode verdict from the mission end: only a verified Accomplie is SUCCESS."""
        if fin in FIN_SUCCESS:
            return VerifiedOutcome.success("laruche:ControleMission", fin=fin)
        if fin in FIN_FAILURE:
            return VerifiedOutcome.failure("laruche:FinDeVol", fin=fin)
        return VerifiedOutcome.unknown("laruche:FinDeVol", fin=fin)

    def remember_result(self, session: str, key: str, result: dict[str, Any]) -> None:
        prev = self.last_results.get(session)
        failures = 0 if result.get("ok") else (int(prev.get("consecutive_failures", 0)) + 1 if prev else 1)
        self.last_results[session] = {
            "key": key,
            "ok": bool(result.get("ok")),
            "incertain": bool(result.get("incertain")),
            "sortie": str(result.get("sortie", ""))[:800],
            "output_kind": self._output_kind(str(result.get("sortie", ""))),
            "images": int(result.get("images", 0) or 0),
            "consecutive_failures": failures,
        }

    def forget_session(self, session: str) -> None:
        self.last_results.pop(session, None)


class LaRucheBridge:
    """Session-aware glue between the wire protocol and one Paradigm engine."""

    def __init__(self, engine: Paradigm, adapter: LaRucheAdapter | None = None) -> None:
        self.adapter = adapter or LaRucheAdapter()
        self.engine = engine
        self.engine.action_templates.update(self.adapter.templates)
        self.adapter.templates = self.engine.action_templates
        contract = getattr(self.engine.compiler, "equivalence", None)
        owner = getattr(getattr(contract, "class_of", None), "__self__", None)
        if isinstance(owner, LaRucheAdapter):
            owner.templates = self.engine.action_templates
        self._pending: dict[str, dict[str, Any]] = {}
        self._goal_evidence: dict[str, list[tuple[str, ParadigmState]]] = {}

    def decide(self, session: str, messages: list[dict[str, Any]], schemas: list[dict[str, Any]], workspace: str | None = None) -> dict[str, Any]:
        with self.engine.episode_session(session):
            return self._decide(session, messages, schemas, workspace)

    def _decide(self, session: str, messages: list[dict[str, Any]], schemas: list[dict[str, Any]], workspace: str | None = None) -> dict[str, Any]:
        state = self.adapter.encode_state(session, messages, schemas, workspace=workspace)
        if workspace:
            state.context_refs["workspace"] = workspace
        def validate(action):
            if state.features.get("goal_truncated"):
                return "incomplete_goal"
            proposed = ReflexDecision(action=action)
            if self.adapter.to_appel(proposed, workspace) is None:
                return "no_argument_template"
            if not self.adapter.supports_goal(action, state):
                return "unverified_goal_context"
            previous = self.adapter.last_results.get(session)
            if previous and previous["key"] == action:
                return "repeated_reflex_action"
            return None

        decision = self.engine.decide(state, action_validator=validate)
        payload: dict[str, Any] = {"decision": decision.to_dict(), "state": state.to_dict()}
        if isinstance(decision, ReflexDecision):
            appel = self.adapter.to_appel(decision, workspace)
            if appel is None:
                # Trusted label without a template cannot be executed: deliberate instead.
                decision = DeliberateDecision(reason="no_argument_template", family=decision.family, trust_status="active", proposed_action=decision.action)
                payload["decision"] = decision.to_dict()
            else:
                payload["appel"] = appel
        self._pending[session] = {"state": state, "source": decision.source, "observed": 0}
        return payload

    def observe(self, session: str, appel: dict[str, Any], result: dict[str, Any], *, source: str | None = None, usage: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.engine.episode_session(session):
            return self._observe(session, appel, result, source=source, usage=usage)

    def _observe(self, session: str, appel: dict[str, Any], result: dict[str, Any], *, source: str | None = None, usage: dict[str, Any] | None = None) -> dict[str, Any]:
        pending = self._pending.get(session)
        if pending is None:
            # No decision was asked for this call (should not happen through the bridge):
            # record it for telemetry only, never as evidence.
            state = self.adapter.encode_state(session, [], [])
            pending = {"state": state, "source": "deliberative", "observed": 1}
        state = pending["state"]
        # A lost response or a client override must never turn a reflex into its own teacher.
        src = "reflex" if pending["source"] == "reflex" else (source or pending["source"])
        first_of_batch = pending.get("observed", 0) == 0
        pending["observed"] = pending.get("observed", 0) + 1
        workspace = state.context_refs.get("workspace")
        key, capable = self.adapter.action_from_appel(appel, workspace)
        outcome = self.adapter.outcome_from_result(result, appel, workspace)
        metadata: dict[str, Any] = {}
        if usage and first_of_batch:
            metadata["llm_input_tokens"] = int(usage.get("entree", 0))
            metadata["llm_output_tokens"] = int(usage.get("sortie", 0))
            metadata["llm_tokens"] = metadata["llm_input_tokens"] + metadata["llm_output_tokens"]
            metadata["llm_latency_ms"] = float(usage.get("latency_ms", 0.0))
        # One decision per state. A model response carrying several tool calls yields one
        # teacher decision (the first call); the others are telemetry only. A call whose
        # arguments a reflex may never replay is likewise never a reflex label.
        if not capable or not first_of_batch:
            reason = "not_reflex_capable" if not capable else "batched_call"
            outcome = VerifiedOutcome(Outcome.UNKNOWN, {"reason": reason, **outcome.evidence}, outcome.verifier)
        if self.engine.mode != "off" and src == "deliberative" and outcome.outcome is Outcome.SUCCESS and not state.features.get("goal_truncated"):
            self._goal_evidence.setdefault(session, []).append((key, state))
        rec = self.engine.observe(state, key, outcome, source=src, metadata=metadata)
        self.adapter.remember_result(session, key, result)
        rec.update({"action": key, "reflex_capable": capable, "first_of_batch": first_of_batch})
        return rec

    def close(self, session: str, fin: str) -> dict[str, Any]:
        with self.engine.episode_session(session, close=True):
            self._pending.pop(session, None)
            self.adapter.forget_session(session)
            outcome = self.adapter.outcome_from_fin(fin)
            evidence = self._goal_evidence.pop(session, [])
            if self.engine.mode != "off" and outcome.outcome is Outcome.SUCCESS:
                for action, state in evidence:
                    self.adapter.verify_goal(action, state)
            return self.engine.close_episode(outcome)
