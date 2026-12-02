"""Classify an inquiry and extract lead details with Gemini (JSON-schema constrained output)."""

import re
from dataclasses import dataclass, field
from importlib.resources import files
from typing import Any, Protocol

from google import genai
from google.genai import types
from pydantic import ValidationError

from .schemas import Classification, NormalizedInquiry

SYSTEM_PROMPT = files("recruit_intake.prompts").joinpath("classify_extract.md").read_text(encoding="utf-8")
SCHEMA = Classification.model_json_schema()


class ClassificationError(Exception):
    """The model returned something unusable (blocked, truncated, schema mismatch)."""


@dataclass
class ClassificationResult:
    classification: Classification
    model: str
    usage: dict[str, Any] = field(default_factory=dict)


class Classifier(Protocol):
    async def classify(self, inquiry: NormalizedInquiry) -> ClassificationResult: ...


def render_inquiry(inquiry: NormalizedInquiry) -> str:
    c = inquiry.contact
    return "\n".join(
        [
            f"Channel: {inquiry.source.value}",
            f"Sender name: {c.name or 'unknown'}",
            f"Sender email: {c.email or 'unknown'}",
            f"Sender phone: {c.phone or 'unknown'}",
            f"Company (from form field): {c.company or 'unknown'}",
            f"Subject: {inquiry.subject or '(none)'}",
            "",
            "<message>",
            inquiry.body,
            "</message>",
        ]
    )


class GeminiClassifier:
    def __init__(self, api_key: str, model: str) -> None:
        self._client = genai.Client(
            api_key=api_key or None,
            http_options=types.HttpOptions(
                timeout=60_000,  # ms
                retry_options=types.HttpRetryOptions(attempts=3, initial_delay=1.0, max_delay=20.0),
            ),
        )
        self._model = model

    async def classify(self, inquiry: NormalizedInquiry) -> ClassificationResult:
        response = await self._client.aio.models.generate_content(
            model=self._model,
            contents=render_inquiry(inquiry),
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_json_schema=SCHEMA,
                max_output_tokens=4000,
            ),
        )
        if response.prompt_feedback and response.prompt_feedback.block_reason:
            raise ClassificationError(f"Gemini blocked the request: {response.prompt_feedback.block_reason}")
        candidate = response.candidates[0] if response.candidates else None
        finish = candidate.finish_reason if candidate else None
        if not response.text:
            raise ClassificationError(f"Gemini returned no text (finish_reason: {finish})")
        try:
            classification = Classification.model_validate_json(response.text)
        except ValidationError as exc:
            raise ClassificationError(
                f"Gemini output did not match the schema (finish_reason: {finish}): {exc}"
            ) from exc
        usage = response.usage_metadata.model_dump(exclude_none=True) if response.usage_metadata else {}
        return ClassificationResult(classification, response.model_version or self._model, usage)

    async def close(self) -> None:
        await self._client.aio.aclose()


class StubClassifier:
    """Keyword heuristic for local development and demos without an API key. Not for production."""

    SPAM = re.compile(r"\b(seo|rankings?|backlinks?|partnership|guarantee|crypto|demo this week)\b", re.I)
    CANDIDATE = re.compile(
        r"\b(cv|resume|looking for (work|a job)|job seeker|available immediately|apply)\b", re.I
    )
    URGENT = re.compile(r"\b(urgent|asap|monday|this week|immediately|tomorrow)\b", re.I)
    HIRING = re.compile(r"\b(hire|hiring|recruit\w*|staff|vacanc\w*|need \d+|drivers?|role)\b", re.I)

    async def classify(self, inquiry: NormalizedInquiry) -> ClassificationResult:
        text = f"{inquiry.subject or ''} {inquiry.body}"
        if self.SPAM.search(text):
            kind = "spam"
        elif self.CANDIDATE.search(text):
            kind = "candidate"
        else:
            kind = "employer"
        urgent = bool(self.URGENT.search(text))
        sure = kind != "employer" or bool(self.HIRING.search(text))
        c = inquiry.contact
        classification = Classification(
            type=kind,
            confidence=0.9 if sure else 0.4,
            reasoning=f"Stub classifier keyword match ({kind})",
            name=c.name,
            company=c.company,
            role=None,
            urgency="low" if kind == "spam" else ("high" if urgent else "medium"),
            urgency_reason="Time-sensitive wording" if urgent else "No deadline mentioned",
            email=c.email,
            phone=c.phone,
            location=None,
            summary=inquiry.body[:200],
            draft_reply=None
            if kind == "spam"
            else "Thanks for getting in touch. A member of the team will reply shortly.\n\nThe team",
        )
        return ClassificationResult(classification, "stub")

    async def close(self) -> None: ...
