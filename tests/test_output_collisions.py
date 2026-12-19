"""The legacy Tier 1 writer must preserve prior output and stay in its destination."""

import json
import os
from hashlib import sha256
from unittest.mock import Mock

import pytest
from aclarai_import import (
    DuplicateDetectionError,
    ImportSystemError,
    MarkdownOutput,
    Tier1ImportSystem,
)


def test_revised_session_keeps_original_and_logs_both_outputs(tmp_path):
    source = tmp_path / "session.txt"
    system = Tier1ImportSystem(tmp_path / "store")
    source.write_text("Host: Old facts")
    modified = source.stat().st_mtime
    original = sha256(source.read_bytes()).hexdigest()
    (first,) = system.import_file(source)
    saved = first.read_bytes()
    assert b"Old facts" in saved
    assert first.parent == system.tier1_dir
    assert not first.stem.endswith(original[:12])

    source.write_text("Host: New facts")
    os.utime(source, (modified, modified))
    revision = sha256(source.read_bytes()).hexdigest()
    (second,) = system.import_file(source)
    assert second == first.with_stem(f"{first.stem}_{revision[:12]}")
    assert first.read_bytes() == saved
    assert "New facts" in second.read_text()
    log = json.loads((system.import_log_dir / "imported_files.json").read_text())
    assert log["hashes"][original]["output_files"] == [str(first)]
    assert log["hashes"][revision]["output_files"] == [str(second)]
    assert log["files"][str(source)]["output_files"] == [str(second)]

    for text in ["Host: New facts", "Host: Old facts"]:
        source.write_text(text)
        with pytest.raises(DuplicateDetectionError):
            system.import_file(source)
    assert set(system.tier1_dir.iterdir()) == {first, second}


def test_occupied_digest_and_racing_file_are_preserved(tmp_path, monkeypatch):
    source = tmp_path / "session.txt"
    source.write_text("Host: Example")
    digest = sha256(source.read_bytes()).hexdigest()[:12]
    system = Tier1ImportSystem(tmp_path / "store")
    link = os.link
    occupied = []

    def race(staged, candidate, **kwargs):
        if not occupied:
            occupied.extend(
                [candidate, candidate.with_stem(f"{candidate.stem}_{digest}")]
            )
            for path in occupied:
                path.write_bytes(b"human")
        link(staged, candidate, **kwargs)

    monkeypatch.setattr(os, "link", race)
    (output,) = system.import_file(source)
    assert output == occupied[1].with_stem(f"{occupied[1].stem}_2")
    assert all(path.read_bytes() == b"human" for path in occupied)
    assert "Host: Example" in output.read_text()
    assert set(system.tier1_dir.iterdir()) == {*occupied, output}


def test_multiple_outputs_keep_indices_and_sanitize_titles(tmp_path):
    class Split:
        def can_accept(self, _raw):
            return True

        def convert(self, raw, _path):
            return [
                MarkdownOutput("../../Notes", raw, {"created_at": "2025-01-01"})
                for _ in range(2)
            ]

    system = Tier1ImportSystem(tmp_path / "store", tier1="nested/out", logs="log")
    system.add_plugin(Split())
    source = tmp_path / "session.txt"
    source.write_text("one")
    first = system.import_file(source)
    source.write_text("two")
    digest = sha256(source.read_bytes()).hexdigest()[:12]
    second = system.import_file(source)
    for index, (a, b) in enumerate(zip(first, second, strict=True), start=1):
        assert a.parent == b.parent == system.tier1_dir
        assert a.name == f"2025-01-01_session_....Notes_{index}.md"
        assert b == a.with_stem(f"{a.stem}_{digest}")
        assert a.read_text().endswith("one") and b.read_text().endswith("two")
    assert len(first) == 2


@pytest.mark.parametrize("key", ["tier1", "logs"])
@pytest.mark.parametrize(
    "path", ["../outside", "nested/../../outside", r"..\outside", "/outside"]
)
def test_unsafe_subdirectories_rejected_before_writing(tmp_path, key, path):
    with pytest.raises(ImportSystemError):
        Tier1ImportSystem(tmp_path / "store", **{key: path})
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("location", ["root", "tier1", "log_parent", "log", "source"])
def test_import_rejects_symlink_paths(tmp_path, location):
    system = Tier1ImportSystem(tmp_path / "store")
    source = tmp_path / "session.txt"
    source.write_text("Host: Example")
    alias = {
        "root": system.vault_path,
        "tier1": system.tier1_dir,
        "log_parent": system.import_log_dir.parent,
        "log": system.import_log_dir / "imported_files.json",
        "source": tmp_path / "input_link",
    }[location]
    alias.parent.mkdir(parents=True, exist_ok=True)
    external = tmp_path / "external"
    external.mkdir()
    alias.symlink_to(source if location == "source" else external)
    with pytest.raises(ImportSystemError, match="symbolic link"):
        system.import_file(alias if location == "source" else source)
    assert alias.is_symlink() and not list(external.iterdir())
    assert not list(tmp_path.rglob("*.md"))


def test_directory_skips_source_links_and_refuses_dangling_output_link(tmp_path):
    system = Tier1ImportSystem(tmp_path / "store")
    source = tmp_path / "session.txt"
    source.write_text("Host: Old facts")
    modified = source.stat().st_mtime
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "linked.txt").symlink_to(source)
    assert system.import_directory(inputs) == {}

    (canonical,) = system.import_file(source)
    canonical.rename(tmp_path / "first.md")
    external = tmp_path / "missing"
    canonical.symlink_to(external)
    source.write_text("Host: New facts")
    os.utime(source, (modified, modified))
    with pytest.raises(ImportSystemError, match="symbolic link"):
        system.import_file(source)
    assert canonical.is_symlink() and not external.exists()


def test_no_unsafe_replace_fallback_when_link_fails(tmp_path, monkeypatch):
    system = Tier1ImportSystem(tmp_path / "store")
    source = tmp_path / "session.txt"
    source.write_text("Host: Old facts")
    (first,) = system.import_file(source)
    saved = first.read_bytes()
    source.write_text("Host: New facts")
    monkeypatch.setattr(os, "link", Mock(side_effect=OSError("unsupported")))
    with pytest.raises(ImportSystemError, match="unsupported"):
        system.import_file(source)
    assert list(system.tier1_dir.iterdir()) == [first] and first.read_bytes() == saved
    log = json.loads((system.import_log_dir / "imported_files.json").read_text())
    assert len(log["hashes"]) == 1
