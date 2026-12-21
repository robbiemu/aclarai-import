import json

import pytest
from aclarai_contracts import Scope

from aclarai_import import parse_chats

LOCAL = Scope("chats", "local")


def node(parent, role, text, **extra):
    return {
        "parent": parent,
        "message": {
            "author": {"role": role},
            "content": {"content_type": "text", "parts": [text]},
            **extra,
        },
    }


def mapped(key="c-1"):
    return {
        "title": "Planting time",
        "conversation_id": key,
        "current_node": "last",
        "mapping": {
            "root": {"parent": None, "message": None},
            "s": node("root", "system", "internal instructions"),
            "one": node("s", "user", "When can we plant?"),
            "discarded": node("one", "assistant", "earlier draft"),
            "tool": node("one", "tool", "private result"),
            "to_tool": node("tool", "assistant", "private call", recipient="tool"),
            "hidden": node(
                "to_tool",
                "assistant",
                "hidden draft",
                metadata={"is_visually_hidden_from_conversation": True},
            ),
            "last": node(
                "hidden", "assistant", "Wait for spring.\nThen plant the café garden."
            ),
        },
    }


def parse(value, name="history.json"):
    return parse_chats(LOCAL, json.dumps(value).encode(), name)


def test_messages_have_stable_identity_and_visible_text_only():
    a, b = mapped(), mapped("c-2")
    (first, second), skipped = parse([a, b])
    assert not skipped and first.ref.source_id != second.ref.source_id
    assert first == parse(a)[0][0] == parse([b, a], "renamed.json")[0][1]
    assert [p.role for p in first.passages] == ["user", "assistant"]
    assert first.passages[-1].text == "Wait for spring.\nThen plant the café garden."
    serialized = "\n".join(f"{p.role}: {p.text}" for p in first.passages)
    assert first.ref.end == len(serialized)
    for p in first.passages:
        assert serialized[p.start : p.end] == p.text
    for excluded in (
        "earlier draft",
        "private",
        "internal instructions",
        "hidden draft",
        "c-1",
    ):
        assert excluded not in repr(first)
    a["mapping"]["discarded"]["message"]["content"]["parts"] = ["different draft"]
    assert first == parse(a)[0][0]
    a["mapping"]["last"]["message"]["content"]["parts"] = ["Wait.", "Check again."]
    changed = parse(a)[0][0]
    assert changed.passages[-1].text == "Wait.\nCheck again."
    assert (
        changed.ref.identity == first.ref.identity
        and changed.ref.revision != first.ref.revision
    )


@pytest.mark.parametrize(
    "edit",
    [
        lambda row: row.update(current_node="missing"),
        lambda row: row.pop("mapping"),
        lambda row: row.pop("current_node"),
        lambda row: row["mapping"]["one"].update(parent="last"),
        lambda row: row["mapping"]["last"]["message"]["content"].update(
            content_type="image"
        ),
        lambda row: row["mapping"]["last"]["message"]["content"].update(
            parts=[{"url": "attachment"}]
        ),
        lambda row: row["mapping"]["last"]["message"]["content"].update(parts=[""]),
        lambda row: row["mapping"]["last"]["message"]["content"].update(
            parts=["<!-- aclarai-generated -->"]
        ),
        lambda row: row["mapping"]["last"]["message"]["content"].update(
            parts=["HINDSIGHT-generated"]
        ),
        lambda row: row["mapping"]["last"]["message"].update(metadata=[]),
        lambda row: row.pop("conversation_id"),
    ],
)
def test_unsupported_records_do_not_flatten_or_leak_a_partial_branch(edit):
    bad = mapped("bad")
    edit(bad)
    good, skipped = parse([mapped(), bad, mapped("last")])
    assert skipped == (2,) and len(good) == 2


def test_conflicting_batch_does_not_choose_an_arbitrary_revision():
    a = mapped()
    assert len(parse([a, a])[0]) == 1
    with pytest.raises(ValueError, match="conflicting"):
        parse([a, dict(a, title="New title")])


def test_portable_messages_and_text_sources():
    row = {
        "id": "a",
        "messages": [
            {"role": "user", "content": "¿Cuándo?"},
            {"role": "assistant", "content": "Mañana."},
        ],
    }
    doc = parse(row)[0][0]
    assert doc.passages[0].title == "¿Cuándo?" and doc.metadata["format"] == "messages"
    assert parse({"messages": [{"role": "tool", "content": "ignore"}]})[1] == (1,)
    assert parse({"messages": [{"role": "assistant", "content": []}]})[1] == (1,)
    data = "Lee: In spring?\r\nENTRY [10:00] Alex >> Café garden.\r\n".encode(
        "utf-8-sig"
    )
    (chat,), skipped = parse_chats(LOCAL, data, "garden.txt")
    assert not skipped and [p.role for p in chat.passages] == ["Lee", "Alex"]
    assert chat.ref != parse_chats(LOCAL, data, "new-name.txt")[0][0].ref
    assert parse_chats(LOCAL, data + b"unattributed", "garden.md")[1] == (1,)


@pytest.mark.parametrize(
    "data,name",
    [
        (b'{"id":"one","id":"two"}', "chat.json"),
        (b"[", "chat.json"),
        (b"[]", "chat.json"),
        (b"PK", "history.zip"),
        (b"\xff", "test.txt"),
    ],
)
def test_reject_unrecognized_containers(data, name):
    with pytest.raises(ValueError):
        parse_chats(LOCAL, data, name)


@pytest.mark.parametrize(
    "scope",
    [
        Scope("neo4j", "test"),
        Scope("hindsight", "study"),
        Scope("chats", "local", ("a",)),
    ],
)
def test_restrict_parsing_to_local_workspace(scope):
    with pytest.raises(ValueError):
        parse_chats(scope, b"User: demo", "test.txt")
