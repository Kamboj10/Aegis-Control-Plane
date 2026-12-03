"""Self-updating registry package."""

from app.registry.knowledge import build_knowledge
from app.registry.sync import ModelRegistrySync, knowledge_as_prompt, last_sync_age_seconds

__all__ = [
    "ModelRegistrySync",
    "build_knowledge",
    "knowledge_as_prompt",
    "last_sync_age_seconds",
]
