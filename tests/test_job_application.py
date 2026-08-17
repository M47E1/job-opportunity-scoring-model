from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "job-application"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScoreJobTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load_module("score_job", SKILL / "scripts" / "score_job.py")

    def test_example_score_interval(self) -> None:
        payload = json.loads(
            (SKILL / "references" / "scoring-input.example.json").read_text(encoding="utf-8")
        )
        result = self.module.calculate(payload)
        self.assertEqual(result["gate"]["status"], "Stretch")
        self.assertEqual(result["scores"]["fit"], {"min": 77, "max": 80})
        self.assertEqual(result["priority"], {"min": 74, "max": 83, "band": "65-74..75-100"})
        self.assertEqual(result["unknown_fields"], ["opportunity.team_manager"])

    def test_missing_dimension_is_rejected(self) -> None:
        payload = json.loads(
            (SKILL / "references" / "scoring-input.example.json").read_text(encoding="utf-8")
        )
        del payload["fit"]["core_task_fit"]
        with self.assertRaises(self.module.ScoreInputError):
            self.module.calculate(payload)


class OutreachValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load_module(
            "validate_outreach", SKILL / "scripts" / "validate_outreach.py"
        )

    def test_v32_short_first_touch_passes(self) -> None:
        draft = """个人站｜研究 × AI Workflow × 产品交付：https://example.com/project

您好，我看到这个岗位需要把实验流程、Agent 边界和企业交付组织成可验收的产品。我曾把跨团队需求转成产品定义与验收口径，也搭建过从实验输入到数据分析的完整验证链路，因此能同时理解现场约束和产品化边界。团队当前更先验证科研工作流的可复现性，还是先沉淀可复用的平台能力？"""
        result = self.module.validate(draft, "short_first_touch", "example.com", False)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["question_count"], 1)
        self.assertEqual(result["errors"], [])

    def test_missing_labeled_site_line_fails(self) -> None:
        draft = "您好，我在个人站点第一行展示了证据。这个岗位先做产品还是交付？"
        result = self.module.validate(draft, "short_first_touch", None, False)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(
            [item["code"] for item in result["errors"]],
            ["site_line_invalid", "site_claim_without_link"],
        )


class AppendEventTests(unittest.TestCase):
    def test_append_preserves_sequence_and_lineage(self) -> None:
        script = SKILL / "scripts" / "append_event.py"
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            ledger = temp / "events.jsonl"
            payload = temp / "payload.json"
            payload.write_text('{"status":"test"}', encoding="utf-8")
            base = [
                sys.executable,
                str(script),
                str(ledger),
                "--actor-id",
                "test",
                "--entity-id",
                "job-1",
                "--payload-file",
                str(payload),
            ]
            first = subprocess.run(
                base + ["--event-type", "job.observed", "--event-id", "evt-1"],
                check=False,
                capture_output=True,
                text=True,
            )
            second = subprocess.run(
                base
                + [
                    "--event-type",
                    "job.evaluated",
                    "--event-id",
                    "evt-2",
                    "--parent-event-id",
                    "evt-1",
                    "--source-event-id",
                    "evt-1",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual((first.returncode, second.returncode), (0, 0))
            events = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([event["seq"] for event in events], [1, 2])
            self.assertEqual(events[1]["parent_event_id"], "evt-1")
            self.assertEqual(events[1]["lineage"]["source_event_id"], "evt-1")

    def test_existing_writer_lock_is_not_removed(self) -> None:
        script = SKILL / "scripts" / "append_event.py"
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            ledger = temp / "events.jsonl"
            lock = temp / "events.jsonl.lock"
            payload = temp / "payload.json"
            lock.write_text("other-writer", encoding="ascii")
            payload.write_text("{}", encoding="utf-8")
            result = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    str(ledger),
                    "--event-type",
                    "job.observed",
                    "--actor-id",
                    "test",
                    "--entity-id",
                    "job-1",
                    "--payload-file",
                    str(payload),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 2)
            self.assertTrue(lock.exists())


if __name__ == "__main__":
    unittest.main()
