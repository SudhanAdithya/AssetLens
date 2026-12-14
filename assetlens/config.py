"""Settings, read from environment variables (and a .env file if present).

Every setting has an offline default so a fresh clone runs with no keys and no
network: the heuristic extractor, the bundled gazetteer, the bundled FEMA NRI
county ratings and SQLite.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

_PKG = Path(__file__).resolve().parent
# Project root: the repository when running from a checkout, else ASSETLENS_HOME or the working directory
ROOT = (_PKG.parent if (_PKG.parent / "pyproject.toml").exists()
        else Path(os.getenv("ASSETLENS_HOME", Path.cwd())).resolve())
DATA = _PKG / "data"


def load_dotenv(path: Path | None = None) -> None:
    """Minimal .env loader: KEY=VALUE lines, existing environment wins."""
    path = path or ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    llm: str = "heuristic"
    llm_model: str | None = None
    use_images: bool = True
    online_geocode: bool = False
    online_hazards: bool = False
    hazard_model: str = "nri"
    database_url: str = ""
    db_path: str = "var/assetlens.db"
    page_cache: str = "var/pages"
    orchestrator: str = "builtin"
    max_repair_rounds: int = 1
    alert_webhook: str | None = None
    ocr_lang: str = "eng"
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        return cls(
            llm=os.getenv("ASSETLENS_LLM", "heuristic").lower(),
            llm_model=os.getenv("ASSETLENS_LLM_MODEL") or None,
            use_images=_flag("ASSETLENS_USE_IMAGES", True),
            online_geocode=_flag("ASSETLENS_ONLINE_GEOCODE", False),
            online_hazards=_flag("ASSETLENS_ONLINE_HAZARDS", False),
            hazard_model=os.getenv("ASSETLENS_HAZARD_MODEL", "nri").lower(),
            database_url=os.getenv("ASSETLENS_DATABASE_URL", ""),
            db_path=os.getenv("ASSETLENS_DB", "var/assetlens.db"),
            page_cache=os.getenv("ASSETLENS_PAGE_CACHE", "var/pages"),
            orchestrator=os.getenv("ASSETLENS_ORCHESTRATOR", "builtin").lower(),
            max_repair_rounds=int(os.getenv("ASSETLENS_MAX_REPAIR_ROUNDS", "1")),
            alert_webhook=os.getenv("ASSETLENS_ALERT_WEBHOOK") or None,
            ocr_lang=os.getenv("ASSETLENS_OCR_LANG", "eng"),
        )


def settings() -> Settings:
    return Settings.from_env()
