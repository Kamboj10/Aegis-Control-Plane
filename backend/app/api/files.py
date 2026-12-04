"""File text extraction. Local-first; no cloud needed. PDF -> text via pypdf."""
from __future__ import annotations

import io
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status

from app.models import TenantKey
from app.security import require_operator

router = APIRouter(prefix="/api/files", tags=["Files"])

MAX_LOCAL_CHARS = 24_000  # safe for gemma3:1b (32768 ctx)
_ALLOWED = {".pdf", ".txt", ".md", ".csv", ".json"}


def extract_text(filename: str, data: bytes, max_chars: int = MAX_LOCAL_CHARS) -> dict:
    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=f"unsupported type: {ext}")
    page_count = 1
    if ext == ".pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(data))
            page_count = len(reader.pages)
            text = "\n\n".join((p.extract_text() or "") for p in reader.pages)
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"pdf parse failed: {type(exc).__name__}") from exc
    else:
        text = data.decode("utf-8", errors="replace")
    char_count = len(text)
    truncated = char_count > max_chars
    if truncated:
        text = text[:max_chars] + "\n\n[...truncated to fit local model context...]"
    return {
        "filename": filename,
        "page_count": page_count,
        "char_count": char_count,
        "extracted_text": text,
        "truncated": truncated,
        "model_hint": "local",
        "provider": "local",
        "model": "gemma3:1b",
    }


@router.post("/extract")
async def extract(file: UploadFile, actor: TenantKey = Depends(require_operator)) -> dict:
    data = await file.read()
    return extract_text(file.filename or "upload", data)
