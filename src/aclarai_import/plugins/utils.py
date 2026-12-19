"""Shared normalization and registry conversion for both legacy entry points."""

import json
import logging
from datetime import datetime
from pathlib import Path

from .._raw import is_generated
from ..plugin_interface import MarkdownOutput, Plugin, UnknownFormatError

logger = logging.getLogger(__name__)


def _defaults(md: MarkdownOutput, path: Path, *, tier1: bool) -> MarkdownOutput:
    meta = md.metadata or {}
    created = meta.get("created_at")
    if not created:
        try:
            created = datetime.fromtimestamp(path.stat().st_mtime).isoformat()
        except OSError:
            if not tier1:
                raise
            created = datetime.now().isoformat()
    title = md.title
    text = md.markdown_text
    if tier1:
        # The older import_system helper substituted literal placeholders.
        if "PLACEHOLDER" in text:
            text = text.replace("PLACEHOLDER", created)
    elif not title:
        title = meta.get("title")
    return MarkdownOutput(
        title=title or f"Conversation last modified at {created}",
        markdown_text=text,
        metadata={
            "created_at": created,
            "participants": meta.get("participants", ["user", "assistant"]),
            "message_count": meta.get("message_count", 0),
            "duration_sec": meta.get("duration_sec"),
            "plugin_metadata": meta.get("plugin_metadata", {}),
        },
    )


def ensure_defaults(md: MarkdownOutput, path: Path) -> MarkdownOutput:
    """Fill absent metadata from the file and preserve the plugin's Markdown."""
    return _defaults(md, path, tier1=False)


def _convert(
    input_path: Path, registry: list[Plugin], raw_input: str, *, tier1: bool
) -> list[MarkdownOutput]:
    if is_generated(raw_input):
        raise UnknownFormatError("Generated or reviewed material is not raw input")
    for plugin in registry:
        if plugin.can_accept(raw_input):
            try:
                outputs = plugin.convert(raw_input, input_path)
                return [_defaults(md, input_path, tier1=tier1) for md in outputs]
            except Exception as error:
                # Registry APIs try the next plugin. ImportOrchestrator instead
                # reports an error from the first accepting plugin to its UI.
                logger.warning(
                    "Plugin %s failed to convert input (%s)",
                    type(plugin).__name__,
                    type(error).__name__,
                )
    raise UnknownFormatError(f"No plugin could handle file: {input_path}")


def convert_file_to_markdowns(
    input_path: Path, registry: list[Plugin]
) -> list[MarkdownOutput]:
    """Try plugins in order for a UTF-8 source."""
    return _convert(
        input_path, registry, input_path.read_text(encoding="utf-8"), tier1=False
    )


def _tier1_header(title: str, metadata: dict) -> str:
    """Render the standard five Tier 1 comments and the blank separator."""
    return (
        f"<!-- aclarai:title={title} -->\n"
        f"<!-- aclarai:created_at={metadata.get('created_at', '')} -->\n"
        f"<!-- aclarai:participants={json.dumps(metadata.get('participants', []))} -->\n"
        f"<!-- aclarai:message_count={metadata.get('message_count', 0)} -->\n"
        f"<!-- aclarai:plugin_metadata={json.dumps(metadata.get('plugin_metadata', {}))} -->\n\n"
    )
