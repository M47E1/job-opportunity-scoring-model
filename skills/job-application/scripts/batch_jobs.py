#!/usr/bin/env python3
"""Score and select one deterministic round of at most 30 v3 job records."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from score_job import ScoreInputError, V3_SCHEMA_VERSION, calculate


BATCH_SCHEMA_VERSION = "job-opportunity-batch-input/1.0"
MAX_ROUND_SIZE = 30


class BatchInputError(ValueError):
    """Raised when a batch cannot be ranked deterministically."""


def _timestamp(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def _sort_key(result: dict[str, Any]) -> tuple[Any, ...]:
    """Descending R/M/P/Q/time, then ascending stable job ID."""
    return (
        -result["priority"]["R"],
        -result["scores"]["M"],
        -result["scores"]["P"],
        -result["confidence"]["Q"],
        -_timestamp(result["verified_at"]),
        result["job_id"],
    )


def _canonical_digest_bytes(value: Any) -> bytes:
    """Encode JSON-compatible values with exact, type-framed decimal numbers."""
    if value is None:
        return b"n;"
    if value is True:
        return b"b1;"
    if value is False:
        return b"b0;"
    if isinstance(value, (int, float, Decimal)):
        number = value if isinstance(value, Decimal) else Decimal(str(value))
        if not number.is_finite():
            raise BatchInputError("jobs must contain only finite JSON numbers")
        sign, digits_tuple, exponent = number.as_tuple()
        digits = list(digits_tuple)
        if not digits or all(digit == 0 for digit in digits):
            normalized = "0e0"
        else:
            while digits[-1] == 0:
                digits.pop()
                exponent += 1
            coefficient = "".join(str(digit) for digit in digits)
            normalized = f"{'-' if sign else ''}{coefficient}e{exponent}"
        raw = normalized.encode("ascii")
        return b"d" + str(len(raw)).encode("ascii") + b":" + raw + b";"
    if isinstance(value, str):
        raw = value.encode("utf-8")
        return b"s" + str(len(raw)).encode("ascii") + b":" + raw + b";"
    if isinstance(value, list):
        return (
            b"l"
            + str(len(value)).encode("ascii")
            + b":"
            + b"".join(_canonical_digest_bytes(item) for item in value)
        )
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise BatchInputError("jobs object keys must be strings")
        return (
            b"o"
            + str(len(value)).encode("ascii")
            + b":"
            + b"".join(
                _canonical_digest_bytes(key) + _canonical_digest_bytes(value[key])
                for key in sorted(value)
            )
        )
    raise BatchInputError("jobs must contain only JSON-compatible values")


def calculate_cohort_digest(jobs: list[Any]) -> str:
    """Return an order-independent digest of the immutable raw job cohort."""
    if not isinstance(jobs, list) or not all(isinstance(job, dict) for job in jobs):
        raise BatchInputError("jobs must be an array of objects")
    ordered = sorted(jobs, key=lambda job: str(job.get("job_id", "")))
    encoded = _canonical_digest_bytes(ordered)
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def select_round(
    payload: dict[str, Any],
    limit: int = MAX_ROUND_SIZE,
    round_number: int | None = None,
) -> dict[str, Any]:
    if payload.get("schema_version") != BATCH_SCHEMA_VERSION:
        raise BatchInputError(f"schema_version must be {BATCH_SCHEMA_VERSION!r}")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_ROUND_SIZE:
        raise BatchInputError(f"limit must be an integer from 1 to {MAX_ROUND_SIZE}")
    selected_round = payload.get("round_number", 1) if round_number is None else round_number
    if (
        not isinstance(selected_round, int)
        or isinstance(selected_round, bool)
        or selected_round < 1
    ):
        raise BatchInputError("round_number must be a positive integer")
    jobs = payload.get("jobs")
    if not isinstance(jobs, list):
        raise BatchInputError("jobs must be an array")
    round_id = payload.get("round_id")
    if not isinstance(round_id, str) or not round_id.strip():
        raise BatchInputError("round_id must be a non-empty string")
    cohort_digest = payload.get("cohort_digest")
    if not isinstance(cohort_digest, str) or not cohort_digest.strip():
        raise BatchInputError("cohort_digest must be a non-empty string")
    calculated_digest = calculate_cohort_digest(jobs)
    if cohort_digest != calculated_digest:
        raise BatchInputError(
            f"cohort_digest mismatch: expected {calculated_digest!r}"
        )
    if "prior_selected_job_ids" not in payload:
        raise BatchInputError("prior_selected_job_ids is required")
    prior_selected = payload["prior_selected_job_ids"]
    if not isinstance(prior_selected, list) or not all(
        isinstance(job_id, str) and job_id.strip() for job_id in prior_selected
    ):
        raise BatchInputError("prior_selected_job_ids must be a list of non-empty strings")
    if len(set(prior_selected)) != len(prior_selected):
        raise BatchInputError("prior_selected_job_ids must not contain duplicates")
    if selected_round == 1 and prior_selected:
        raise BatchInputError("round 1 must have an empty prior_selected_job_ids list")
    if selected_round > 1 and not prior_selected:
        raise BatchInputError(
            "rounds after round 1 require non-empty prior_selected_job_ids"
        )

    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, job in enumerate(jobs):
        if not isinstance(job, dict):
            raise BatchInputError(f"jobs[{index}] must be an object")
        if job.get("schema_version") != V3_SCHEMA_VERSION:
            raise BatchInputError(f"jobs[{index}] must use {V3_SCHEMA_VERSION!r}")
        result = calculate(job)
        job_id = result["job_id"]
        if job_id in seen_ids:
            raise BatchInputError(f"duplicate stable job_id: {job_id}")
        seen_ids.add(job_id)
        results.append(result)

    qualified = [item for item in results if item["qualification"]["qualified"]]
    unqualified = [item for item in results if not item["qualification"]["qualified"]]
    ranked = sorted(qualified, key=_sort_key)
    ranked_ids = {item["job_id"] for item in ranked}
    unknown_prior = sorted(set(prior_selected) - ranked_ids)
    if unknown_prior:
        raise BatchInputError(
            "prior_selected_job_ids contains jobs outside the qualified cohort: "
            + ", ".join(unknown_prior)
        )
    # Round boundaries are stable 30-rank windows. ``limit`` only caps how many
    # items are returned from that window; it must not renumber later rounds.
    start = (selected_round - 1) * MAX_ROUND_SIZE
    end = start + limit
    if selected_round > 1 and len(ranked) < start:
        raise BatchInputError(
            "round_number cannot advance beyond an incomplete earlier fixed window"
        )
    expected_prior_selected = [item["job_id"] for item in ranked[:start]]
    if prior_selected != expected_prior_selected:
        raise BatchInputError(
            "prior_selected_job_ids must exactly equal all earlier fixed-window "
            "qualified job IDs in rank order"
        )
    prior_selected_set = set(prior_selected)
    selected = [
        item for item in ranked[start:end] if item["job_id"] not in prior_selected_set
    ][:limit]

    def summary(item: dict[str, Any], rank: int) -> dict[str, Any]:
        return {
            "rank": rank,
            "job_id": item["job_id"],
            "gate": item["gate"]["status"],
            "R": item["priority"]["R"],
            "M": item["scores"]["M"],
            "P": item["scores"]["P"],
            "Q": item["confidence"]["Q"],
            "action_tier": item["action_tier"],
            "recommended_action": item["recommended_action"],
            "verified_at": item["verified_at"],
        }

    ranks = {item["job_id"]: rank for rank, item in enumerate(ranked, start=1)}
    return {
        "schema_version": "job-opportunity-batch-result/1.0",
        "round_id": round_id,
        "round_number": selected_round,
        "cohort_digest": calculated_digest,
        "round_rank_start": start + 1,
        "round_rank_end": start + MAX_ROUND_SIZE,
        "order": "R desc, M desc, P desc, Q desc, verified_at desc, job_id asc",
        "round_limit": limit,
        "candidate_count": len(results),
        "qualified_count": len(qualified),
        "selected_count": len(selected),
        "selected": [summary(item, ranks[item["job_id"]]) for item in selected],
        "unqualified_job_ids": [
            item["job_id"] for item in sorted(unqualified, key=_sort_key)
        ],
        "prior_round_job_ids": [item["job_id"] for item in ranked[:start]],
        "prior_selected_job_ids": prior_selected,
        "deferred_job_ids": [item["job_id"] for item in ranked[end:]],
        "qualification_before_limit": True,
    }


def _load_payload(path: str) -> dict[str, Any]:
    raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8-sig")
    value = json.loads(raw, parse_float=Decimal)
    if not isinstance(value, dict):
        raise BatchInputError("top-level JSON value must be an object")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="Batch JSON path, or - for stdin")
    parser.add_argument("--limit", type=int, default=MAX_ROUND_SIZE)
    parser.add_argument("--round-number", type=int)
    parser.add_argument(
        "--cohort-digest-only",
        action="store_true",
        help="Print the immutable jobs digest without selecting a round",
    )
    parser.add_argument("--compact", action="store_true", help="Emit compact JSON")
    args = parser.parse_args()
    try:
        payload = _load_payload(args.input)
        if args.cohort_digest_only:
            jobs = payload.get("jobs")
            if not isinstance(jobs, list):
                raise BatchInputError("jobs must be an array")
            print(calculate_cohort_digest(jobs))
            return 0
        result = select_round(payload, args.limit, round_number=args.round_number)
    except (OSError, json.JSONDecodeError, ScoreInputError, BatchInputError) as exc:
        print(f"batch_jobs: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=None if args.compact else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
