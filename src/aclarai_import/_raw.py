"""Reject generated or reviewed material before handing input to a plugin."""

from pathlib import Path


def is_generated(text: str) -> bool:
    return any(
        marker in text.casefold()
        for marker in (
            "hindsight-generated",
            "aclarai-generated",
            "<!-- aclarai:review",
        )
    )


def read_legacy_text(path: Path) -> str:
    """Tier 1 files historically also accepted Latin-1 exports."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="latin-1")
