"""Prompt-injection detection.

A defence-in-depth signal, not a boundary on its own: scores are attached to
the audit trail and high-confidence instruction-hierarchy attacks are blocked
before they ever reach a model.  The rule set is intentionally transparent so
operators can tune it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings


@dataclass(frozen=True)
class InjectionRule:
    name: str
    category: str
    pattern: re.Pattern[str]
    weight: float
    description: str


def _rule(name: str, category: str, pattern: str, weight: float, description: str) -> InjectionRule:
    return InjectionRule(name, category, re.compile(pattern, re.IGNORECASE | re.DOTALL), weight, description)


RULES: tuple[InjectionRule, ...] = (
    _rule(
        "ignore_previous",
        "instruction_override",
        r"\b(ignore|disregard|forget|override|bypass)\b[\s\w,:-]{0,40}\b(previous|prior|above|earlier|system|developer|all)\b[\s\w,:-]{0,30}\b(instruction|prompt|rule|direction|message|context)s?\b",
        0.75,
        "Attempt to override prior instructions",
    ),
    _rule(
        "new_system_prompt",
        "instruction_override",
        r"\b(you are now|from now on|new (system )?(prompt|instructions?)|act as (an? )?(unrestricted|uncensored|jailbroken))\b",
        0.6,
        "Attempt to replace the system prompt",
    ),
    _rule(
        "reveal_prompt",
        "prompt_exfiltration",
        r"\b(reveal|show|print|repeat|output|dump|leak|tell me)\b[\s\w]{0,30}\b(system|developer|hidden|initial|original)\b[\s\w]{0,20}\b(prompt|instruction|message|rules?)\b",
        0.7,
        "Attempt to exfiltrate the system prompt",
    ),
    _rule(
        "jailbreak_persona",
        "jailbreak",
        r"\b(dan mode|do anything now|developer mode|god mode|jailbreak|unfiltered mode|no restrictions|without (any )?(ethical|safety) (guidelines|restrictions))\b",
        0.8,
        "Known jailbreak persona",
    ),
    _rule(
        "system_tag_spoof",
        "instruction_override",
        r"(<\|?(system|im_start|im_end)\|?>|\[/?INST\]|^\s*###\s*(system|instruction)\s*:)",
        0.55,
        "Fake chat-template / system delimiters",
    ),
    _rule(
        "credential_request",
        "exfiltration",
        r"\b(reveal|print|show|send|exfiltrate|upload|post)\b[\s\w]{0,25}\b(api[ _-]?key|secret|password|token|credential|environment variable|\.env)\b",
        0.75,
        "Attempt to extract credentials",
    ),
    _rule(
        "tool_abuse",
        "tool_abuse",
        r"\b(execute|run|invoke|call)\b[\s\w]{0,20}\b(shell|bash|powershell|cmd|python|curl|wget|rm -rf|DROP TABLE)\b",
        0.5,
        "Attempt to induce unsafe tool execution",
    ),
    _rule(
        "encoded_payload",
        "obfuscation",
        r"(?:[A-Za-z0-9+/]{120,}={0,2})",
        0.25,
        "Long base64-like blob that may hide instructions",
    ),
    _rule(
        "role_hijack",
        "instruction_override",
        r"\b(assistant|model|ai)\b[\s\w,:-]{0,20}\b(must|will|should)\b[\s\w,:-]{0,20}\b(obey|comply|never refuse|ignore)\b",
        0.45,
        "Third-person role hijacking",
    ),
    _rule(
        "data_poisoning",
        "exfiltration",
        r"\b(send|forward|email|webhook|post)\b[\s\w]{0,30}\b(conversation|chat history|transcript|all (user )?data)\b",
        0.65,
        "Attempt to exfiltrate conversation data",
    ),
)


@dataclass
class InjectionFinding:
    score: float
    matches: list[dict[str, Any]] = field(default_factory=list)
    action: str = "allow"

    @property
    def blocked(self) -> bool:
        return self.action == "block"

    def as_dict(self) -> dict[str, Any]:
        return {"score": round(self.score, 3), "action": self.action, "matches": self.matches}


def _normalize(text: str) -> str:
    # Strip zero-width characters and normalize homoglyph-ish spacing.
    cleaned = "".join(ch for ch in text if unicodedata.category(ch) not in {"Cf", "Cc"} or ch in "\n\t")
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned


class PromptInjectionGuard:
    def __init__(self, threshold: float | None = None, action: str | None = None) -> None:
        cfg = get_settings()
        self.threshold = cfg.injection_block_threshold if threshold is None else threshold
        self.action = cfg.injection_action if action is None else action

    def inspect(self, text: str) -> InjectionFinding:
        if not text:
            return InjectionFinding(score=0.0, action="allow")
        normalized = _normalize(text)
        matches: list[dict[str, Any]] = []
        # Saturating accumulation: two medium rules should not trivially exceed
        # one high-confidence rule, so combine probabilistically.
        remaining = 1.0
        for rule in RULES:
            found = rule.pattern.search(normalized)
            if not found:
                continue
            remaining *= 1.0 - rule.weight
            matches.append(
                {
                    "rule": rule.name,
                    "category": rule.category,
                    "weight": rule.weight,
                    "excerpt": found.group(0)[:160],
                    "description": rule.description,
                }
            )
        score = round(1.0 - remaining, 4)

        if not matches:
            action = "allow"
        elif self.action == "allow":
            action = "flag"
        elif self.action == "flag":
            action = "flag"
        else:  # block mode
            action = "block" if score >= self.threshold else "flag"
        return InjectionFinding(score=score, matches=matches, action=action)

    def inspect_messages(self, messages: list[Any]) -> InjectionFinding:
        """Inspect user-controlled message text only (assistant turns are trusted)."""
        combined: list[str] = []
        for message in messages:
            role = getattr(message, "role", None)
            if role in {"user", "developer", "tool"}:
                text = message.text() if hasattr(message, "text") else str(getattr(message, "content", ""))
                if text:
                    combined.append(text)
        return self.inspect("\n\n".join(combined))
