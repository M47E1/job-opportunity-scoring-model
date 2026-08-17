#!/usr/bin/env python3
"""Validate and calculate the interval-based job opportunity score v2."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "job-opportunity-score-input/2.0"

DIMENSIONS: dict[str, dict[str, int]] = {
    "fit": {
        "core_task_fit": 30,
        "direct_evidence": 25,
        "domain_technical": 20,
        "cross_functional_delivery": 15,
        "scope_narrative": 10,
    },
    "opportunity": {
        "role_scope": 20,
        "ai_scientific_centrality": 20,
        "team_manager": 15,
        "career_capital": 20,
        "comp_equity": 15,
        "location_lifestyle": 10,
    },
    "actionability": {
        "verified_hc": 30,
        "channel_access": 25,
        "ats_positioning": 20,
        "timing_freshness": 15,
        "competition": 10,
    },
}

PRIORITY_WEIGHTS = {
    "fit": 0.35,
    "opportunity": 0.40,
    "actionability": 0.25,
}

GATE_STATUSES = {"Pass", "Stretch", "Fail", "Unknown"}
LEVELS = {"High", "Medium", "Low"}


class ScoreInputError(ValueError):
    """Raised when the scoring input violates the v2 contract."""


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_point(value: Any, field: str) -> float:
    if not _is_number(value) or not math.isfinite(float(value)):
        raise ScoreInputError(f"{field} must be a finite number from 0 to 100")
    number = float(value)
    if not 0 <= number <= 100:
        raise ScoreInputError(f"{field} must be between 0 and 100")
    return number


def _parse_value(value: Any, field: str) -> tuple[float, float, str]:
    if value is None:
        return 0.0, 100.0, "unknown"
    if _is_number(value):
        point = _validate_point(value, field)
        return point, point, "point"
    if isinstance(value, dict):
        if set(value) != {"min", "max"}:
            raise ScoreInputError(f"{field} interval must contain exactly min and max")
        lower = _validate_point(value["min"], f"{field}.min")
        upper = _validate_point(value["max"], f"{field}.max")
        if lower > upper:
            raise ScoreInputError(f"{field}.min cannot exceed {field}.max")
        return lower, upper, "interval"
    raise ScoreInputError(f"{field} must be a number, a min/max object, or null")


def _round_score(value: float) -> int:
    return int(math.floor(value + 0.5))


def _calculate_block(
    payload: dict[str, Any], block: str
) -> tuple[dict[str, int], tuple[float, float], list[str], list[str]]:
    expected = DIMENSIONS[block]
    data = payload.get(block)
    if not isinstance(data, dict):
        raise ScoreInputError(f"{block} must be an object")

    missing_keys = set(expected) - set(data)
    extra_keys = set(data) - set(expected)
    if missing_keys:
        raise ScoreInputError(f"{block} is missing: {', '.join(sorted(missing_keys))}")
    if extra_keys:
        raise ScoreInputError(f"{block} has unsupported keys: {', '.join(sorted(extra_keys))}")

    lower_total = 0.0
    upper_total = 0.0
    unknown_fields: list[str] = []
    interval_fields: list[str] = []
    for key, weight in expected.items():
        lower, upper, kind = _parse_value(data[key], f"{block}.{key}")
        lower_total += lower * weight / 100
        upper_total += upper * weight / 100
        if kind == "unknown":
            unknown_fields.append(f"{block}.{key}")
        elif kind == "interval":
            interval_fields.append(f"{block}.{key}")

    return (
        {"min": _round_score(lower_total), "max": _round_score(upper_total)},
        (lower_total, upper_total),
        unknown_fields,
        interval_fields,
    )


def _band(value: int) -> str:
    if value >= 75:
        return "75-100"
    if value >= 65:
        return "65-74"
    if value >= 55:
        return "55-64"
    return "0-54"


def _recommend(gate: str, score_min: int, score_max: int) -> str:
    if gate == "Fail":
        return "stop_unless_user_accepts_explicit_exception"
    if gate == "Unknown":
        return "verify_gate_or_hc_before_high_effort"
    if gate == "Stretch":
        if score_max >= 75:
            return "strategic_stretch_with_direct_channel_and_evidence"
        return "low_cost_attempt_or_watch"
    if score_min >= 75:
        return "tailor_now"
    if score_max < 55:
        return "archive_or_watch"
    if score_min >= 65:
        return "priority_outreach"
    if score_max >= 75:
        return "verify_uncertainty_before_high_effort"
    return "low_cost_or_warm_channel"


def calculate(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ScoreInputError(f"schema_version must be {SCHEMA_VERSION!r}")
    job_id = payload.get("job_id")
    if not isinstance(job_id, str) or not job_id.strip():
        raise ScoreInputError("job_id must be a non-empty string")

    gate = payload.get("gate")
    if not isinstance(gate, dict):
        raise ScoreInputError("gate must be an object")
    if set(gate) != {"status", "reasons"}:
        raise ScoreInputError("gate must contain exactly status and reasons")
    gate_status = gate["status"]
    if gate_status not in GATE_STATUSES:
        raise ScoreInputError(f"gate.status must be one of {sorted(GATE_STATUSES)}")
    if not isinstance(gate["reasons"], list) or not all(
        isinstance(item, str) and item.strip() for item in gate["reasons"]
    ):
        raise ScoreInputError("gate.reasons must be a list of non-empty strings")

    confidence = payload.get("confidence")
    effort = payload.get("effort")
    if confidence not in LEVELS:
        raise ScoreInputError(f"confidence must be one of {sorted(LEVELS)}")
    if effort not in LEVELS:
        raise ScoreInputError(f"effort must be one of {sorted(LEVELS)}")

    scores: dict[str, dict[str, int]] = {}
    raw_scores: dict[str, tuple[float, float]] = {}
    unknown_fields: list[str] = []
    interval_fields: list[str] = []
    for block in DIMENSIONS:
        score, raw_score, unknown, intervals = _calculate_block(payload, block)
        scores[block] = score
        raw_scores[block] = raw_score
        unknown_fields.extend(unknown)
        interval_fields.extend(intervals)

    priority_min = _round_score(
        sum(raw_scores[name][0] * weight for name, weight in PRIORITY_WEIGHTS.items())
    )
    priority_max = _round_score(
        sum(raw_scores[name][1] * weight for name, weight in PRIORITY_WEIGHTS.items())
    )
    min_band = _band(priority_min)
    max_band = _band(priority_max)

    return {
        "schema_version": "job-opportunity-score-result/2.0",
        "job_id": job_id,
        "gate": gate,
        "scores": scores,
        "priority": {
            "min": priority_min,
            "max": priority_max,
            "band": min_band if min_band == max_band else f"{min_band}..{max_band}",
        },
        "confidence": confidence,
        "effort": effort,
        "recommended_action": _recommend(gate_status, priority_min, priority_max),
        "unknown_fields": unknown_fields,
        "interval_fields": interval_fields,
        "model_note": "Decision aid, not an admission-probability estimate.",
    }


def _load_payload(path: str) -> dict[str, Any]:
    raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8-sig")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ScoreInputError("top-level JSON value must be an object")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="Input JSON path, or - for stdin")
    parser.add_argument("--compact", action="store_true", help="Emit compact JSON")
    args = parser.parse_args()
    try:
        result = calculate(_load_payload(args.input))
    except (OSError, json.JSONDecodeError, ScoreInputError) as exc:
        print(f"score_job: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=None if args.compact else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
