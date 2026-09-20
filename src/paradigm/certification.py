"""Selective evidence for a fixed policy, separate from training and calibration.

Wilson bounds summarize sample-level binomial evidence. Correlated trajectories
and distribution shift require additional evaluation; these are not safety proofs.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


def wilson_lower(successes: int, total: int) -> float:
    if not 0 <= successes <= total:
        raise ValueError("invalid_counts")
    if total == 0:
        return 0.0
    z, p = 1.96, successes / total
    return (p + z*z/(2*total) - z*math.sqrt(p*(1-p)/total + z*z/(4*total*total))) / (1+z*z/total)


@dataclass(frozen=True)
class SelectiveEvidence:
    threshold: float
    total: int
    accepted: int
    correct: int
    coverage: float
    accuracy: float | None
    lower_bound: float
    certified: bool


def certify_threshold(confidence, correct, threshold: float, *, minimum_support: int = 60,
                      quality_floor: float = 0.97) -> SelectiveEvidence:
    confidence = np.asarray(confidence, dtype=float)
    correct = np.asarray(correct, dtype=bool)
    if confidence.ndim != 1 or confidence.shape != correct.shape or not len(confidence):
        raise ValueError("invalid_evidence")
    if not np.isfinite(confidence).all() or np.any((confidence < 0) | (confidence > 1)):
        raise ValueError("invalid_confidence")
    if not math.isfinite(threshold) or not 0 <= quality_floor <= 1 or minimum_support < 1:
        raise ValueError("invalid_criteria")
    mask = confidence >= threshold
    n, k = int(mask.sum()), int(correct[mask].sum())
    lower = wilson_lower(k, n)
    return SelectiveEvidence(threshold, len(confidence), n, k, n/len(confidence),
                             k/n if n else None, lower, n >= minimum_support and lower >= quality_floor)


def calibrate_threshold(confidence, correct, *, minimum_support: int = 60,
                        quality_floor: float = 0.98) -> SelectiveEvidence:
    """Select on calibration data. Re-certify on untouched groups before promotion."""
    for value in np.arange(0.65, 1.001, 0.01):
        evidence = certify_threshold(confidence, correct, float(value),
                                     minimum_support=minimum_support, quality_floor=quality_floor)
        if evidence.certified:
            return evidence
    return certify_threshold(confidence, correct, 1.01, minimum_support=minimum_support,
                             quality_floor=quality_floor)
