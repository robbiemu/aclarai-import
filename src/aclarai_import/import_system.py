"""
Tier 1 Markdown import system for aclarai.
This module implements the complete pipeline for importing conversation files
into the vault as Tier 1 Markdown documents, including:
- Hash-based duplicate detection
- Plugin-based format conversion
- Atomic file writing
- Proper Tier 1 Markdown formatting with metadata and block annotations
"""

import contextlib
import hashlib
import json
import logging
import os
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Dict, List

from ._raw import read_legacy_text
from .plugin_interface import MarkdownOutput, Plugin
from .plugin_manager import ImportOrchestrator, ImportStatus, PluginManager
from .plugins.utils import _convert, _defaults, _tier1_header

logger = logging.getLogger(__name__)


class DuplicateDetectionError(Exception):
    """Raised when a file is detected as a duplicate and should be skipped."""

    pass


class ImportSystemError(Exception):
    """Base exception for import system errors."""

    pass


def _reject_symlinks(path: Path) -> None:
    """Inspect parents first, including dangling links. Requires stable directories."""
    for part in (*reversed(path.parents), path):
        if part.is_symlink():
            raise ImportSystemError(f"Refusing symbolic link: {part}")


def _destination(root: Path, relative: str | Path) -> Path:
    path = Path(relative)
    if path.anchor or ".." in path.parts or "\\" in str(path):
        raise ImportSystemError(
            f"Expected a relative path under the destination: {path}"
        )
    return root / path


def calculate_file_hash(file_path: Path) -> str:
    """
    Calculate SHA-256 hash of file content for duplicate detection.
    Args:
        file_path: Path to the file to hash
    Returns:
        Hex string of SHA-256 hash
    """
    sha256_hash = hashlib.sha256()
    try:
        with open(file_path, "rb") as f:
            # Read file in chunks to handle large files efficiently
            for chunk in iter(lambda: f.read(4096), b""):
                sha256_hash.update(chunk)
    except Exception as e:
        logger.error(f"Failed to calculate hash for {file_path}: {e}")
        raise ImportSystemError(f"Cannot calculate hash for {file_path}: {e}") from e
    return sha256_hash.hexdigest()


def is_duplicate_import(
    _file_path: Path, hash_value: str, import_log_dir: Path
) -> bool:
    """
    Check if a file has already been imported based on its hash.
    Args:
        file_path: Path to the file being imported
        hash_value: SHA-256 hash of the file content
        import_log_dir: Directory where import logs are stored
    Returns:
        True if file is a duplicate, False otherwise
    """
    import_log_file = import_log_dir / "imported_files.json"
    _reject_symlinks(import_log_file)
    if not import_log_file.exists():
        return False
    try:
        with open(import_log_file, "r", encoding="utf-8") as f:
            imported_files: Dict[str, Any] = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"Could not read import log {import_log_file}: {e}")
        return False
    # Check if hash exists in imported files
    return hash_value in imported_files.get("hashes", {})


def record_import(
    file_path: Path, hash_value: str, import_log_dir: Path, output_files: List[Path]
):
    """
    Record a successful import in the import log.
    Args:
        file_path: Path to the imported file
        hash_value: SHA-256 hash of the file content
        import_log_dir: Directory where import logs are stored
        output_files: List of output files created during import
    """
    import_log_file = import_log_dir / "imported_files.json"
    _reject_symlinks(import_log_file)
    # Create directory if it doesn't exist
    import_log_dir.mkdir(parents=True, exist_ok=True)
    # Read existing log or create new one
    imported_files: Dict[str, Dict] = {"hashes": {}, "files": {}}
    if import_log_file.exists():
        try:
            with open(import_log_file, "r", encoding="utf-8") as f:
                imported_files = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"Could not read existing import log: {e}")
    # Record the import
    timestamp = datetime.now().isoformat()
    imported_files["hashes"][hash_value] = {
        "source_file": str(file_path),
        "imported_at": timestamp,
        "output_files": [str(f) for f in output_files],
    }
    # Also record by filename for easier lookup
    imported_files["files"][str(file_path)] = {
        "hash": hash_value,
        "imported_at": timestamp,
        "output_files": [str(f) for f in output_files],
    }
    # Write atomically
    try:
        write_file_atomically(import_log_file, json.dumps(imported_files, indent=2))
        logger.debug(f"Recorded import of {file_path} with hash {hash_value}")
    except Exception as e:
        logger.error(f"Failed to record import: {e}")
        # Don't raise - import succeeded even if logging failed


@contextlib.contextmanager
def _staged_file(target_path: Path, content: str) -> Iterator[Path]:
    """Flush complete contents in the destination directory before publication."""
    _reject_symlinks(target_path)
    temp_file = None
    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            mode="w",
            dir=target_path.parent,
            suffix=".tmp",
            encoding="utf-8",
            delete=False,
        ) as f:
            temp_file = Path(f.name)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        yield temp_file
    except Exception as e:
        raise ImportSystemError(f"Failed to write file {target_path}: {e}") from e
    finally:
        if temp_file is not None:
            with contextlib.suppress(OSError):
                temp_file.unlink()


def write_file_atomically(target_path: Path, content: str):
    """Atomically replace a file, e.g. the mutable duplicate log."""
    target_path = Path(target_path)
    with _staged_file(target_path, content) as staged:
        staged.replace(target_path)


def _publish_markdown(target: Path, content: str, source_hash: str) -> Path:
    """Create a new name atomically. Never replace a previous import or user file."""
    with _staged_file(target, content) as staged:
        candidate = target
        index = 0
        while True:
            try:
                # link fails if another writer claims this name, even mid-import.
                os.link(staged, candidate, follow_symlinks=False)
                return candidate
            except FileExistsError:
                _reject_symlinks(candidate)
                index += 1
                number = "" if index == 1 else f"_{index}"
                candidate = target.with_name(
                    f"{target.stem}_{source_hash[:12]}{number}{target.suffix}"
                )


def ensure_defaults(md: MarkdownOutput, path: Path) -> MarkdownOutput:
    """Tier 1 defaults with placeholder expansion and a missing-file fallback."""
    return _defaults(md, path, tier1=True)


def convert_file_to_markdowns(
    input_path: Path, registry: List[Plugin]
) -> List[MarkdownOutput]:
    """Legacy registry conversion supporting UTF-8 and Latin-1."""
    try:
        text = read_legacy_text(input_path)
    except OSError as e:
        raise ImportSystemError(f"Cannot read file {input_path}: {e}") from e
    return _convert(input_path, registry, text, tier1=True)


def format_tier1_markdown(md: MarkdownOutput) -> str:
    """Add Tier 1 comments to plugins that only provided the body."""
    metadata = md.metadata or {}
    if "<!-- aclarai:title=" in md.markdown_text:
        # Fill the fallback plugin's generated header, never a speaker's text.
        header, separator, body = md.markdown_text.partition("\n\n")
        if created := metadata.get("created_at"):
            header = header.replace(
                "<!-- aclarai:created_at=PLACEHOLDER -->",
                f"<!-- aclarai:created_at={created} -->",
                1,
            )
        return header + separator + body
    return _tier1_header(md.title, metadata) + md.markdown_text


def generate_output_filename(md: MarkdownOutput, source_path: Path) -> str:
    """
    Generate a canonical filename for the Tier 1 Markdown file.
    Args:
        md: MarkdownOutput containing the conversation
        source_path: Path to the original source file
    Returns:
        Filename string in format YYYY-MM-DD_Source_Title.md
    """
    # Extract date from created_at or use current date
    metadata = md.metadata or {}
    created_at = metadata.get("created_at", datetime.now().isoformat())
    try:
        date_part = datetime.fromisoformat(created_at.replace("Z", "+00:00")).strftime(
            "%Y-%m-%d"
        )
    except (ValueError, AttributeError):
        date_part = datetime.now().strftime("%Y-%m-%d")
    # Clean up title for filename
    title = md.title.replace(" ", "_")
    # Remove chars that are problematic in filenames
    title = "".join(c for c in title if c.isalnum() or c in "._-")
    # Clean up source name
    source_name = source_path.stem
    # Replace problematic characters in source name
    source_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in source_name)
    return f"{date_part}_{source_name}_{title}.md"


class Tier1ImportSystem:
    """
    Main import system for creating Tier 1 Markdown files.
    This class orchestrates the complete import pipeline:
    1. Hash calculation and duplicate detection
    2. Plugin-based format conversion via ImportOrchestrator
    3. Tier 1 Markdown formatting
    4. Atomic file writing to vault
    5. Import logging with enhanced status tracking
    """

    def __init__(
        self,
        vault_path: str | Path,
        *,
        tier1: str | Path = "conversations",
        logs: str | Path = ".aclarai/import_logs",
        plugin_manager: PluginManager | None = None,
    ):
        """Use a dedicated, stable directory and a single writer for the shared log."""
        self.vault_path = Path(vault_path)
        self.tier1_dir = _destination(self.vault_path, tier1)
        self.import_log_dir = _destination(self.vault_path, logs)
        self.orchestrator = ImportOrchestrator(plugin_manager)
        self.plugin_manager = self.orchestrator.plugin_manager

    def add_plugin(self, plugin: Plugin):
        """
        Add a plugin to the registry.
        Args:
            plugin: Plugin instance to add
        """
        self.plugin_manager.register_plugin(plugin)
        logger.debug(f"Added plugin: {type(plugin).__name__}")

    def get_plugin_info(self) -> Dict[str, Any]:
        """
        Get information about loaded plugins.
        Returns:
            Dictionary with plugin information
        """
        return self.orchestrator.get_plugin_info()

    def import_file(self, source_path: Path) -> List[Path]:
        """
        Import a single file into the vault as Tier 1 Markdown.

        This method now uses the ImportOrchestrator for plugin management
        and enhanced status tracking, while maintaining the same interface.

        Args:
            source_path: Path to the file to import
        Returns:
            List of paths to created Tier 1 Markdown files
        Raises:
            DuplicateDetectionError: If file is a duplicate
            ImportSystemError: If import fails
        """
        source_path = Path(source_path)
        _reject_symlinks(source_path)
        if not source_path.is_file():
            raise ImportSystemError(f"Source file does not exist: {source_path}")

        logger.info(f"Starting import of {source_path}")

        # Step 1: Calculate hash for duplicate detection
        file_hash = calculate_file_hash(source_path)
        logger.debug(f"File hash: {file_hash}")

        # Step 2: Check for duplicates
        if is_duplicate_import(source_path, file_hash, self.import_log_dir):
            logger.info(f"Skipping duplicate file: {source_path}")
            raise DuplicateDetectionError(
                f"File {source_path} is a duplicate (hash: {file_hash})"
            )

        # Step 3: Use orchestrator for plugin-based conversion
        import_result = self.orchestrator.import_file(source_path)

        # Handle different import statuses
        if import_result.status == ImportStatus.ERROR:
            logger.error(f"Import failed for {source_path}: {import_result.message}")
            raise ImportSystemError(f"Import failed: {import_result.message}")

        elif import_result.status == ImportStatus.SKIPPED:
            logger.error(
                f"No plugin could handle {source_path}: {import_result.message}"
            )
            raise ImportSystemError(f"Unknown format: {source_path}")

        elif import_result.status == ImportStatus.IGNORED:
            logger.info(f"No conversations found in {source_path}")
            return []

        elif import_result.status == ImportStatus.SUCCESS:
            # Use conversion outputs from orchestrator (no need to re-run conversion)
            markdown_outputs = import_result.conversion_outputs

            if not markdown_outputs:
                logger.info(f"No conversations found in {source_path}")
                return []

            logger.info(
                f"Found {len(markdown_outputs)} conversation(s) in {source_path}"
            )
            logger.info(f"Used plugin: {import_result.plugin_used}")

            # Step 4: Write Tier 1 Markdown files
            output_files = []
            tier1_dir = self.tier1_dir
            for i, md in enumerate(markdown_outputs):
                # Generate filename
                if len(markdown_outputs) > 1:
                    # Multiple conversations - add index
                    base_filename = generate_output_filename(md, source_path)
                    name, ext = base_filename.rsplit(".", 1)
                    filename = f"{name}_{i + 1}.{ext}"
                else:
                    filename = generate_output_filename(md, source_path)

                content = format_tier1_markdown(md)
                output_path = _publish_markdown(
                    tier1_dir / filename, content, file_hash
                )
                output_files.append(output_path)
                logger.info(f"Created Tier 1 file: {output_path}")

            # Step 5: Record successful import with enhanced metadata
            record_import(source_path, file_hash, self.import_log_dir, output_files)
            logger.info(
                f"Successfully imported {source_path} -> {len(output_files)} files"
            )
            return output_files

        else:
            # Unexpected status
            raise ImportSystemError(f"Unexpected import status: {import_result.status}")

    def import_directory(
        self, source_dir: Path, recursive: bool = True
    ) -> Dict[Path, List[Path]]:
        """
        Import all files from a directory.
        Args:
            source_dir: Directory to import from
            recursive: Whether to search subdirectories
        Returns:
            Dictionary mapping source files to their output files
        """
        source_dir = Path(source_dir)
        _reject_symlinks(source_dir)
        if not source_dir.is_dir():
            raise ImportSystemError(f"Source is not a directory: {source_dir}")
        logger.info(
            f"Starting directory import from {source_dir} (recursive={recursive})"
        )
        # Find all files to import
        files = list(source_dir.rglob("*")) if recursive else list(source_dir.iterdir())
        # Filter to only files (not directories)
        files = [f for f in files if not f.is_symlink() and f.is_file()]
        logger.info(f"Found {len(files)} files to process")
        results = {}
        duplicates = 0
        errors = 0
        for file_path in files:
            try:
                output_files = self.import_file(file_path)
                results[file_path] = output_files
            except DuplicateDetectionError:
                duplicates += 1
                logger.debug(f"Skipped duplicate: {file_path}")
            except Exception as e:
                errors += 1
                logger.error(f"Failed to import {file_path}: {e}")
                results[file_path] = []
        logger.info(
            f"Directory import complete: {len(results)} processed, {duplicates} duplicates, {errors} errors"
        )
        return results
