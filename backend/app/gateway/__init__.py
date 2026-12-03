"""OpenAI-compatible gateway package."""

from app.gateway.proxy import router as gateway_router

__all__ = ["gateway_router"]
