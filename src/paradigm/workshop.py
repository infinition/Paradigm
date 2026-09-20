"""Local, inspectable workshop experiment. No model provider or network required.

The learned policy chooses a navigation primitive from egocentric observations.
The BFS teacher also audits decisions, but its audit never authorizes a reflex.
Object selection, pickup and delivery remain deterministic orchestration.
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np
from sklearn.ensemble import ExtraTreesClassifier

from .reflex import CompiledReflex
from .runtime import ParadigmRuntime
from .certification import calibrate_threshold, certify_threshold
from .workshop_provider import WorkshopProvider

WIDTH, HEIGHT = 12, 10
MOVES = {"east": (1, 0), "south": (0, 1), "west": (-1, 0), "north": (0, -1)}
Point = tuple[int, int]


def valid(p: Point, walls: set[Point]) -> bool:
    return 0 <= p[0] < WIDTH and 0 <= p[1] < HEIGHT and p not in walls


def distances(goal: Point, walls: set[Point]) -> dict[Point, int]:
    result, queue = {goal: 0}, deque([goal])
    while queue:
        p = queue.popleft()
        for dx, dy in MOVES.values():
            q = p[0] + dx, p[1] + dy
            if valid(q, walls) and q not in result:
                result[q] = result[p] + 1
                queue.append(q)
    return result


def optimal_actions(p: Point, field: dict[Point, int]) -> list[str]:
    return [a for a, (dx, dy) in MOVES.items()
            if field.get((p[0] + dx, p[1] + dy), math.inf) == field.get(p, -1) - 1]


def features(p: Point, goal: Point, walls: set[Point]) -> np.ndarray:
    dx, dy = goal[0] - p[0], goal[1] - p[1]
    out = [dx / WIDTH, dy / HEIGHT, float(np.sign(dx)), float(np.sign(dy)),
           abs(dx) / WIDTH, abs(dy) / HEIGHT]
    for ox, oy in MOVES.values():
        for step in (1, 2, 3):
            out.append(float(not valid((p[0] + ox * step, p[1] + oy * step), walls)))
    for ox, oy in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
        out.append(float(not valid((p[0] + ox, p[1] + oy), walls)))
    return np.asarray(out, dtype=float)


def fingerprint(walls: set[Point]) -> str:
    return hashlib.sha256(json.dumps(sorted(walls)).encode()).hexdigest()[:12]


def sample_walls(rng: np.random.Generator) -> set[Point]:
    walls: set[Point] = set()
    for _ in range(int(rng.integers(2, 6))):
        x, y = int(rng.integers(2, WIDTH - 2)), int(rng.integers(1, HEIGHT - 2))
        horizontal = bool(rng.integers(2))
        for i in range(int(rng.integers(1, 4))):
            q = x + i if horizontal else x, y if horizontal else y + i
            if 1 <= q[0] < WIDTH - 1 and 1 <= q[1] < HEIGHT - 1:
                walls.add(q)
    return walls


def dataset(scenes: int, seed: int):
    rng = np.random.default_rng(seed)
    rows, labels, cases, layouts, cache = [], [], [], set(), {}
    for _ in range(scenes):
        walls = sample_walls(rng)
        layout = fingerprint(walls)
        layouts.add(layout)
        free = [p for p in np.ndindex(WIDTH, HEIGHT) if p not in walls]
        for _ in range(8):
            goal = free[int(rng.integers(len(free)))]
            field = distances(goal, walls)
            starts = [p for p in field if p != goal]
            for index in rng.choice(len(starts), min(10, len(starts)), replace=False):
                p = starts[index]
                actions = optimal_actions(p, field)
                # Prefer the axis with greater remaining distance when several paths are optimal.
                actions.sort(key=lambda a: -(MOVES[a][0] * (goal[0] - p[0])
                                             + MOVES[a][1] * (goal[1] - p[1])))
                rows.append(features(p, goal, walls))
                labels.append(actions[0])
                cases.append(set(actions))
                cache[(layout, p, goal)] = actions[0]
    return np.asarray(rows), np.asarray(labels), cases, layouts, cache


@dataclass(frozen=True)
class Memory:
    reflex: CompiledReflex
    threshold: float
    report: dict[str, Any]
    layouts: frozenset[str]
    cache: dict


class Workshop:
    def __init__(self):
        self.memory: Memory | None = None
        self.lock = threading.Lock()
        self.generation = 0
        self.training = False
        self.provider = WorkshopProvider()

    def status(self):
        memory = self.memory
        return {"trained": memory is not None, "training": self.training,
                "report": memory.report if memory else None}

    def reset(self):
        with self.lock:
            self.generation += 1
            self.memory = None
        return self.status()

    def train(self, scenes: int = 120):
        if isinstance(scenes, bool) or not isinstance(scenes, int) or not 20 <= scenes <= 320:
            raise ValueError("invalid_scenes")
        with self.lock:
            if self.training:
                raise ValueError("training_busy")
            self.training = True
            generation = self.generation
        try:
            start = time.perf_counter()
            x, y, _, layouts, cache = dataset(scenes, 4101)
            vx, _, allowed, validation_layouts, _ = dataset(45, 8202)
            if layouts & validation_layouts:
                raise RuntimeError("dataset_overlap")
            model = ExtraTreesClassifier(n_estimators=48, max_depth=19, min_samples_leaf=2,
                                         n_jobs=1, random_state=42)
            model.fit(x, y)
            probabilities = model.predict_proba(vx)
            confidence = probabilities.max(axis=1)
            predictions = model.classes_[probabilities.argmax(axis=1)]
            correct = np.asarray([p in a for p, a in zip(predictions, allowed)])
            calibration = calibrate_threshold(confidence, correct)
            threshold = calibration.threshold
            tx, _, test_allowed, test_layouts, _ = dataset(45, 8253)
            if test_layouts & (layouts | validation_layouts):
                raise RuntimeError("dataset_overlap")
            tp = model.predict_proba(tx)
            predictions = model.classes_[tp.argmax(axis=1)]
            correct = np.asarray([p in a for p, a in zip(predictions, test_allowed)])
            evidence = certify_threshold(tp.max(axis=1), correct, threshold)
            report = {"scenes": scenes, "samples": len(x), "validationScenes": 45,
                      "validationSamples": len(tx), "threshold": threshold,
                      "coverage": evidence.coverage, "accuracy": evidence.accuracy,
                      "lowerBound": evidence.lower_bound,
                      "trainingSeconds": time.perf_counter() - start,
                      "version": f"workshop-{scenes}-{hashlib.sha256(x.tobytes()).hexdigest()[:8]}",
                      "seed": 4101, "calibrationSeed": 8202, "validationSeed": 8253,
                      "promoted": evidence.certified, "calibrationCoverage": calibration.coverage}
            memory = Memory(CompiledReflex(model, name="workshop-navigation",
                                          metadata={"selection_feasible": evidence.certified}), threshold, report,
                            frozenset(layouts), cache)
            with self.lock:
                if generation != self.generation:
                    raise ValueError("training_cancelled")
                self.memory = memory
            return {"trained": True, "training": False, "report": report}
        finally:
            with self.lock:
                self.training = False

    @staticmethod
    def parse_scene(data: dict):
        def point(value):
            if not isinstance(value, list) or len(value) != 2 or any(type(v) is not int for v in value):
                raise ValueError("invalid_scene")
            result = tuple(value)
            if not valid(result, set()):
                raise ValueError("invalid_scene")
            return result
        wall_values = data.get("walls", [])
        if not isinstance(wall_values, list) or len(wall_values) > WIDTH * HEIGHT:
            raise ValueError("invalid_scene")
        walls = {point(p) for p in wall_values}
        p, goal = point(data.get("position")), point(data.get("goal"))
        if p in walls or goal in walls:
            raise ValueError("invalid_scene")
        return p, goal, walls

    def decide(self, data: dict, memory: Memory | None = None, snapshot: bool = False):
        p, goal, walls = self.parse_scene(data)
        mode = data.get("mode", "hybrid")
        if mode not in {"hybrid", "planner", "cache"}:
            raise ValueError("invalid_mode")
        caution = float(data.get("caution", 0))
        if not math.isfinite(caution) or not 0 <= caution <= 0.2:
            raise ValueError("invalid_caution")
        memory = memory if snapshot else self.memory
        start = time.perf_counter()
        source, reason, action, confidence = "planner", "untrained", None, 0.0
        layout = fingerprint(walls)
        field = None

        def deliberate(_features):
            nonlocal field
            field = distances(goal, walls)
            actions = optimal_actions(p, field)
            return actions[0] if actions else "unreachable"

        if p == goal:
            return {"action": "arrived", "source": "control", "position": list(p), "confidence": 1,
                    "reason": "arrived", "correct": True, "decisionMs": 0, "auditMs": 0, "path": []}
        if mode == "cache" and memory:
            action = memory.cache.get((layout, p, goal))
            source, reason = ("cache", "cache_hit") if action else ("planner", "cache_miss")
        elif mode == "hybrid" and memory:
            def action_valid(_features, candidate):
                dx, dy = MOVES[candidate]
                return valid((p[0]+dx, p[1]+dy), walls)

            runtime = ParadigmRuntime(memory.reflex, deliberate,
                                      confidence_threshold=min(1.01, memory.threshold+caution),
                                      action_validator=action_valid)
            prediction = runtime.decide(features(p, goal, walls),
                                        force_deliberation="loop" if data.get("repeated", False) else "")
            action, confidence = prediction.action, prediction.confidence
            source = "reflex" if prediction.accepted else "planner"
            reason = {"invalid_action": "blocked", "uncertified_reflex": "untrained"}.get(
                prediction.reason, prediction.reason or "confident")
        elif mode == "planner":
            reason = "planner_mode"
        # Only the fallback path consumes the teacher's solution to choose an action.
        if action is None:
            action = deliberate(None)
        usage = {"calls": 0, "tokens": 0, "errors": 0, "latencyMs": 0}
        if not snapshot and source == "planner" and action != "unreachable" and reason != "loop":
            allowed = [a for a, (dx, dy) in MOVES.items() if valid((p[0]+dx, p[1]+dy), walls)]
            llm_action, usage = self.provider.decide(
                {"position": list(p), "destination": list(goal), "walls": sorted(walls),
                 "width": WIDTH, "height": HEIGHT}, allowed)
            if llm_action is not None:
                action, source, reason = llm_action, "llm", "llm_decision"
            elif usage["errors"]:
                reason = "llm_recovery"
        decision_ms = (time.perf_counter() - start) * 1000
        audit_start = time.perf_counter()
        field = distances(goal, walls) if field is None else field
        correct = action in optimal_actions(p, field)
        path, q = [], p
        for _ in range(WIDTH * HEIGHT):
            options = optimal_actions(q, field)
            if not options:
                break
            dx, dy = MOVES[options[0]]
            q = q[0] + dx, q[1] + dy
            path.append(list(q))
        dx, dy = MOVES.get(action, (0, 0))
        return {"action": action, "source": source, "reason": reason, "confidence": confidence,
                "position": [p[0]+dx, p[1]+dy], "correct": correct,
                "decisionMs": decision_ms, "auditMs": (time.perf_counter()-audit_start)*1000,
                "llmUsage": usage,
                "path": path, "unseenLayout": bool(memory and layout not in memory.layouts),
                "threshold": min(1.01, memory.threshold+caution) if memory else None}

    def benchmark(self, count: int = 24):
        if type(count) is not int or not 1 <= count <= 40:
            raise ValueError("invalid_count")
        memory = self.memory
        if memory is None:
            raise ValueError("untrained")
        rng = np.random.default_rng(9303)
        missions = []
        while len(missions) < count:
            walls = sample_walls(rng)
            if fingerprint(walls) in memory.layouts:
                continue
            free = [p for p in np.ndindex(WIDTH, HEIGHT) if p not in walls]
            start = free[int(rng.integers(len(free)))]
            reachable = list(distances(start, walls))
            targets = [reachable[int(rng.integers(len(reachable)))] for _ in range(3)]
            missions.append((walls, start, targets))
        rows = []
        for mode in ("planner", "cache", "hybrid"):
            stats = {"mode": mode, "missions": count, "success": 0, "steps": 0, "reflex": 0,
                     "planner": 0, "cache": 0, "reflexCorrect": 0, "decisionMs": 0.0,
                     "auditMs": 0.0, "recoveries": 0}
            for walls, start, goals in missions:
                p, completed = start, True
                for goal in goals:
                    visits = {}
                    for _ in range(150):
                        if p == goal:
                            break
                        visits[p] = visits.get(p, 0) + 1
                        d = self.decide({"position": list(p), "goal": list(goal),
                                         "walls": [list(w) for w in walls], "mode": mode,
                                         "repeated": visits[p] > 1}, memory, snapshot=True)
                        stats["steps"] += 1
                        stats[d["source"]] += 1
                        stats["reflexCorrect"] += int(d["source"] == "reflex" and d["correct"])
                        stats["recoveries"] += int(d["reason"] == "loop")
                        stats["decisionMs"] += d["decisionMs"]
                        stats["auditMs"] += d["auditMs"]
                        p = tuple(d["position"])
                        if d["action"] == "unreachable":
                            break
                    if p != goal:
                        completed = False
                        break
                stats["success"] += int(completed)
            stats["coverage"] = stats["reflex"] / max(1, stats["steps"])
            stats["accuracy"] = stats["reflexCorrect"] / stats["reflex"] if stats["reflex"] else None
            rows.append(stats)
        return {"seed": 9303, "model": memory.report, "rows": rows,
                "protocol": "frozen-model-24-unseen-layouts-three-waypoints-v1"}
