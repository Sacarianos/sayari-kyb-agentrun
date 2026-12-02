"""The sequential runner's session-limit handling."""

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "run_sequential", Path(__file__).parents[1] / "scripts" / "run_sequential.py"
)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)

# Denso's real error, 2026-12-02 (run 01a2385d-4b15-7ca1-9757-ba7800bcaec3).
DENSO = "claude-agent: You've hit your session limit · resets 4:30pm (America/La_Paz)"


def test_reset_later_today():
    now = datetime(2026, 12, 2, 19, 0, tzinfo=UTC)  # 15:00 in La Paz (UTC-4)
    reset = runner.limit_reset(DENSO, now)
    assert reset.astimezone(UTC) == datetime(2026, 12, 2, 20, 30, tzinfo=UTC)


def test_reset_already_past_means_tomorrow():
    now = datetime(2026, 12, 2, 21, 0, tzinfo=UTC)  # 17:00 in La Paz
    reset = runner.limit_reset(DENSO, now)
    assert reset.astimezone(UTC) == datetime(2026, 12, 3, 20, 30, tzinfo=UTC)


def test_other_failures_are_not_a_limit():
    now = datetime(2026, 12, 2, 19, 0, tzinfo=UTC)
    assert runner.limit_reset("run_failed: 402 billing_error", now) is None
    assert runner.limit_reset(None, now) is None


def test_hour_only_and_am():
    now = datetime(2026, 12, 2, 1, 0, tzinfo=UTC)
    reset = runner.limit_reset("You've hit your session limit · resets 2am (UTC)", now)
    assert reset.astimezone(UTC) == datetime(2026, 12, 2, 2, 0, tzinfo=UTC)
