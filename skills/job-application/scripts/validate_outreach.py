#!/usr/bin/env python3
"""Run deterministic checks from the V3.2 job-outreach contract."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse


URL_PATTERN = r"https://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+"
URL_RE = re.compile(URL_PATTERN)
SITE_LINE_RE = re.compile(
    rf"^个人站｜(?P<label>[^：:\r\n]{{2,40}})[：:]\s*(?P<url>{URL_PATTERN})\s*$"
)

CHANNELS = {
    "short_first_touch": {"min": 160, "max": 260, "hard_max": 420, "site": True},
    "follow_up": {"min": 180, "max": 500, "hard_max": 800, "site": False},
    "targeted_longform": {"min": 500, "max": 1100, "hard_max": 1500, "site": True},
    "open_role": {"min": 500, "max": 1000, "hard_max": 1400, "site": True},
}

SELF_ELIMINATION = (
    "我没有",
    "我的缺口",
    "我不满足",
    "我不符合",
    "经验不足",
    "能力不足",
)

PRINCIPLES = (
    "Curiosity > Being Right",
    "Taste > Consensus",
    "AI Scale > Single-threaded Effort",
    "Learning Rate > Experience",
    "Generalization > Specialization",
)

JARGON = (
    "Harness",
    "Validator",
    "Eval",
    "Regression",
    "Readback",
    "Rollback",
    "Human Gate",
    "Context",
    "Workflow",
)


def _visible_count(text: str) -> int:
    without_urls = URL_RE.sub("", text)
    return len(re.sub(r"\s+", "", without_urls))


def validate(text: str, channel: str, site_host: str | None, no_site_required: bool) -> dict:
    rule = CHANNELS[channel]
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    nonempty = [line.strip() for line in text.splitlines() if line.strip()]
    first_line = nonempty[0] if nonempty else ""
    site_required = bool(rule["site"] and not no_site_required)

    if not first_line:
        errors.append({"code": "empty_draft", "message": "草稿为空。"})
    elif site_required:
        match = SITE_LINE_RE.match(first_line)
        if not match:
            errors.append(
                {
                    "code": "site_line_invalid",
                    "message": "第一非空行必须使用“个人站｜证据标签：https://...”格式。",
                }
            )
        else:
            label = match.group("label").strip()
            url = match.group("url")
            if any(term in label for term in ("都在里面", "欢迎查看", "个人内容", "相关内容")):
                warnings.append(
                    {
                        "code": "site_label_vague",
                        "message": "个人站标签没有说明可验证的岗位相关证据。",
                    }
                )
            parsed = urlparse(url)
            if parsed.scheme != "https" or not parsed.netloc:
                errors.append({"code": "site_url_invalid", "message": "个人站必须是有效 HTTPS URL。"})
            elif site_host and parsed.hostname != site_host:
                errors.append(
                    {
                        "code": "site_host_mismatch",
                        "message": f"个人站域名应为 {site_host}，实际为 {parsed.hostname}。",
                    }
                )
        if len(URL_RE.findall(first_line)) > 1:
            warnings.append({"code": "multiple_site_links", "message": "首行应只保留一个主要证据入口。"})

    if "我在个人站点第一行" in text or "我在个人站第一行" in text:
        errors.append(
            {
                "code": "site_claim_without_link",
                "message": "不要用描述个人站位置的句子替代真实链接。",
            }
        )

    visible_count = _visible_count(text)
    if visible_count < int(rule["min"]):
        warnings.append(
            {
                "code": "below_length_target",
                "message": f"可见字符约 {visible_count}，低于 {channel} 的内部目标 {rule['min']}。",
            }
        )
    elif visible_count > int(rule["max"]):
        warnings.append(
            {
                "code": "above_length_target",
                "message": f"可见字符约 {visible_count}，高于 {channel} 的内部目标 {rule['max']}。",
            }
        )
    if visible_count > int(rule["hard_max"]):
        errors.append(
            {
                "code": "excessive_length",
                "message": f"可见字符约 {visible_count}，超过该渠道的审计上限 {rule['hard_max']}。",
            }
        )

    without_urls = URL_RE.sub("", text)
    question_count = without_urls.count("？") + without_urls.count("?")
    if question_count > 1:
        errors.append({"code": "multiple_questions", "message": "只保留一个主要问号。"})
    elif question_count == 0:
        warnings.append({"code": "no_reply_question", "message": "没有检测到低成本回复问题。"})

    for phrase in SELF_ELIMINATION:
        if phrase in text:
            warnings.append(
                {
                    "code": "self_elimination_phrase",
                    "message": f"检测到可能的自我淘汰表达：{phrase}",
                }
            )

    named_principles = [principle for principle in PRINCIPLES if principle in text]
    principle_limit = 1 if channel in {"short_first_touch", "follow_up"} else 2
    if len(named_principles) > principle_limit:
        errors.append(
            {
                "code": "too_many_named_principles",
                "message": f"检测到 {len(named_principles)} 个命名原则，该渠道最多 {principle_limit} 个。",
            }
        )

    jargon_hits = [term for term in JARGON for _ in range(text.count(term))]
    jargon_limit = 5 if channel in {"short_first_touch", "follow_up"} else 10
    if len(jargon_hits) > jargon_limit:
        warnings.append(
            {
                "code": "jargon_density",
                "message": f"检测到 {len(jargon_hits)} 次工作流术语，建议只保留解释岗位所需的最小集合。",
            }
        )

    if "我更关心的不是" in text:
        warnings.append(
            {
                "code": "default_contrast_phrase",
                "message": "检测到高频模板句“我更关心的不是……”，确认该对比确有必要。",
            }
        )

    return {
        "schema_version": "job-outreach-validation/3.2",
        "channel": channel,
        "status": "fail" if errors else "pass",
        "visible_characters_excluding_urls": visible_count,
        "question_count": question_count,
        "site_required": site_required,
        "errors": errors,
        "warnings": warnings,
        "manual_checks_required": [
            "岗位交换测试",
            "能力主张与证据相邻",
            "事实来源与角色边界",
            "语气自然且回复成本低",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", nargs="?", default="-", help="Draft path, or - for stdin")
    parser.add_argument("--channel", choices=sorted(CHANNELS), required=True)
    parser.add_argument("--site-host", help="Require this personal-site hostname")
    parser.add_argument(
        "--no-site-required",
        action="store_true",
        help="Apply an explicitly justified V3.2 personal-site exception",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON only")
    args = parser.parse_args()

    try:
        text = sys.stdin.read() if args.draft == "-" else Path(args.draft).read_text(encoding="utf-8-sig")
    except OSError as exc:
        print(f"validate_outreach: {exc}", file=sys.stderr)
        return 2

    result = validate(text, args.channel, args.site_host, args.no_site_required)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(
            f"{result['status'].upper()} | {result['channel']} | "
            f"chars={result['visible_characters_excluding_urls']} | "
            f"errors={len(result['errors'])} | warnings={len(result['warnings'])}"
        )
        for item in result["errors"]:
            print(f"ERROR {item['code']}: {item['message']}")
        for item in result["warnings"]:
            print(f"WARN  {item['code']}: {item['message']}")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
