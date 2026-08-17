#!/usr/bin/env python3
"""Append one validated event to a job-application JSONL ledger."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "job-application-event/1.0"
REQUIRED_FIELDS = {
    "schema_version",
    "seq",
    "event_id",
    "recorded_at",
    "actor_id",
    "event_type",
    "entity_id",
    "parent_event_id",
    "lineage",
    "payload",
}


class EventError(ValueError):
    """Raised when a ledger or new event violates the append-only contract."""


def _load_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    known_ids: set[str] = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        if not line.strip():
            raise EventError(f"blank line at {line_number}")
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EventError(f"invalid JSON at line {line_number}: {exc}") from exc
        if not isinstance(event, dict) or set(event) != REQUIRED_FIELDS:
            raise EventError(f"line {line_number} does not contain the required event fields")
        if event["schema_version"] != SCHEMA_VERSION:
            raise EventError(f"unsupported schema at line {line_number}")
        if event["seq"] != line_number:
            raise EventError(f"line {line_number} has seq={event['seq']!r}; expected {line_number}")
        for field in ("event_id", "recorded_at", "actor_id", "event_type", "entity_id"):
            if not isinstance(event[field], str) or not event[field].strip():
                raise EventError(f"line {line_number} has invalid {field}")
        if event["event_id"] in known_ids:
            raise EventError(f"duplicate event_id at line {line_number}: {event['event_id']}")
        try:
            timestamp = datetime.fromisoformat(event["recorded_at"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise EventError(f"line {line_number} has invalid recorded_at") from exc
        if timestamp.tzinfo is None:
            raise EventError(f"line {line_number} recorded_at must include a timezone")
        parent = event["parent_event_id"]
        if parent is not None and (not isinstance(parent, str) or parent not in known_ids):
            raise EventError(f"line {line_number} has unknown parent_event_id: {parent!r}")
        lineage = event["lineage"]
        if not isinstance(lineage, dict) or set(lineage) != {
            "thread_id",
            "source",
            "source_event_id",
        }:
            raise EventError(f"line {line_number} has invalid lineage")
        if lineage["thread_id"] is not None and not isinstance(lineage["thread_id"], str):
            raise EventError(f"line {line_number} has invalid lineage.thread_id")
        if not isinstance(lineage["source"], str) or not lineage["source"].strip():
            raise EventError(f"line {line_number} has invalid lineage.source")
        source_event = lineage["source_event_id"]
        if source_event is not None and (
            not isinstance(source_event, str) or source_event not in known_ids
        ):
            raise EventError(f"line {line_number} has unknown lineage.source_event_id: {source_event!r}")
        if not isinstance(event["payload"], dict):
            raise EventError(f"line {line_number} payload must be an object")
        events.append(event)
        known_ids.add(event["event_id"])
    return events


def _load_payload(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise EventError("payload JSON must be an object")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger")
    parser.add_argument("--event-type", required=True)
    parser.add_argument("--actor-id", required=True)
    parser.add_argument("--entity-id", required=True)
    parser.add_argument("--parent-event-id")
    parser.add_argument("--payload-file", required=True)
    parser.add_argument("--thread-id")
    parser.add_argument("--source", default="manual")
    parser.add_argument("--source-event-id")
    parser.add_argument("--event-id")
    args = parser.parse_args()

    ledger = Path(args.ledger)
    lock = ledger.with_name(ledger.name + ".lock")
    lock_fd: int | None = None
    lock_acquired = False
    try:
        ledger.parent.mkdir(parents=True, exist_ok=True)
        lock_fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        lock_acquired = True
        os.write(lock_fd, str(os.getpid()).encode("ascii"))
        os.close(lock_fd)
        lock_fd = None

        events = _load_events(ledger)
        known_ids = {event["event_id"] for event in events}
        for reference_name, reference in (
            ("parent_event_id", args.parent_event_id),
            ("source_event_id", args.source_event_id),
        ):
            if reference is not None and reference not in known_ids:
                raise EventError(f"{reference_name} does not exist in this ledger: {reference}")

        event_id = args.event_id or (
            "evt-"
            + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            + "-"
            + uuid.uuid4().hex[:12]
        )
        if event_id in known_ids:
            raise EventError(f"event_id already exists: {event_id}")

        event = {
            "schema_version": SCHEMA_VERSION,
            "seq": len(events) + 1,
            "event_id": event_id,
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "actor_id": args.actor_id,
            "event_type": args.event_type,
            "entity_id": args.entity_id,
            "parent_event_id": args.parent_event_id,
            "lineage": {
                "thread_id": args.thread_id,
                "source": args.source,
                "source_event_id": args.source_event_id,
            },
            "payload": _load_payload(Path(args.payload_file)),
        }
        serialized = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        needs_newline = ledger.exists() and ledger.stat().st_size > 0
        with ledger.open("a", encoding="utf-8", newline="\n") as handle:
            if needs_newline:
                with ledger.open("rb") as check:
                    check.seek(-1, os.SEEK_END)
                    if check.read(1) not in {b"\n", b"\r"}:
                        handle.write("\n")
            handle.write(serialized + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        print(serialized)
        return 0
    except (OSError, json.JSONDecodeError, EventError) as exc:
        print(f"append_event: {exc}", file=sys.stderr)
        return 2
    finally:
        if lock_fd is not None:
            os.close(lock_fd)
        if lock_acquired:
            try:
                lock.unlink(missing_ok=True)
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
