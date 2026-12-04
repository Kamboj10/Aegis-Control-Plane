"""AI administrative copilot API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_agent.copilot import CopilotError, CopilotService, _memory_load
from app.admin_agent.tools import tool_catalog_payload
from app.database import get_session
from app.models import TenantKey
from app.schemas.internal import CopilotChatRequest, CopilotChatResponse, ToolInfo
from app.security import require_operator

router = APIRouter(prefix="/api/copilot", tags=["AI Copilot"])


@router.get("/tools", response_model=list[ToolInfo])
async def list_tools(actor: TenantKey = Depends(require_operator)) -> list[ToolInfo]:
    return [ToolInfo(**item) for item in tool_catalog_payload()]


@router.get("/history")
async def copilot_history(
    request: Request,
    actor: TenantKey = Depends(require_operator),
    session_id: str | None = None,
) -> list[dict]:
    """Return conversation memory (prior turns) for this actor + session."""
    ctx = {"session_id": session_id} if session_id else None
    return _memory_load(request.app.state, actor, ctx)


@router.post("/chat", response_model=CopilotChatResponse)
async def chat(
    payload: CopilotChatRequest,
    request: Request,
    actor: TenantKey = Depends(require_operator),
    session: AsyncSession = Depends(get_session),
) -> CopilotChatResponse:
    service = CopilotService(session, app_state=request.app.state)
    try:
        return await service.chat(
            actor=actor,
            message=payload.message,
            execute_safe_tools=payload.execute_safe_tools,
            request=request,
            context=payload.context,
        )
    except CopilotError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - defensive boundary
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"copilot failed: {type(exc).__name__}",
        ) from exc
