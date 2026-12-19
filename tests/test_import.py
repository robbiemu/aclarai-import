from hashlib import sha256
from types import SimpleNamespace

import pytest
from aclarai_contracts import Scope
from aclarai_import import convert, document


def test_document_units_distinguish_sources_across_revisions():
    scope = Scope("neo4j", "lab")
    first = document(scope, "trial/α", "Measurement.", "paper")
    duplicate_text = document(scope, "trial/β", "Measurement.", "paper")
    revised = document(scope, "trial/α", "Revised measurement.", "paper")

    assert first.ref.unit_id == "document/" + sha256("trial/α".encode()).hexdigest()
    assert first.ref.revision == duplicate_text.ref.revision
    assert first.ref.unit_id != duplicate_text.ref.unit_id
    assert first.ref.identity == revised.ref.identity
    assert first.ref.revision != revised.ref.revision


@pytest.mark.parametrize("source_id", [None, 1, " ", "a\0b"])
def test_invalid_source_id_is_rejected(source_id):
    with pytest.raises(ValueError):
        document(Scope("neo4j", "lab"), source_id, "Measurement.", "paper")


@pytest.mark.parametrize("kind", ["conversation", "paper", "experiment", "markdown"])
def test_spans(kind):
    text = "Zoë: Measurement β.\r\n\r\nLee: A second result."
    doc = document(Scope("neo4j", "lab"), "report", text, kind, author="Lab")
    assert len(doc.passages) == 2
    for p in doc.passages:
        assert text[p.start : p.end] == p.text
    assert doc.passages[0].role == ("Zoë" if kind == "conversation" else "Lab")


def test_legacy(tmp_path):
    p = tmp_path / "source.txt"
    p.write_text("original")
    plugin = SimpleNamespace(
        convert=lambda _text, _path: [
            SimpleNamespace(markdown_text="Rendered", title="Report", metadata=None)
            for _ in range(2)
        ]
    )
    manager = SimpleNamespace(find_accepting_plugin=lambda _text: plugin)
    doc, other = convert(manager, Scope("neo4j", "lab"), "report", p)
    assert (doc.ref.source_id, other.ref.source_id) == ("report/0", "report/1")
    assert doc.ref.unit_id != other.ref.unit_id
    assert (
        doc.passages[0].text == "Rendered"
        and doc.metadata["aclarai-import"]["source"] == "report"
    )
    with pytest.raises(ValueError):
        convert(manager, Scope("hindsight", "lab"), "report", p)
