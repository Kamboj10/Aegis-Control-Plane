"""PII detection and redaction for prompts and logs.

Redaction happens *before* content leaves the control plane, so even a cloud
route never receives the raw identifiers.  Findings never contain the matched
value itself — only the category and location — so the audit trail cannot
become a secondary PII leak.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings

EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
CREDIT_CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
SSN = re.compile(r"\b(?!000|666|9\d{2})\d{3}[-\s]?(?!00)\d{2}[-\s]?(?!0000)\d{4}\b")
PHONE = re.compile(r"(?<![\w.])(?:\+\d{1,3}[\s.\-]?)?(?:\(?\d{2,4}\)?[\s.\-]?){2,4}\d{2,4}(?![\w.])")
IPV4 = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
API_KEY = re.compile(
    r"\b(?:sk-[A-Za-z0-9_\-]{16,}|sk-aegis-[A-Za-z0-9_\-]{16,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b"
)
JWT = re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")
AADHAAR = re.compile(r"\b[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}\b")


def luhn_valid(number: str) -> bool:
    digits = [int(ch) for ch in re.sub(r"\D", "", number)]
    if len(digits) < 12:
        return False
    checksum = 0
    parity = len(digits) % 2
    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0


@dataclass(frozen=True)
class PIIPattern:
    kind: str
    regex: re.Pattern[str]
    validator: Any = None


PATTERNS: tuple[PIIPattern, ...] = (
    PIIPattern("email", EMAIL),
    PIIPattern("credit_card", CREDIT_CARD, luhn_valid),
    PIIPattern("ssn", SSN),
    PIIPattern("api_key", API_KEY),
    PIIPattern("jwt", JWT),
    PIIPattern("iban", IBAN),
    PIIPattern("aadhaar", AADHAAR),
    PIIPattern("ipv4", IPV4),
    PIIPattern("phone", PHONE),
)


@dataclass
class PIIFinding:
    kind: str
    start: int
    end: int


@dataclass
class PIIReport:
    findings: list[dict[str, Any]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    redacted_text: str = ""
    blocked: bool = False

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def _phone_plausible(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    return 7 <= len(digits) <= 15


class PIIRedactor:
    def __init__(self, action: str | None = None) -> None:
        cfg = get_settings()
        self.action = (action or cfg.pii_action).lower()

    def inspect(self, text: str) -> PIIReport:
        if not text:
            return PIIReport(redacted_text=text)
        candidates: list[tuple[int, int, str]] = []
        for pattern in PATTERNS:
            for match in pattern.regex.finditer(text):
                value = match.group(0)
                if pattern.kind == "phone" and not _phone_plausible(value):
                    continue
                if pattern.validator is not None and not pattern.validator(value):
                    continue
                candidates.append((match.start(), match.end(), pattern.kind))

        # Prefer the longest match for overlapping spans (e.g. phone vs ssn).
        candidates.sort(key=lambda item: (item[0], -(item[1] - item[0])))
        selected: list[tuple[int, int, str]] = []
        last_end = -1
        for start, end, kind in candidates:
            if start < last_end:
                continue
            selected.append((start, end, kind))
            last_end = end

        counts: dict[str, int] = {}
        findings: list[dict[str, Any]] = []
        for start, end, kind in selected:
            counts[kind] = counts.get(kind, 0) + 1
            findings.append({"kind": kind, "start": start, "end": end, "replacement": f"[REDACTED_{kind.upper()}_{counts[kind]}]"})

        if not selected:
            return PIIReport(redacted_text=text)

        if self.action == "block":
            return PIIReport(findings=findings, counts=counts, redacted_text=text, blocked=True)

        if self.action == "allow":
            return PIIReport(findings=findings, counts=counts, redacted_text=text)

        pieces: list[str] = []
        cursor = 0
        for start, end, kind in selected:
            number = sum(1 for f in findings if f["start"] < start and f["kind"] == kind) + 1
            pieces.append(text[cursor:start])
            pieces.append(f"[REDACTED_{kind.upper()}_{number}]")
            cursor = end
        pieces.append(text[cursor:])
        return PIIReport(findings=findings, counts=counts, redacted_text="".join(pieces))

    def redact(self, text: str) -> str:
        return self.inspect(text).redacted_text

    def redact_message_payload(self, messages: list[Any]) -> tuple[list[dict[str, Any]], PIIReport]:
        """Return provider-ready message dicts with text fields redacted."""
        payload: list[dict[str, Any]] = []
        aggregate = PIIReport()
        for message in messages:
            data = message.model_dump(exclude_none=True) if hasattr(message, "model_dump") else dict(message)
            content = data.get("content")
            if isinstance(content, str):
                report = self.inspect(content)
                data["content"] = report.redacted_text
                aggregate = _merge_reports(aggregate, report)
            elif isinstance(content, list):
                new_parts: list[dict[str, Any]] = []
                for part in content:
                    part_copy = dict(part)
                    if isinstance(part_copy.get("text"), str):
                        report = self.inspect(part_copy["text"])
                        part_copy["text"] = report.redacted_text
                        aggregate = _merge_reports(aggregate, report)
                    new_parts.append(part_copy)
                data["content"] = new_parts
            payload.append(data)
        return payload, aggregate


def _merge_reports(left: PIIReport, right: PIIReport) -> PIIReport:
    counts = dict(left.counts)
    for kind, count in right.counts.items():
        counts[kind] = counts.get(kind, 0) + count
    findings = left.findings + [dict(item, start=item["start"]) for item in right.findings]
    return PIIReport(
        findings=findings,
        counts=counts,
        redacted_text="",
        blocked=left.blocked or right.blocked,
    )
