"""Reject generated or reviewed material before handing input to a plugin."""

from pathlib import Path


def is_generated(text: str) -> bool:
    return "hindsight-generated" in text or "<!-- aclarai:review " in text


def read_legacy_text(path: Path) -> str:
    """Tier 1 files historically also accepted Latin-1 exports."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="latin-1")
