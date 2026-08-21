#!/usr/bin/env python3
"""Validate and calculate job opportunity scores (v2 and balanced MNVP v3)."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any


V2_SCHEMA_VERSION = "job-opportunity-score-input/2.0"
V3_SCHEMA_VERSION = "job-opportunity-score-input/3.0"
SCHEMA_VERSION = V2_SCHEMA_VERSION  # Backwards-compatible public constant.

V2_DIMENSIONS: dict[str, dict[str, int]] = {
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
DIMENSIONS = V2_DIMENSIONS  # Backwards-compatible public constant.

PRIORITY_WEIGHTS = {
    "fit": 0.35,
    "opportunity": 0.40,
    "actionability": 0.25,
}

V3_DIMENSIONS: dict[str, dict[str, int]] = {
    "M": {
        "core_task_fit": 35,
        "direct_evidence": 30,
        "domain_technical": 15,
        "cross_functional_delivery": 10,
        "scope_narrative": 10,
    },
    "N": {
        "ai_product_centrality": 30,
        "workflow_reconstruction": 25,
        "data_evaluation_loop": 20,
        "agent_actionability": 15,
        "ai_native_operations": 10,
    },
    "V": {
        "role_scope": 25,
        "career_capital": 25,
        "team_manager": 20,
        "comp_equity": 15,
        "company_customer_reality": 10,
        "location_lifestyle": 5,
    },
    "P": {
        "current_hc_freshness": 30,
        "channel_access": 25,
        "ats_positioning": 20,
        "material_readiness": 15,
        "competition": 10,
    },
}

V3_PRIORITY_WEIGHTS = {"M": 0.35, "N": 0.15, "V": 0.30, "P": 0.20}
CRITICAL_CHECKS = (
    "complete_jd",
    "current_fulltime_hc",
    "recent_active_hc",
    "candidate_eligibility",
    "deduplicated",
)
BOOLEAN_CRITICAL_CHECKS = ("complete_jd", "candidate_eligibility", "deduplicated")
RECENT_HC_FIELDS = (
    "status",
    "observed_at",
    "max_age_days",
    "fulltime_basis",
    "inactive_signals",
    "non_fulltime_signals",
)
RFC3339_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$"
)

GATE_STATUSES = {"Pass", "Stretch", "Fail", "Unknown"}
LEVELS = {"High", "Medium", "Low"}


class ScoreInputError(ValueError):
    """Raised when the scoring input violates a supported scoring contract."""


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _validate_point(value: Any, field: str) -> Decimal:
    if not _is_number(value):
        raise ScoreInputError(f"{field} must be a finite number from 0 to 100")
    number = value if isinstance(value, Decimal) else Decimal(str(value))
    if not number.is_finite():
        raise ScoreInputError(f"{field} must be a finite number from 0 to 100")
    if not Decimal(0) <= number <= Decimal(100):
        raise ScoreInputError(f"{field} must be between 0 and 100")
    return number


def _parse_value(value: Any, field: str) -> tuple[float, float, str]:
    if value is None:
        return 0.0, 100.0, "unknown"
    if _is_number(value):
        point = float(_validate_point(value, field))
        return point, point, "point"
    if isinstance(value, dict):
        if set(value) != {"min", "max"}:
            raise ScoreInputError(f"{field} interval must contain exactly min and max")
        lower = float(_validate_point(value["min"], f"{field}.min"))
        upper = float(_validate_point(value["max"], f"{field}.max"))
        if lower > upper:
            raise ScoreInputError(f"{field}.min cannot exceed {field}.max")
        return lower, upper, "interval"
    raise ScoreInputError(f"{field} must be a number, a min/max object, or null")


def _round_score(value: float) -> int:
    return int(math.floor(value + 0.5))


def _round_fraction_half_up(value: Fraction) -> int:
    """Round a non-negative exact rational using ROUND_HALF_UP semantics."""
    if value < 0:
        raise ValueError("score values cannot be negative")
    whole, remainder = divmod(value.numerator, value.denominator)
    return whole + int(remainder * 2 >= value.denominator)


def _calculate_block(
    payload: dict[str, Any], block: str, dimensions: dict[str, dict[str, int]] = V2_DIMENSIONS
) -> tuple[dict[str, int], tuple[float, float], list[str], list[str]]:
    expected = dimensions[block]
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


def _validate_job_id(payload: dict[str, Any], *, stable: bool = False) -> str:
    job_id = payload.get("job_id")
    if not isinstance(job_id, str) or not job_id.strip():
        raise ScoreInputError("job_id must be a non-empty string")
    if stable and job_id != job_id.strip():
        raise ScoreInputError("job_id must not have leading or trailing whitespace")
    return job_id


def calculate_v2(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("schema_version") != V2_SCHEMA_VERSION:
        raise ScoreInputError(f"schema_version must be {V2_SCHEMA_VERSION!r}")
    job_id = _validate_job_id(payload)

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
    for block in V2_DIMENSIONS:
        score, raw_score, unknown, intervals = _calculate_block(
            payload, block, V2_DIMENSIONS
        )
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


def _calculate_v3_dimension(
    payload: dict[str, Any], dimension: str
) -> tuple[int, list[str]]:
    expected = V3_DIMENSIONS[dimension]
    data = payload.get(dimension)
    if not isinstance(data, dict):
        raise ScoreInputError(f"{dimension} must be an object")
    missing_keys = set(expected) - set(data)
    extra_keys = set(data) - set(expected)
    if missing_keys:
        raise ScoreInputError(f"{dimension} is missing: {', '.join(sorted(missing_keys))}")
    if extra_keys:
        raise ScoreInputError(
            f"{dimension} has unsupported keys: {', '.join(sorted(extra_keys))}"
        )

    total = Fraction(0)
    unknown_fields: list[str] = []
    for key, weight in expected.items():
        value = data[key]
        field = f"{dimension}.{key}"
        if value is None:
            # v3 deliberately uses a neutral point instead of an uncertainty range.
            point = Decimal("50")
            unknown_fields.append(field)
        else:
            point = _validate_point(value, field)
        total += Fraction(point) * weight / 100
    return _round_fraction_half_up(total), unknown_fields


def _parse_timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ScoreInputError(f"{field} must be a non-empty RFC 3339 timestamp")
    if not RFC3339_PATTERN.fullmatch(value):
        raise ScoreInputError(f"{field} must use strict RFC 3339 date-time syntax")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ScoreInputError(f"{field} must be an RFC 3339 timestamp") from exc
    if parsed.tzinfo is None:
        raise ScoreInputError(f"{field} must include a timezone")
    return parsed


def _validate_signal_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item.strip() for item in value
    ):
        raise ScoreInputError(f"{field} must be a list of non-empty strings")
    return value


def _validate_critical_checks(
    payload: dict[str, Any], verified_at: datetime
) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
    checks = payload.get("critical_checks")
    if not isinstance(checks, dict):
        raise ScoreInputError("critical_checks must be an object")
    missing = set(CRITICAL_CHECKS) - set(checks)
    extra = set(checks) - set(CRITICAL_CHECKS)
    if missing:
        raise ScoreInputError(f"critical_checks is missing: {', '.join(sorted(missing))}")
    if extra:
        raise ScoreInputError(
            f"critical_checks has unsupported keys: {', '.join(sorted(extra))}"
        )
    for name in (*BOOLEAN_CRITICAL_CHECKS, "current_fulltime_hc"):
        value = checks[name]
        if value is not None and not isinstance(value, bool):
            raise ScoreInputError(f"critical_checks.{name} must be true, false, or null")

    recent = checks["recent_active_hc"]
    recent_valid = False
    recent_failure = False
    recent_reason = "recent active HC evidence is missing"
    recent_age_days: float | None = None
    if recent is not None:
        if not isinstance(recent, dict) or set(recent) != set(RECENT_HC_FIELDS):
            raise ScoreInputError(
                "critical_checks.recent_active_hc must contain exactly "
                + ", ".join(RECENT_HC_FIELDS)
            )
        status = recent["status"]
        if status not in {"active", "inactive", "unknown"}:
            raise ScoreInputError(
                "critical_checks.recent_active_hc.status must be active, inactive, or unknown"
            )
        observed_at = _parse_timestamp(
            recent["observed_at"], "critical_checks.recent_active_hc.observed_at"
        )
        if observed_at > verified_at:
            raise ScoreInputError(
                "critical_checks.recent_active_hc.observed_at cannot be after verified_at"
            )
        max_age_days = recent["max_age_days"]
        if (
            not isinstance(max_age_days, int)
            or isinstance(max_age_days, bool)
            or not 1 <= max_age_days <= 14
        ):
            raise ScoreInputError(
                "critical_checks.recent_active_hc.max_age_days must be an integer from 1 to 14"
            )
        fulltime_basis = recent["fulltime_basis"]
        if fulltime_basis is not None and not (
            isinstance(fulltime_basis, str) and fulltime_basis.strip()
        ):
            raise ScoreInputError(
                "critical_checks.recent_active_hc.fulltime_basis must be a non-empty string or null"
            )
        inactive_signals = _validate_signal_list(
            recent["inactive_signals"],
            "critical_checks.recent_active_hc.inactive_signals",
        )
        non_fulltime_signals = _validate_signal_list(
            recent["non_fulltime_signals"],
            "critical_checks.recent_active_hc.non_fulltime_signals",
        )
        recent_age_days = (verified_at - observed_at).total_seconds() / 86400
        recent_failure = (
            status == "inactive" or bool(inactive_signals) or bool(non_fulltime_signals)
        )
        recent_valid = (
            status == "active"
            and recent_age_days <= max_age_days
            and isinstance(fulltime_basis, str)
            and bool(fulltime_basis.strip())
            and not recent_failure
        )
        if recent_failure:
            recent_reason = "recent evidence contains inactive or non-full-time conflict"
        elif status != "active":
            recent_reason = "recent HC status is not active"
        elif recent_age_days > max_age_days:
            recent_reason = "recent active HC evidence is older than max_age_days"
        elif not fulltime_basis:
            recent_reason = "recent active HC evidence has no full-time basis"
        else:
            recent_reason = "recent active HC evidence accepted for shortlist only"

    current = checks["current_fulltime_hc"]
    if current is False:
        hc_evidence = {
            "status": "fail",
            "mode": None,
            "reason": "current full-time HC is explicitly false",
        }
    elif recent_failure:
        hc_evidence = {"status": "fail", "mode": None, "reason": recent_reason}
    elif current is True:
        hc_evidence = {
            "status": "pass",
            "mode": "current",
            "reason": "current full-time HC explicitly verified",
        }
    elif recent_valid:
        hc_evidence = {
            "status": "pass",
            "mode": "recent_active",
            "reason": recent_reason,
            "age_days": round(recent_age_days, 6),
        }
    else:
        hc_evidence = {"status": "unknown", "mode": None, "reason": recent_reason}

    unknown = [
        f"critical_checks.{name}"
        for name in BOOLEAN_CRITICAL_CHECKS
        if checks[name] is None
    ]
    if hc_evidence["status"] == "unknown":
        unknown.append("critical_checks.current_fulltime_hc_or_recent_active_hc")
    return checks, unknown, hc_evidence


def _v3_gate(
    payload: dict[str, Any], checks: dict[str, Any], hc_evidence: dict[str, Any]
) -> tuple[str, list[str]]:
    gate = payload.get("gate")
    if not isinstance(gate, dict) or set(gate) != {"status", "reasons"}:
        raise ScoreInputError("gate must contain exactly status and reasons")
    status = gate["status"]
    reasons = gate["reasons"]
    if status not in GATE_STATUSES:
        raise ScoreInputError(f"gate.status must be one of {sorted(GATE_STATUSES)}")
    if (
        not isinstance(reasons, list)
        or not reasons
        or not all(isinstance(item, str) and item.strip() for item in reasons)
    ):
        raise ScoreInputError("gate.reasons must be a non-empty list of non-empty strings")

    # G is a semantic assessment. Critical evidence may only narrow it, never
    # turn an earlier Fail/Unknown into Pass or Stretch.
    effective_reasons = list(reasons)
    failed = [name for name in BOOLEAN_CRITICAL_CHECKS if checks[name] is False]
    if hc_evidence["status"] == "fail":
        failed.append("fulltime_hc_evidence")
    if status == "Fail" or failed:
        effective_reasons.extend(f"failed critical check: {name}" for name in failed)
        return "Fail", effective_reasons
    unknown = [name for name in BOOLEAN_CRITICAL_CHECKS if checks[name] is None]
    if hc_evidence["status"] == "unknown":
        unknown.append("current_fulltime_hc_or_recent_active_hc")
    if status == "Unknown" or unknown:
        effective_reasons.extend(f"unknown critical check: {name}" for name in unknown)
        return "Unknown", effective_reasons
    return status, effective_reasons


def _v3_qualification(gate: str, m_score: int, priority: int) -> dict[str, Any]:
    if gate == "Pass":
        qualified = m_score >= 65 and priority >= 68
        rule = "Pass requires M >= 65 and R >= 68"
    elif gate == "Stretch":
        qualified = m_score >= 60 and priority >= 72
        rule = "Stretch requires M >= 60 and R >= 72"
    else:
        qualified = False
        rule = f"{gate} is not qualified"
    return {"qualified": qualified, "rule": rule}


def _v3_action_tier(gate: str, qualified: bool, priority: int) -> str | None:
    if not qualified:
        return None
    if gate == "Stretch":
        return "strategic_stretch"
    if priority >= 80:
        return "precision_application"
    if priority >= 74:
        return "priority_outreach"
    return "probe_first_touch"


def _v3_recommend(
    gate: str, qualified: bool, priority: int, needs_pre_send_reopen: bool = False
) -> str:
    if not qualified:
        return "do_not_include_in_qualified_round"
    if gate == "Stretch":
        action = "strategic_stretch_with_direct_channel_and_evidence"
    elif priority >= 80:
        action = "tailor_cv_and_use_direct_channel"
    elif priority >= 74:
        action = "targeted_cv_and_v3_2_first_touch"
    else:
        action = "low_cost_v3_2_first_touch_then_invest_on_reply"
    return f"reopen_current_hc_before_{action}" if needs_pre_send_reopen else action


def calculate_v3(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("schema_version") != V3_SCHEMA_VERSION:
        raise ScoreInputError(f"schema_version must be {V3_SCHEMA_VERSION!r}")
    job_id = _validate_job_id(payload, stable=True)
    verified_at = payload.get("verified_at")
    if not isinstance(verified_at, str) or not verified_at.strip():
        raise ScoreInputError("verified_at must be a non-empty RFC 3339 string")
    parsed_verified_at = _parse_timestamp(verified_at, "verified_at")

    checks, critical_unknown_fields, hc_evidence = _validate_critical_checks(
        payload, parsed_verified_at
    )
    scores: dict[str, int] = {}
    unknown_fields: list[str] = []
    known_weight = 0
    for dimension, fields in V3_DIMENSIONS.items():
        score, unknown = _calculate_v3_dimension(payload, dimension)
        scores[dimension] = score
        unknown_fields.extend(unknown)
        unknown_set = set(unknown)
        known_weight += sum(
            weight
            for field, weight in fields.items()
            if f"{dimension}.{field}" not in unknown_set
        )

    raw_priority = sum(
        (
            Fraction(scores[dimension]) * Fraction(str(weight))
            for dimension, weight in V3_PRIORITY_WEIGHTS.items()
        ),
        Fraction(0),
    )
    priority = _round_fraction_half_up(raw_priority)
    quality = _round_fraction_half_up(Fraction(known_weight, 4))
    confidence = "High" if quality >= 85 else "Medium" if quality >= 65 else "Low"
    gate_status, gate_reasons = _v3_gate(payload, checks, hc_evidence)
    qualification = _v3_qualification(gate_status, scores["M"], priority)
    needs_pre_send_reopen = hc_evidence["mode"] == "recent_active"

    return {
        "schema_version": "job-opportunity-score-result/3.0",
        "job_id": job_id,
        "verified_at": verified_at,
        "critical_checks": checks,
        "hc_evidence": hc_evidence,
        "semantic_gate": {
            "status": payload["gate"]["status"],
            "reasons": list(payload["gate"]["reasons"]),
        },
        "gate": {"status": gate_status, "reasons": gate_reasons},
        "qualification": qualification,
        "needs_pre_send_reopen": needs_pre_send_reopen,
        "scores": scores,
        "priority": {"R": priority},
        "confidence": {"Q": quality, "level": confidence},
        "action_tier": _v3_action_tier(
            gate_status, qualification["qualified"], priority
        ),
        "unknown_fields": unknown_fields,
        "critical_unknown_fields": critical_unknown_fields,
        "recommended_action": _v3_recommend(
            gate_status,
            qualification["qualified"],
            priority,
            needs_pre_send_reopen,
        ),
        "formula": "R = 0.35M + 0.15N + 0.30V + 0.20P",
        "model_note": "Decision aid, not an admission-probability estimate.",
    }


def calculate(payload: dict[str, Any]) -> dict[str, Any]:
    """Dispatch to the exact contract named by ``schema_version``."""
    version = payload.get("schema_version")
    if version == V2_SCHEMA_VERSION:
        return calculate_v2(payload)
    if version == V3_SCHEMA_VERSION:
        return calculate_v3(payload)
    raise ScoreInputError(
        f"schema_version must be {V2_SCHEMA_VERSION!r} or {V3_SCHEMA_VERSION!r}"
    )


def _load_payload(path: str) -> dict[str, Any]:
    raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8-sig")
    # Preserve the exact JSON decimal token through threshold calculations.
    value = json.loads(raw, parse_float=Decimal)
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
