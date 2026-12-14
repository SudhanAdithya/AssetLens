"""Run one document through the agent. Thin wrapper kept for a stable import path."""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable, Optional

from .agent import AgentConfig, run, slug
from .config import settings
from .schema import AssetRecord, DocumentSummary


def process(path: str | Path, provider: str | None = None, config: Optional[AgentConfig] = None,
            history: Iterable[AssetRecord] | Callable = ()) -> tuple[DocumentSummary, list[AssetRecord], list[dict]]:
    """Parse, extract, resolve, verify, geocode and validate one document.

    Returns the document summary, its asset records (accepted or in review)
    and the agent trace.
    """
    if config is None:
        config = AgentConfig.from_settings(settings(), provider)
    elif provider:
        config = config.but(provider=provider)
    return run(path, config, history)


__all__ = ["process", "slug", "AgentConfig"]
