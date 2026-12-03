"""Human-in-the-loop approval API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_agent.hitl import (
    ApprovalEngine,
    TicketConflict,
    TicketError,
    TicketExpired,
    TicketNotFound,
    ticket_out,
)
from app.database import get_session
from app.models import TenantKey
from app.schemas.internal import MessageResponse, TicketDecision, TicketOut
from app.security import require_admin, require_auditor

router = APIRouter(prefix="/api/hitl", tags=["Human-in-the-Loop"])


@router.get("/tickets", response_model=list[TicketOut])
async def list_tickets(
    request: Request,
    status_filter: str | None = Query(default=None, alias="status", max_length=16),
    limit: int = Query(default=50, ge=1, le=200),
    actor: TenantKey = Depends(require_auditor),
    session: AsyncSession = Depends(get_session),
) -> list[TicketOut]:
    engine = ApprovalEngine(session, app_state=request.app.state)
    rows = await engine.list_tickets(status=status_filter, limit=limit)
    reveal = actor.role == "admin"
    return [ticket_out(row, reveal_secrets=reveal) for row in rows]


@router.get("/tickets/{ticket_id}", response_model=TicketOut)
async def get_ticket(
    ticket_id: str,
    request: Request,
    actor: TenantKey = Depends(require_auditor),
    session: AsyncSession = Depends(get_session),
) -> TicketOut:
    engine = ApprovalEngine(session, app_state=request.app.state)
    try:
        ticket = await engine.get_ticket(ticket_id)
    except TicketNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return ticket_out(ticket, reveal_secrets=actor.role == "admin")


@router.post("/tickets/{ticket_id}/approve", response_model=TicketOut)
async def approve_ticket(
    ticket_id: str,
    payload: TicketDecision,
    request: Request,
    actor: TenantKey = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> TicketOut:
    engine = ApprovalEngine(session, app_state=request.app.state)
    try:
        ticket = await engine.decide(ticket_id, approve=True, actor=actor, note=payload.note)
        await session.commit()
    except TicketNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TicketExpired as exc:
        await session.commit()
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc
    except TicketConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except TicketError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return ticket_out(ticket, reveal_secrets=True)


@router.post("/tickets/{ticket_id}/reject", response_model=TicketOut)
async def reject_ticket(
    ticket_id: str,
    payload: TicketDecision,
    request: Request,
    actor: TenantKey = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> TicketOut:
    engine = ApprovalEngine(session, app_state=request.app.state)
    try:
        ticket = await engine.decide(ticket_id, approve=False, actor=actor, note=payload.note)
        await session.commit()
    except TicketNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TicketExpired as exc:
        await session.commit()
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc
    except TicketConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except TicketError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return ticket_out(ticket, reveal_secrets=True)


@router.post("/purge", response_model=MessageResponse)
async def purge_tickets(
    request: Request,
    actor: TenantKey = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> MessageResponse:
    engine = ApprovalEngine(session, app_state=request.app.state)
    count = await engine.purge_expired()
    await session.commit()
    return MessageResponse(ok=True, message=f"Expired {count} stale ticket(s).")
