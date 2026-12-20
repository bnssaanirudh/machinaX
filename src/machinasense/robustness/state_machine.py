"""Drift-aware advisory state machine (C74): NORMAL, WATCH, DEGRADED, UNKNOWN, RECOVERY.

Deterministic hysteresis and reset behavior. NO auto-retrain, NO autonomous safety action.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class AdvisoryState(StrEnum):
    NORMAL = "NORMAL"
    WATCH = "WATCH"
    DEGRADED = "DEGRADED"
    UNKNOWN = "UNKNOWN"
    RECOVERY = "RECOVERY"


@dataclass
class AdvisorySignals:
    quality_ok: bool
    all_missing: bool
    shift_detected: bool
    abstained: bool
    evidence_stale: bool = False
    operator_reviewed_ok: bool = False


class DriftAdvisoryStateMachine:
    """Deterministic five-state advisory FSM with hysteresis and explicit no-actuation guard."""

    def __init__(self, *, recovery_cycles_required: int = 3, degraded_cycles_required: int = 2) -> None:
        self.state = AdvisoryState.NORMAL
        self.recovery_cycles_required = recovery_cycles_required
        self.degraded_cycles_required = degraded_cycles_required
        self._bad_streak = 0
        self._good_streak = 0
        self.history: list[dict[str, Any]] = []

    def reset(self) -> None:
        self.state = AdvisoryState.NORMAL
        self._bad_streak = 0
        self._good_streak = 0
        self.history.clear()

    def step(self, sig: AdvisorySignals) -> AdvisoryState:
        prev = self.state
        # Highest priority safety fallback: missing / stale / abstained -> UNKNOWN immediately
        if sig.all_missing or sig.evidence_stale or sig.abstained:
            self.state = AdvisoryState.UNKNOWN
            self._bad_streak = 0
            self._good_streak = 0
        elif (not sig.quality_ok) or sig.shift_detected:
            self._good_streak = 0
            self._bad_streak += 1
            if self.state == AdvisoryState.NORMAL:
                self.state = AdvisoryState.WATCH
            elif self._bad_streak >= self.degraded_cycles_required:
                self.state = AdvisoryState.DEGRADED
        else:
            # Clean, in-distribution, non-stale signal
            self._bad_streak = 0
            self._good_streak += 1
            if self.state in {AdvisoryState.DEGRADED, AdvisoryState.UNKNOWN}:
                self.state = AdvisoryState.RECOVERY
            elif self.state == AdvisoryState.WATCH:
                if self._good_streak >= self.recovery_cycles_required:
                    self.state = AdvisoryState.NORMAL
            elif self.state == AdvisoryState.RECOVERY and (
                self._good_streak >= self.recovery_cycles_required or sig.operator_reviewed_ok
            ):
                self.state = AdvisoryState.NORMAL

        self.history.append(
            {
                "from": prev.value,
                "to": self.state.value,
                "signals": {
                    "quality_ok": sig.quality_ok,
                    "all_missing": sig.all_missing,
                    "shift_detected": sig.shift_detected,
                    "abstained": sig.abstained,
                    "evidence_stale": sig.evidence_stale,
                    "operator_reviewed_ok": sig.operator_reviewed_ok,
                },
                "auto_retrain": False,
                "actuation": False,
            }
        )
        return self.state
