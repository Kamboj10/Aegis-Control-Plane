"""Input-aware modality & task routing.

Runs before HybridRouter. Classifies incoming text + attachments into a task
and enforces local-first routing for document Q&A / PII-sensitive input.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from app.security.pii import PIIRedactor

Task = Literal[
    "document_qa", "vision", "sensitive_text", "complex_reasoning",
    "code_generation", "chat",
]

_DOC_EXT = (".pdf", ".txt", ".md", ".csv", ".json", ".docx", ".xlsx", ".pptx")
_IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff")
_LOCAL_CONTEXT = 32768          # gemma3:1b context_length
_MAX_LOCAL_CHARS = 24_000       # ~6k tokens safe for gemma3:1b
_CODE_HINTS = (
    "refactor", "implement", "function", "class", "bug", "stack trace",
    "traceback", "compile", "typescript", "python", "regex", "sql", "api",
    "schema", "diff", "test", "error",
)
_REASON_HINTS = (
    "analyze", "analysis", "architecture", "design", "plan", "compare",
    "tradeoff", "step by step", "reason", "prove", "explain in depth",
)

_pii = PIIRedactor()


@dataclass
class ClassifiedInput:
    task: Task = "chat"
    has_pdf_or_document: bool = False
    has_image: bool = False
    has_pii_or_secrets: bool = False
    complex_reasoning: bool = False
    code_generation: bool = False
    force_local: bool = False
    has_cloud_override: bool = False
    has_local_override: bool = False
    token_estimate: int = 0
    char_estimate: int = 0
    local_context_length: int = _LOCAL_CONTEXT
    fits_local_context: bool = True
    requires_vision_model: bool = False
    attachments: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


class InputClassifier:
    """Classify raw request + context attachments before provider selection."""

    def __init__(self, local_context_length: int = _LOCAL_CONTEXT) -> None:
        self.local_context_length = local_context_length

    def classify(
        self,
        *,
        text: str = "",
        messages: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        requested_model: str | None = None,
        local_vision_available: bool = False,
        max_local_chars: int = _MAX_LOCAL_CHARS,
    ) -> ClassifiedInput:
        ctx = context or {}
        raw = (text or "").strip()
        if not raw and messages:
            raw = "\n".join(str(m.get("content", "")) for m in messages if isinstance(m, dict))

        attachments = self._collect_attachments(raw, ctx, messages)
        has_doc = self._has_doc(raw, attachments)
        has_img = self._has_img(attachments)
        has_pii = self._has_pii(raw)
        low = raw.lower()
        explicit_cloud = (requested_model or "").strip().lower().startswith(("cloud/", "openai/")) or "cloud/" in low
        explicit_local = (requested_model or "").strip().lower().startswith(("local/", "ollama/"))

        code = any(h in low for h in _CODE_HINTS)
        reasoning = len(raw) > 400 or any(h in low for h in _REASON_HINTS)

        if has_img:
            task: Task = "vision"
        elif has_doc:
            task = "document_qa"
        elif has_pii:
            task = "sensitive_text"
        elif code:
            task = "code_generation"
        elif reasoning:
            task = "complex_reasoning"
        else:
            task = "chat"

        # Local-first for document Q&A + PII; unless user explicitly says cloud/ or doc too big for local ctx
        force_local = (has_doc or has_pii) and not explicit_cloud
        if has_doc and len(raw) > max_local_chars:
            force_local = False  # exceeds local context_length -> allow cloud unless explicit local

        chars = len(raw)
        return ClassifiedInput(
            task=task,
            has_pdf_or_document=has_doc,
            has_image=has_img,
            has_pii_or_secrets=has_pii,
            complex_reasoning=reasoning,
            code_generation=code,
            force_local=force_local,
            has_cloud_override=explicit_cloud,
            has_local_override=explicit_local,
            token_estimate=max(1, chars // 4),
            char_estimate=chars,
            local_context_length=self.local_context_length,
            fits_local_context=chars <= max_local_chars,
            requires_vision_model=has_img and not local_vision_available,
            attachments=attachments,
            notes=["local vision model not found; needs cloud vision"] if has_img and not local_vision_available else [],
        )

    def _collect_attachments(self, raw, ctx, messages) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for src in (ctx.get("attachments"), ctx.get("files")):
            if isinstance(src, list):
                out.extend(a for a in src if isinstance(a, (str, dict)))
        if isinstance(messages, list):
            for m in messages:
                if not isinstance(m, dict):
                    continue
                c = m.get("content")
                if isinstance(c, list):  # OpenAI multimodal content parts
                    for part in c:
                        if isinstance(part, dict) and part.get("type") in ("image_url", "input_image"):
                            out.append({"kind": "image", **part})
                        elif isinstance(part, dict) and part.get("type") == "file":
                            out.append({"kind": "file", **part})
        if "[ATTACHED_PDF]" in raw or "BEGIN ATTACHED DOCUMENT" in raw:
            out.append({"kind": "document", "name": "attached"})
        return out

    def _has_doc(self, raw: str, attachments: list[dict[str, Any]]) -> bool:
        if "[ATTACHED_PDF]" in raw or "BEGIN ATTACHED DOCUMENT" in raw:
            return True
        for a in attachments:
            s = a.lower() if isinstance(a, str) else str(a.get("name") or a.get("filename") or a.get("url") or a.get("kind") or "").lower()
            if s.endswith(_DOC_EXT) or "pdf" in s or a.get("kind") == "document" or a.get("kind") == "file":
                return True
        return False

    def _has_img(self, attachments: list[dict[str, Any]]) -> bool:
        for a in attachments:
            s = a.lower() if isinstance(a, str) else str(a.get("name") or a.get("filename") or a.get("url") or a.get("mime") or a.get("type") or a.get("kind") or "").lower()
            if s.endswith(_IMG_EXT) or "image" in s or s == "vision" or a.get("type") == "image_url":
                return True
        return False

    def _has_pii(self, raw: str) -> bool:
        try:
            report = _pii.inspect(raw)
            return bool(report.findings or report.counts or report.redacted_text != raw)
        except Exception:
            return bool(re.search(r"(sk-|api[_-]?key|password|secret|ssn|\b\d{3}-\d{2}-\d{4}\b)", raw, re.I))


# default singleton
input_classifier = InputClassifier()
