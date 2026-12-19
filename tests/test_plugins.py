"""Standalone format, provenance, discovery and write boundary tests."""

import json
import re
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aclarai_contracts import Scope
from aclarai_import import (
    DefaultPlugin,
    DuplicateDetectionError,
    ImportOrchestrator,
    ImportStatus,
    ImportSystemError,
    MarkdownOutput,
    PluginManager,
    Tier1ImportSystem,
    UnknownFormatError,
    convert,
    convert_file_to_markdowns,
    document,
    plugin_manager,
)
from aclarai_import.import_system import write_file_atomically


class Transcript:
    def can_accept(self, raw_input):
        return raw_input.startswith("BEGIN")

    def convert(self, raw_input, path):
        return [MarkdownOutput("Record", "Rendered β", {"author": "Lab"})]


def test_discovery_is_explicit_ordered_and_handles_broken_plugins(
    monkeypatch, tmp_path
):
    class Archive(Transcript):
        pass

    def entry(name, cls):
        return SimpleNamespace(name=name, load=Mock(return_value=cls))

    entries = [
        entry("other", Transcript),
        entry("ambiguous", Transcript),
        entry("ambiguous", Archive),
        entry("broken", object),
        entry("archive", Archive),
        entry("transcript", Transcript),
        entry("error", Archive),
    ]
    entries[-1].load.side_effect = RuntimeError("broken distribution")
    discover = Mock(return_value=entries)
    monkeypatch.setattr(plugin_manager, "entry_points", discover)
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-sentinel")
    baseline = PluginManager()
    assert [type(p) for p in baseline.get_plugins()] == [DefaultPlugin]
    assert baseline.get_plugins()[0].agent.llm is None
    discover.assert_not_called()
    manager = PluginManager(
        trusted_plugins=[
            "missing",
            "ambiguous",
            "broken",
            "error",
            "transcript",
            "archive",
            "transcript",
        ]
    )
    discover.assert_called_once_with(group="aclarai.plugins")
    for point in entries[:3]:
        point.load.assert_not_called()
    assert [type(p) for p in manager.get_plugins()] == [
        Transcript,
        Archive,
        DefaultPlugin,
    ]
    assert manager.get_plugin_metadata()["DefaultPlugin"]["is_fallback"]
    file = tmp_path / "test"
    file.write_bytes(b"BEGIN\r\n")
    (doc,) = convert(manager, Scope("neo4j", "lab"), "source", file)
    assert doc.passages[0].role == "Lab"
    assert doc.passages[0].text == "Rendered β"
    assert doc.metadata["aclarai-import"] == {
        "source": "source",
        "converter": "Transcript",
        "sha256": sha256(file.read_bytes()).hexdigest(),
    }
    assert list(tmp_path.iterdir()) == [file]


@pytest.mark.parametrize(
    "marker", ["hindsight-generated", "<!-- aclarai:review proposed -->"]
)
def test_no_plugin_or_completion_for_generated_sources(tmp_path, marker):
    model = Mock()
    plugin = Mock()
    manager = PluginManager(fallback=DefaultPlugin(model))
    manager.register_plugin(plugin)
    path = tmp_path / "source.md"
    path.write_text(marker)
    for call in [
        lambda: convert(manager, Scope("neo4j", "lab"), "report", path),
        lambda: document(Scope("neo4j", "lab"), "report", marker, "markdown"),
    ]:
        with pytest.raises(ValueError):
            call()
    with pytest.raises(UnknownFormatError):
        convert_file_to_markdowns(path, [plugin])
    assert ImportOrchestrator(manager).import_file(path).status is ImportStatus.SKIPPED
    assert DefaultPlugin(model).convert(marker, path) == []
    plugin.can_accept.assert_not_called()
    plugin.convert.assert_not_called()
    model.complete.assert_not_called()


def test_model_fallback_is_explicit_last_and_handles_multiple_outputs(tmp_path):
    model = Mock()
    model.complete.return_value.text = json.dumps(
        {
            "conversations": [
                {
                    "title": title,
                    "participants": ["Host"],
                    "messages": [{"speaker": "Host", "text": "Result"}],
                }
                for title in ("A", "B")
            ]
        }
    )
    fallback = DefaultPlugin(model, prompt_builder=lambda raw: f"Test {raw}")
    path = tmp_path / "source"
    path.write_text("ENTRY [12:30] Host >> Start\nGuest: Done")
    assert len(fallback.convert(path.read_text(), path)) == 1
    with pytest.raises(ValueError):
        convert(
            PluginManager(fallback=fallback), Scope("hindsight", "lab"), "report", path
        )
    model.complete.assert_not_called()
    path.write_text("unstructured")
    system = Tier1ImportSystem(
        tmp_path / "output", plugin_manager=PluginManager(fallback=fallback)
    )
    files = system.import_file(path)
    model.complete.assert_called_once_with("Test unstructured")
    assert len(files) == 2
    assert files[0].name.endswith("_A_1.md")
    assert files[1].name.endswith("_B_2.md")
    with pytest.raises(DuplicateDetectionError):
        system.import_file(path)
    model.complete.assert_called_once()


def test_mapped_chatgpt_selected_text_branch_only(tmp_path):
    def node(parent, role, text):
        return {
            "parent": parent,
            "message": {"author": {"role": role}, "content": {"parts": [text]}},
        }

    mapping = {
        "d": node("b", "assistant", "selected"),
        "a": node(None, "system", "internal"),
        "b": node("a", "user", "question"),
        "c": node("b", "assistant", "discarded"),
    }
    model = Mock()
    plugin = DefaultPlugin(model)

    def render():
        return plugin.convert(
            json.dumps({"mapping": mapping, "current_node": "d"}), tmp_path / "source"
        )

    (out,) = render()
    assert out.markdown_text.index("user: question") < out.markdown_text.index(
        "assistant: selected"
    )
    assert "discarded" not in out.markdown_text
    assert "internal" not in out.markdown_text
    assert out.metadata["message_count"] == 2
    mapping["a"]["parent"] = "d"
    assert render() == []
    mapping["a"]["parent"] = "absent"
    assert render() == []
    mapping["a"]["parent"] = None
    mapping["d"]["message"]["content"]["parts"] = [{"image": "unsupported"}]
    assert render() == []
    model.complete.assert_not_called()


def test_tier1_preserves_authored_placeholder_and_anchors(tmp_path):
    source = tmp_path / "inputs" / "conversation"
    source.parent.mkdir()
    source.write_bytes("Host: café PLACEHOLDER\nGuest: Done".encode("latin-1"))
    system = Tier1ImportSystem(tmp_path / "output")
    (output,) = system.import_file(source)
    text = output.read_text()
    assert "Host: café PLACEHOLDER" in text
    assert "<!-- aclarai:created_at=PLACEHOLDER" not in text
    ids = re.findall(r"<!-- aclarai:id=(blk_[a-z0-9]{6}) ver=1 -->", text)
    assert len(set(ids)) == 2
    assert ids == re.findall(r"\^(blk_[a-z0-9]{6})", text)
    assert system.import_directory(source.parent, recursive=False) == {}


def test_atomic_write_failure_preserves_existing_file(tmp_path, monkeypatch):
    target = tmp_path / "existing"
    target.write_text("previous")
    monkeypatch.setattr(
        "aclarai_import.import_system.os.fsync", Mock(side_effect=OSError("failed"))
    )
    with pytest.raises(ImportSystemError):
        write_file_atomically(target, "new")
    assert target.read_text() == "previous"
    assert list(tmp_path.iterdir()) == [target]
