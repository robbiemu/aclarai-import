"""Attributed raw sources. Conversion never grants authority to publish."""

import re
from hashlib import sha256
from pathlib import Path

from aclarai_contracts import Document, Passage, Ref, Scope

from ._raw import is_generated
from .chats import parse_chats
from .import_system import DuplicateDetectionError, ImportSystemError, Tier1ImportSystem
from .plugin_interface import MarkdownOutput, Plugin, UnknownFormatError
from .plugin_manager import (
    ImportOrchestrator,
    ImportResult,
    ImportStatus,
    PluginManager,
)
from .plugins import DefaultPlugin, convert_file_to_markdowns, ensure_defaults

API_VERSION = 1

__all__ = [
    "API_VERSION",
    "convert",
    "document",
    "parse_chats",
    "Plugin",
    "MarkdownOutput",
    "UnknownFormatError",
    "ImportOrchestrator",
    "ImportResult",
    "ImportStatus",
    "PluginManager",
    "DefaultPlugin",
    "convert_file_to_markdowns",
    "ensure_defaults",
    "DuplicateDetectionError",
    "ImportSystemError",
    "Tier1ImportSystem",
]


def document(
    scope: Scope, source_id: str, text: str, kind: str, *, title="", author=""
) -> Document:
    if kind not in {"conversation", "paper", "experiment", "markdown"}:
        raise ValueError("unsupported raw format")
    if scope.provider == "hindsight" or is_generated(text):
        raise ValueError("existing knowledge and generated text are not raw inputs")
    revision = sha256(text.encode()).hexdigest()
    blocks = []
    pattern = (
        r"[^\r\n]+"
        if kind == "conversation"
        else r"\S[^\r\n]*(?:\r?\n(?![ \t]*\r?\n)[^\r\n]+)*"
    )
    for m in re.finditer(pattern, text):
        start = m.start()
        role = author
        if kind == "conversation":
            who = re.match(r"([^:\r\n]{1,80}):[ \t]+", m[0])
            if who:
                role = who[1].strip()
                start += who.end()
        if text[start : m.end()].strip():
            blocks.append(
                Passage(
                    source_id,
                    revision,
                    text[start : m.end()],
                    start,
                    m.end(),
                    title,
                    role,
                )
            )
    if not blocks:
        raise ValueError("empty raw document")
    if not isinstance(source_id, str):
        raise ValueError("invalid source ID")
    # Extraction appends passage and candidate positions to this unit ID.
    # Keep those names distinct within a scope even for identical source text.
    unit_id = "document/" + sha256(source_id.encode("utf-8")).hexdigest()
    return Document(
        Ref(scope, source_id, unit_id, revision, 0, len(text)),
        kind,
        tuple(blocks),
        author,
    )


def convert(manager, scope, source_id, path: Path):
    """Explicit bridge for the legacy PluginManager and its format entry points.

    Converted spans refer to the rendered artifact, never to inferred locations in
    the raw file. The parent hash identifies the distinct original bytes.
    """
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    if scope.provider == "hindsight" or is_generated(text):
        raise ValueError("not an eligible raw input")
    plugin = manager.find_accepting_plugin(text)
    if plugin is None:
        raise ValueError("no format plugin")
    result = []
    for i, output in enumerate(plugin.convert(text, path)):
        doc = document(
            scope,
            f"{source_id}/{i}",
            output.markdown_text,
            "markdown",
            title=output.title,
            author=(output.metadata or {}).get("author", ""),
        )
        doc.metadata.update(
            {
                "aclarai-import": {
                    "source": source_id,
                    "sha256": sha256(raw).hexdigest(),
                    "converter": type(plugin).__name__,
                }
            }
        )
        result.append(doc)
    return tuple(result)
