"""Strict, offline import of complete conversation records from a user-selected file."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from aclarai_contracts import Document, Passage, Ref, Scope

from ._raw import is_generated
from .plugins.default_plugin import ConversationExtractorAgent, mapped_conversation


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _hash(*parts) -> str:
    return hashlib.sha256(
        json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _string(value) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("expected nonempty text")
    if is_generated(value):
        raise ValueError("generated text cannot be a source")
    return value


def _plain(text: str, path: Path):
    # The compatibility plugin ignores unmatched lines. For vault imports an
    # unmatched line might be part of a multi-line reply, so reject the record.
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines or any(
        not re.match(
            r"^(?:ENTRY\s*\[[^]]+\]\s*[^>]+\s*>>\s*|[^:]+:\s+)\S", line.strip()
        )
        for line in lines
    ):
        raise ValueError("expected one attributed turn per line")
    result = ConversationExtractorAgent().extract_conversations(text, path)
    if len(result) != 1 or len(result[0]["messages"]) != len(lines):
        raise ValueError("partial transcript")
    return [(m["speaker"], m["text"]) for m in result[0]["messages"]]


def _record(row, path: Path, *, batch: bool):
    if isinstance(row, str) and path.suffix.lower() in {".txt", ".md"}:
        return "transcript", path.name, "", _plain(row, path)
    if not isinstance(row, dict):
        raise ValueError("unsupported conversation")
    if "mapping" in row or "current_node" in row:
        if "mapping" not in row:
            raise ValueError("missing mapping")
        selected = mapped_conversation(row)
        if not selected:
            raise ValueError("incomplete selected branch")
        turns = [(m["speaker"], m["text"]) for m in selected[0]["messages"]]
        kind = "chatgpt"
    else:
        messages = row.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ValueError("missing messages")
        turns = []
        for msg in messages:
            if not isinstance(msg, dict) or msg.get("role") not in (
                "user",
                "assistant",
            ):
                raise ValueError("unsupported role")
            turns.append((msg["role"], msg.get("content")))
        kind = "messages"
    identity = row.get("conversation_id") or row.get("id")
    if identity is None and not batch:
        identity = path.name
        kind += "-file"
    return kind, _string(identity), row.get("title") or "", turns


def _document(scope, kind, identity, title, turns) -> Document:
    """Offsets address the canonical sequence of speaker-prefixed turns."""
    for role, text in turns:
        _string(role)
        _string(text)
    if not title:
        title = " ".join(turns[0][1].split())[:80]
    title = _string(title)
    source = _hash(kind, identity)
    revision = _hash(title, turns)
    start = 0
    passages = []
    for role, text in turns:
        start += len(role) + 2
        end = start + len(text)
        passages.append(Passage(source, revision, text, start, end, title, role))
        start = end + 1
    return Document(
        Ref(scope, source, "document/" + source, revision, 0, passages[-1].end),
        "conversation",
        tuple(passages),
        metadata={"format": kind},
    )


def parse_chats(
    scope: Scope, raw: bytes, name: str
) -> tuple[tuple[Document, ...], tuple[int, ...]]:
    """Return attributed documents and 1-based positions of unsupported records.

    A malformed container or conflicting revisions of one ID invalidate the
    entire input. Never open a file, run a plugin or ask a model to guess.
    """
    if scope.provider != "chats" or scope.tags:
        raise ValueError("use a local conversation scope")
    path = Path(name)
    text = raw.decode("utf-8-sig")
    batch = False
    if path.suffix.lower() == ".json":
        value = json.loads(text, object_pairs_hook=_unique)
        batch = isinstance(value, list)
        rows = value if batch else [value]
    elif path.suffix.lower() in {".txt", ".md"}:
        rows = [text]
    else:
        raise ValueError("unsupported file type")
    if not rows:
        raise ValueError("empty export")
    documents: dict[str, Document] = {}
    skipped = []
    for index, row in enumerate(rows, 1):
        try:
            doc = _document(scope, *_record(row, path, batch=batch))
        except ValueError:
            skipped.append(index)
            continue
        if documents.setdefault(doc.ref.source_id, doc) != doc:
            raise ValueError("conflicting conversation revisions")
    return tuple(documents.values()), tuple(skipped)
