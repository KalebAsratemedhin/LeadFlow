"""Command-line helpers.

recruit-intake try-classifier tests/fixtures/inquiries.json
    Run sample messages through the real Gemini classifier (no database, no HubSpot)
    and compare against the expected labels. Use it when tuning the prompt.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from .classifier import GeminiClassifier
from .config import get_settings
from .schemas import NormalizedInquiry


def _norm(v: object) -> object:
    return v.strip().lower() if isinstance(v, str) else v


async def _try_classifier(cases: list[dict]) -> int:
    s = get_settings()
    classifier = GeminiClassifier(s.gemini_api_key.get_secret_value(), s.gemini_model)
    mismatches = 0
    try:
        for case in cases:
            inquiry = NormalizedInquiry.model_validate(case["inquiry"])
            result = await classifier.classify(inquiry)
            c = result.classification
            expect = case.get("expect", {})
            wrong = [k for k, v in expect.items() if _norm(getattr(c, k)) != _norm(v)]
            mismatches += bool(wrong)
            mark = "MISMATCH " + ",".join(wrong) if wrong else "ok"
            print(f"[{mark}] {case['name']}: {c.type} / {c.urgency} ({c.confidence:.2f}) - {c.reasoning}")
            if c.draft_reply:
                print("    draft: " + c.draft_reply.replace("\n", "\n           ")[:600])
    finally:
        await classifier.close()
    print(f"\n{len(cases) - mismatches}/{len(cases)} matched expectations")
    return 1 if mismatches else 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="recruit-intake")
    sub = parser.add_subparsers(dest="cmd", required=True)
    tc = sub.add_parser("try-classifier", help="Run fixture messages through Gemini")
    tc.add_argument("fixtures", type=Path)
    args = parser.parse_args()
    if args.cmd == "try-classifier":
        sys.exit(asyncio.run(_try_classifier(json.loads(args.fixtures.read_text()))))
