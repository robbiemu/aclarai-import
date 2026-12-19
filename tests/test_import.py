from types import SimpleNamespace

import pytest
from aclarai_contracts import Scope
from aclarai_import import convert, document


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
        convert=lambda text, path: [
            SimpleNamespace(markdown_text="Rendered", title="Report", metadata=None)
        ]
    )
    manager = SimpleNamespace(find_accepting_plugin=lambda text: plugin)
    (doc,) = convert(manager, Scope("neo4j", "lab"), "report", p)
    assert (
        doc.passages[0].text == "Rendered"
        and doc.metadata["aclarai-import"]["source"] == "report"
    )
    with pytest.raises(ValueError):
        convert(manager, Scope("hindsight", "lab"), "report", p)
