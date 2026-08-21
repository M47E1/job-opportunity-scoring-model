from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "job-application"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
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
        self.assertEqual(result["schema_version"], "job-opportunity-score-result/2.0")
        self.assertEqual(result["scores"]["fit"], {"min": 77, "max": 80})
        self.assertEqual(result["priority"], {"min": 74, "max": 83, "band": "65-74..75-100"})
        self.assertEqual(result["unknown_fields"], ["opportunity.team_manager"])
        self.assertNotIn("semantic_gate", result)
        self.assertNotIn("action_tier", result)

    def test_missing_dimension_is_rejected(self) -> None:
        payload = json.loads(
            (SKILL / "references" / "scoring-input.example.json").read_text(encoding="utf-8")
        )
        del payload["fit"]["core_task_fit"]
        with self.assertRaises(self.module.ScoreInputError):
            self.module.calculate(payload)


class BalancedMNVPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load_module("score_job", SKILL / "scripts" / "score_job.py")
        cls.example = json.loads(
            (SKILL / "references" / "scoring-v3-input.example.json").read_text(
                encoding="utf-8"
            )
        )

    def uniform(self, m: float, n: float, v: float, p: float) -> dict:
        payload = copy.deepcopy(self.example)
        for dimension, value in (("M", m), ("N", n), ("V", v), ("P", p)):
            for field in payload[dimension]:
                payload[dimension][field] = value
        return payload

    def test_v3_example_uses_neutral_unknowns_and_quality(self) -> None:
        result = self.module.calculate(copy.deepcopy(self.example))
        self.assertEqual(result["scores"], {"M": 77, "N": 78, "V": 76, "P": 74})
        self.assertEqual(result["priority"], {"R": 76})
        self.assertEqual(result["gate"]["status"], "Pass")
        self.assertTrue(result["qualification"]["qualified"])
        self.assertEqual(result["hc_evidence"]["mode"], "recent_active")
        self.assertTrue(result["needs_pre_send_reopen"])
        self.assertTrue(result["recommended_action"].startswith("reopen_current_hc_before_"))
        self.assertEqual(result["confidence"], {"Q": 90, "level": "High"})
        self.assertEqual(result["action_tier"], "priority_outreach")
        self.assertEqual(
            result["unknown_fields"], ["N.data_evaluation_loop", "V.team_manager"]
        )
        self.assertTrue(all(isinstance(value, int) for value in result["scores"].values()))
        self.assertNotIn("interval_fields", result)

    def test_pass_and_stretch_thresholds_are_independent(self) -> None:
        at_pass = self.uniform(65, 70, 70, 70)
        self.assertTrue(self.module.calculate(at_pass)["qualification"]["qualified"])

        years_only_stretch = self.uniform(60, 79, 79, 79)
        years_only_stretch["gate"] = {
            "status": "Stretch",
            "reasons": ["only a waivable formal-years gap; direct evidence is present"],
        }
        stretch_result = self.module.calculate(years_only_stretch)
        self.assertEqual(stretch_result["gate"]["status"], "Stretch")
        self.assertTrue(stretch_result["qualification"]["qualified"])

        below_both = self.uniform(64, 75, 75, 75)
        below_result = self.module.calculate(below_both)
        self.assertEqual(below_result["gate"]["status"], "Pass")
        self.assertFalse(below_result["qualification"]["qualified"])

    def test_core_production_ai_gap_cannot_be_offset_by_high_value(self) -> None:
        huawei_like = self.uniform(90, 95, 95, 95)
        huawei_like["gate"] = {
            "status": "Fail",
            "reasons": ["production AI development is a core, non-waivable gap"],
        }
        huawei_like["critical_checks"]["candidate_eligibility"] = False
        result = self.module.calculate(huawei_like)
        self.assertEqual(result["gate"]["status"], "Fail")
        self.assertIn(
            "failed critical check: candidate_eligibility", result["gate"]["reasons"]
        )

    def test_unknown_critical_evidence_forces_unknown_gate(self) -> None:
        for field in ("complete_jd", "candidate_eligibility", "deduplicated"):
            with self.subTest(field=field):
                payload = self.uniform(90, 90, 90, 90)
                payload["critical_checks"][field] = None
                result = self.module.calculate(payload)
                self.assertEqual(result["semantic_gate"]["status"], "Pass")
                self.assertEqual(result["gate"]["status"], "Unknown")

        payload = self.uniform(90, 90, 90, 90)
        payload["critical_checks"]["current_fulltime_hc"] = None
        payload["critical_checks"]["recent_active_hc"] = None
        self.assertEqual(self.module.calculate(payload)["gate"]["status"], "Unknown")

    def test_current_and_recent_hc_evidence_have_different_send_scope(self) -> None:
        current = self.uniform(80, 80, 80, 80)
        current["critical_checks"]["current_fulltime_hc"] = True
        current["critical_checks"]["recent_active_hc"] = None
        current_result = self.module.calculate(current)
        self.assertEqual(current_result["hc_evidence"]["mode"], "current")
        self.assertFalse(current_result["needs_pre_send_reopen"])

        recent = self.uniform(80, 80, 80, 80)
        recent["critical_checks"]["recent_active_hc"]["observed_at"] = (
            "2026-08-07T09:00:00+08:00"
        )
        recent_result = self.module.calculate(recent)
        self.assertEqual(recent_result["gate"]["status"], "Pass")
        self.assertTrue(recent_result["qualification"]["qualified"])
        self.assertTrue(recent_result["needs_pre_send_reopen"])

        unqualified_recent = self.uniform(40, 40, 40, 40)
        unqualified_result = self.module.calculate(unqualified_recent)
        self.assertFalse(unqualified_result["qualification"]["qualified"])
        self.assertEqual(unqualified_result["hc_evidence"]["mode"], "recent_active")
        self.assertTrue(unqualified_result["needs_pre_send_reopen"])

    def test_stale_or_incomplete_recent_hc_is_unknown(self) -> None:
        stale = self.uniform(80, 80, 80, 80)
        stale["critical_checks"]["recent_active_hc"]["observed_at"] = (
            "2026-08-07T08:59:59+08:00"
        )
        stale_result = self.module.calculate(stale)
        self.assertEqual(stale_result["gate"]["status"], "Unknown")
        self.assertFalse(stale_result["qualification"]["qualified"])

        no_basis = self.uniform(80, 80, 80, 80)
        no_basis["critical_checks"]["recent_active_hc"]["fulltime_basis"] = None
        self.assertEqual(self.module.calculate(no_basis)["gate"]["status"], "Unknown")

    def test_false_or_conflicting_hc_evidence_fails_monotonically(self) -> None:
        explicit_false = self.uniform(90, 90, 90, 90)
        explicit_false["critical_checks"]["current_fulltime_hc"] = False
        self.assertEqual(
            self.module.calculate(explicit_false)["gate"]["status"], "Fail"
        )

        inactive = self.uniform(90, 90, 90, 90)
        inactive["critical_checks"]["recent_active_hc"]["inactive_signals"] = [
            "停止招聘"
        ]
        self.assertEqual(self.module.calculate(inactive)["gate"]["status"], "Fail")

        non_fulltime = self.uniform(90, 90, 90, 90)
        non_fulltime["critical_checks"]["recent_active_hc"][
            "non_fulltime_signals"
        ] = ["实习"]
        self.assertEqual(
            self.module.calculate(non_fulltime)["gate"]["status"], "Fail"
        )

    def test_recent_hc_rejects_age_policy_over_14_days(self) -> None:
        payload = self.uniform(80, 80, 80, 80)
        payload["critical_checks"]["recent_active_hc"]["max_age_days"] = 15
        with self.assertRaises(self.module.ScoreInputError):
            self.module.calculate(payload)

    def test_v3_uses_decimal_half_up_and_strict_rfc3339(self) -> None:
        threshold = self.uniform(64.5, 70, 70, 70)
        result = self.module.calculate(threshold)
        self.assertEqual(result["scores"]["M"], 65)
        self.assertEqual(result["priority"]["R"], 68)
        self.assertTrue(result["qualification"]["qualified"])

        for invalid in (
            "2026-W34-5T09:00:00+08:00",
            "2026-08-21 09:00:00+08:00",
            "2026-08-21T09:00:00.1234567+08:00",
        ):
            with self.subTest(invalid=invalid):
                payload = self.uniform(80, 80, 80, 80)
                payload["verified_at"] = invalid
                with self.assertRaises(self.module.ScoreInputError):
                    self.module.calculate(payload)

    def test_cli_preserves_json_decimal_below_half_threshold(self) -> None:
        payload = self.uniform(64.5, 70, 70, 70)
        raw = json.dumps(payload, ensure_ascii=False).replace(
            "64.5", "64.4999999999999999999999999991"
        )
        completed = subprocess.run(
            [
                sys.executable,
                str(SKILL / "scripts" / "score_job.py"),
                "-",
                "--compact",
            ],
            input=raw,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["scores"]["M"], 64)
        self.assertFalse(result["qualification"]["qualified"])

        invalid_observed = self.uniform(80, 80, 80, 80)
        invalid_observed["critical_checks"]["recent_active_hc"]["observed_at"] = (
            "2026-08-15T09:00:00.1234567+08:00"
        )
        with self.assertRaises(self.module.ScoreInputError):
            self.module.calculate(invalid_observed)

    def test_v3_rejects_interval_input(self) -> None:
        payload = copy.deepcopy(self.example)
        payload["N"]["data_evaluation_loop"] = {"min": 0, "max": 100}
        with self.assertRaises(self.module.ScoreInputError):
            self.module.calculate(payload)

    def test_action_tier_boundaries_and_stretch_override(self) -> None:
        expected = {
            68: "probe_first_touch",
            73: "probe_first_touch",
            74: "priority_outreach",
            79: "priority_outreach",
            80: "precision_application",
        }
        for value, tier in expected.items():
            with self.subTest(value=value):
                result = self.module.calculate(self.uniform(value, value, value, value))
                self.assertTrue(result["qualification"]["qualified"])
                self.assertEqual(result["action_tier"], tier)

        stretch = self.uniform(72, 72, 72, 72)
        stretch["gate"] = {"status": "Stretch", "reasons": ["waivable gap"]}
        self.assertEqual(
            self.module.calculate(stretch)["action_tier"], "strategic_stretch"
        )

        unqualified = self.module.calculate(self.uniform(67, 67, 67, 67))
        self.assertFalse(unqualified["qualification"]["qualified"])
        self.assertIsNone(unqualified["action_tier"])


class BatchJobTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        scripts = str(SKILL / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        cls.score_module = load_module("score_job", SKILL / "scripts" / "score_job.py")
        cls.module = load_module("batch_jobs", SKILL / "scripts" / "batch_jobs.py")
        cls.example = json.loads(
            (SKILL / "references" / "scoring-v3-input.example.json").read_text(
                encoding="utf-8"
            )
        )

    def job(self, job_id: str, value: float, *, eligible: bool = True) -> dict:
        payload = copy.deepcopy(self.example)
        payload["job_id"] = job_id
        payload["critical_checks"]["candidate_eligibility"] = eligible
        for dimension in ("M", "N", "V", "P"):
            for field in payload[dimension]:
                payload[dimension][field] = value
        return payload

    def batch_payload(
        self,
        jobs: list[dict],
        *,
        round_id: str = "round-fixture",
        prior_selected_job_ids: list[str] | None = None,
    ) -> dict:
        return {
            "schema_version": "job-opportunity-batch-input/1.0",
            "round_id": round_id,
            "cohort_digest": self.module.calculate_cohort_digest(jobs),
            "prior_selected_job_ids": prior_selected_job_ids or [],
            "jobs": jobs,
        }

    def test_strict_sort_key_uses_all_tiebreakers(self) -> None:
        def result(job_id: str, r: int, m: int, p: int, q: int, verified: str) -> dict:
            return {
                "job_id": job_id,
                "priority": {"R": r},
                "scores": {"M": m, "P": p},
                "confidence": {"Q": q},
                "verified_at": verified,
            }

        items = [
            result("id-r", 81, 1, 1, 1, "2026-01-01T00:00:00Z"),
            result("id-m", 80, 81, 1, 1, "2026-01-01T00:00:00Z"),
            result("id-p", 80, 80, 81, 1, "2026-01-01T00:00:00Z"),
            result("id-q", 80, 80, 80, 81, "2026-01-01T00:00:00Z"),
            result("id-new", 80, 80, 80, 80, "2026-01-02T00:00:00Z"),
            result("a-id", 80, 80, 80, 80, "2026-01-01T00:00:00Z"),
            result("z-id", 80, 80, 80, 80, "2026-01-01T00:00:00Z"),
        ]
        ordered = [item["job_id"] for item in sorted(items, key=self.module._sort_key)]
        self.assertEqual(
            ordered, ["id-r", "id-m", "id-p", "id-q", "id-new", "a-id", "z-id"]
        )

    def test_round_filters_qualification_before_selecting_at_most_30(self) -> None:
        jobs = [self.job("top-but-ineligible", 95, eligible=False)]
        jobs.extend(self.job(f"qualified-{index:02d}", 70) for index in range(31))
        result = self.module.select_round(self.batch_payload(jobs, round_id="round-1"))
        self.assertEqual(result["qualified_count"], 31)
        self.assertEqual(result["selected_count"], 30)
        self.assertNotIn(
            "top-but-ineligible", [item["job_id"] for item in result["selected"]]
        )
        self.assertEqual(result["unqualified_job_ids"], ["top-but-ineligible"])
        self.assertEqual(result["deferred_job_ids"], ["qualified-30"])
        self.assertEqual(result["prior_round_job_ids"], [])
        self.assertTrue(result["qualification_before_limit"])

    def test_round_two_uses_next_30_qualified_jobs(self) -> None:
        jobs = [self.job(f"qualified-{index:02d}", 70) for index in range(65)]
        result = self.module.select_round(
            self.batch_payload(
                jobs,
                round_id="round-2",
                prior_selected_job_ids=[f"qualified-{index:02d}" for index in range(30)],
            ),
            round_number=2,
        )
        self.assertEqual(result["round_number"], 2)
        self.assertEqual(result["selected_count"], 30)
        self.assertEqual(result["selected"][0]["rank"], 31)
        self.assertEqual(len(result["prior_round_job_ids"]), 30)
        self.assertEqual(len(result["deferred_job_ids"]), 5)

    def test_round_boundaries_do_not_shift_with_smaller_limit(self) -> None:
        jobs = [self.job(f"qualified-{index:02d}", 70) for index in range(65)]
        result = self.module.select_round(
            self.batch_payload(
                jobs,
                prior_selected_job_ids=[f"qualified-{index:02d}" for index in range(30)],
            ),
            limit=5,
            round_number=2,
        )
        self.assertEqual(result["round_rank_start"], 31)
        self.assertEqual(result["round_rank_end"], 60)
        self.assertEqual(result["selected"][0]["rank"], 31)
        self.assertEqual(result["selected_count"], 5)
        self.assertEqual(len(result["prior_round_job_ids"]), 30)
        self.assertEqual(len(result["deferred_job_ids"]), 30)

    def test_manifest_digest_and_prior_ids_are_enforced(self) -> None:
        jobs = [self.job(f"qualified-{index:02d}", 70) for index in range(35)]
        payload = self.batch_payload(jobs)
        payload["jobs"] = [*jobs, self.job("late-addition", 99)]
        with self.assertRaises(self.module.BatchInputError):
            self.module.select_round(payload)

        missing_round = self.batch_payload(jobs, round_id="")
        with self.assertRaises(self.module.BatchInputError):
            self.module.select_round(missing_round)

        missing_history = self.batch_payload(jobs, prior_selected_job_ids=[])
        with self.assertRaises(self.module.BatchInputError):
            self.module.select_round(missing_history, round_number=2)

        invalid_prior = self.batch_payload(
            jobs,
            prior_selected_job_ids=[
                *[f"qualified-{index:02d}" for index in range(30)],
                "qualified-31",
            ],
        )
        with self.assertRaises(self.module.BatchInputError):
            self.module.select_round(invalid_prior, round_number=2)

    def test_digest_preserves_all_decimal_digits_without_context_rounding(self) -> None:
        lower = self.job("same-id", 70)
        higher = copy.deepcopy(lower)
        lower["M"]["core_task_fit"] = Decimal(
            "64.4999999999999999999999999991"
        )
        higher["M"]["core_task_fit"] = Decimal(
            "64.4999999999999999999999999992"
        )
        self.assertNotEqual(
            self.module.calculate_cohort_digest([lower]),
            self.module.calculate_cohort_digest([higher]),
        )

    def test_round_number_cannot_skip_an_incomplete_prior_window(self) -> None:
        five_jobs = [self.job(f"qualified-{index:02d}", 70) for index in range(5)]
        with self.assertRaises(self.module.BatchInputError):
            self.module.select_round(
                self.batch_payload(
                    five_jobs,
                    prior_selected_job_ids=[
                        f"qualified-{index:02d}" for index in range(5)
                    ],
                ),
                round_number=2,
            )

        thirty_five_jobs = [
            self.job(f"qualified-{index:02d}", 70) for index in range(35)
        ]
        with self.assertRaises(self.module.BatchInputError):
            self.module.select_round(
                self.batch_payload(
                    thirty_five_jobs,
                    prior_selected_job_ids=[
                        f"qualified-{index:02d}" for index in range(35)
                    ],
                ),
                round_number=3,
            )

    def test_limit_above_30_is_rejected(self) -> None:
        with self.assertRaises(self.module.BatchInputError):
            self.module.select_round(
                {"schema_version": "job-opportunity-batch-input/1.0", "jobs": []},
                limit=31,
            )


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

    def test_boss_progressive_accepts_homepage_verified_salutation_and_no_question(self) -> None:
        draft = """个人站：https://example.com（研究、AI 工作流与项目）

示例科技招聘团队您好：

这个岗位吸引我的，是把现场约束、专业知识和数据反馈组织成可验证、可持续迭代的产品，而不只是增加一个模型入口。

在产品工作中，我把客户场景、技术与供应约束转成产品定义、优先级和验收口径，协同研发、工程与交付推进，用来证明需求翻译和跨团队闭环。在工程研究中，我把结构、流动、传热、采集与分析连接成完整验证链路，用来证明对实验变量和异常边界的理解。在自动化项目中，我先定义输入、权限、终止条件和验收证据，再以验证、回读和人工关口控制最终写入，用来证明 AI 工作流的可靠性意识。这些证据分别对应产品定义、领域工程和 AI 系统边界，并非同一项目的重复描述。

如果加入团队，我希望先把高频研发任务拆成可观察的输入、工具调用、实验反馈和验收标准，再与研发及交付共同建立可回归的产品闭环。我也会从首个真实场景开始记录失败类型、人工接管点和验收证据，避免把演示效果误当成稳定能力。我可以继续补充与岗位最相关的项目材料，也愿意围绕团队当前优先场景展开沟通。"""
        result = self.module.validate(draft, "boss_progressive", "example.com", False)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["question_count"], 0)
        self.assertGreaterEqual(result["visible_characters_excluding_urls"], 420)
        self.assertLessEqual(result["visible_characters_excluding_urls"], 900)
        self.assertNotIn(
            "below_length_target", [item["code"] for item in result["warnings"]]
        )
        self.assertNotIn(
            "no_reply_question", [item["code"] for item in result["warnings"]]
        )
        self.assertIn(
            "2–4 条真实证据承担不同证明责任，且主张与证据相邻",
            result["manual_checks_required"],
        )

        natural_scope = draft.replace(
            "研究、AI 工作流与项目", "研究、AI 工作流与真实项目均在其中"
        )
        natural_result = self.module.validate(
            natural_scope, "boss_progressive", "example.com", False
        )
        self.assertNotIn(
            "site_label_vague", [item["code"] for item in natural_result["warnings"]]
        )
        generic_scope = draft.replace("研究、AI 工作流与项目", "相关内容都在里面")
        generic_result = self.module.validate(
            generic_scope, "boss_progressive", "example.com", False
        )
        self.assertIn(
            "site_label_vague", [item["code"] for item in generic_result["warnings"]]
        )

    def test_boss_progressive_requires_homepage_and_specific_salutation(self) -> None:
        draft = """个人站：https://example.com/project（研究与项目）

您好：

这是岗位特有判断和两条证据。"""
        result = self.module.validate(draft, "boss_progressive", None, False)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(
            [item["code"] for item in result["errors"]],
            ["site_homepage_required", "recipient_salutation_invalid"],
        )

    def test_boss_source_url_is_not_part_of_progressive_body(self) -> None:
        draft = """个人站：https://example.com（研究与项目）

示例科技招聘团队您好：

这是岗位特有判断和两条证据。职位来源：https://www.zhipin.com/job_detail/example.html"""
        result = self.module.validate(draft, "boss_progressive", None, False)
        self.assertEqual(result["status"], "fail")
        self.assertIn(
            "boss_source_url_in_body", [item["code"] for item in result["errors"]]
        )

        uppercase_scheme = draft.replace(
            "https://www.zhipin.com", "HTTPS://www.zhipin.com"
        )
        uppercase_result = self.module.validate(
            uppercase_scheme, "boss_progressive", None, False
        )
        self.assertIn(
            "boss_source_url_in_body",
            [item["code"] for item in uppercase_result["errors"]],
        )
        trailing_dot_host = draft.replace(
            "www.zhipin.com", "www.zhipin.com."
        )
        trailing_dot_result = self.module.validate(
            trailing_dot_host, "boss_progressive", None, False
        )
        self.assertIn(
            "boss_source_url_in_body",
            [item["code"] for item in trailing_dot_result["errors"]],
        )

    def test_boss_progressive_accepts_one_character_verified_display_name(self) -> None:
        draft = """个人站：https://example.com（研究与项目）

吴您好：

这是岗位特有判断和两条可核验的真实证据。"""
        result = self.module.validate(draft, "boss_progressive", "example.com", False)
        self.assertNotIn(
            "recipient_salutation_invalid", [item["code"] for item in result["errors"]]
        )

    def test_boss_progressive_rejects_malformed_public_hostname(self) -> None:
        template = """个人站：{url}（研究与项目）

示例科技招聘团队您好：

这是岗位特有判断和两条可核验的真实证据。"""
        for url in (
            "https://.",
            "https://127.0.0.1",
            "https://192.168.1.1",
            "https://999.999.999.999",
            "https://example.com:abc",
            "https://example.com:99999",
            "https://[abc]",
            "https://[",
        ):
            with self.subTest(url=url):
                result = self.module.validate(
                    template.format(url=url), "boss_progressive", None, False
                )
                self.assertIn(
                    "site_url_invalid", [item["code"] for item in result["errors"]]
                )

        malformed_body_url = template.format(url="https://example.com") + "\n来源：https://["
        body_result = self.module.validate(
            malformed_body_url, "boss_progressive", "example.com", False
        )
        self.assertIsInstance(body_result, dict)

    def test_existing_channels_keep_vague_label_substring_warning(self) -> None:
        draft = """个人站｜岗位相关内容：https://example.com/project

您好，我希望了解这个岗位当前最先验证的工作流。"""
        result = self.module.validate(draft, "short_first_touch", "example.com", False)
        self.assertIn(
            "site_label_vague", [item["code"] for item in result["warnings"]]
        )

    def test_boss_progressive_length_boundaries(self) -> None:
        prefix = """个人站：https://example.com（研究与项目）

示例科技招聘团队您好：

"""
        prefix_count = self.module._visible_count(prefix)

        def result_at(target: int) -> dict:
            return self.module.validate(
                prefix + "研" * (target - prefix_count),
                "boss_progressive",
                "example.com",
                False,
            )

        for target in (420, 900):
            result = result_at(target)
            codes = [item["code"] for item in result["warnings"]]
            self.assertEqual(result["status"], "pass")
            self.assertNotIn("below_length_target", codes)
            self.assertNotIn("above_length_target", codes)
        self.assertIn(
            "below_length_target", [item["code"] for item in result_at(419)["warnings"]]
        )
        self.assertIn(
            "above_length_target", [item["code"] for item in result_at(901)["warnings"]]
        )
        self.assertIn(
            "excessive_length", [item["code"] for item in result_at(1301)["errors"]]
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
