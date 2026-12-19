# aclarai-import

Read permitted raw sources as attributed passages or convert conversation exports
to Tier 1 Markdown. The 0.2.0 beta targets Python 3.11+ and contracts API v1.
Its only runtime dependency is `aclarai-contracts==0.2.0`. The component runs
without an application checkout, configuration files, a database or a model.

## Install and try it

From a coordinated release wheelhouse containing both packages, run

```sh
python -m pip install --no-index --find-links ./wheels 'aclarai-import==0.2.0'
```

Once the coordinated release is available on your configured Python index,
use `python -m pip install 'aclarai-import==0.2.0'`. For local development
with matching contracts available, install `python -m pip install '.[test]'`
and run `python -m pytest tests`.

```python
from aclarai_contracts import Scope
from aclarai_import import document

text = "Lee: First measurement.\nKim: Replication pending."
doc = document(Scope("neo4j", "lab"), "session-01", text, "conversation")
for passage in doc.passages:
    assert text[passage.start:passage.end] == passage.text
    print(passage.role, passage.text)
```

Supply a stable source ID. For `conversation` each nonblank line may start
with a speaker and colon. For `paper`, `experiment` and `markdown`, blank lines
delimit passages. `author=` provides default attribution. Offsets count Unicode
code points, with an exclusive end. Scope identifies the source namespace.
No provider is contacted.

### Migrating raw document IDs

Use a different source ID for each independent document in a scope, even
when two documents contain identical text. Keep the same source ID when
revising a document. The importer now assigns `document/<digest>` as the unit
ID, using the full lowercase SHA-256 hex digest of the UTF-8 source ID.
The text digest still identifies the revision. Claimify appends passage and
candidate positions to that unit ID.

Earlier builds used the literal `document` for every source, so extracted
citations such as `document/0/0` could be ambiguous. Existing records keep
their original IDs. Before replacing an earlier import, back it up and
review the old and new citations by scope, source, revision and passage.
Rebuild dependent links and review proposals with the new IDs. Matching
text or positions alone cannot establish the same occurrence.

## Convert a local export

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from aclarai_import import ImportOrchestrator, PluginManager, Tier1ImportSystem

with TemporaryDirectory() as scratch:
    source = Path(scratch) / "session.txt"
    source.write_text("Host: Ready\nGuest: Yes", encoding="utf-8")
    manager = PluginManager()
    preview = ImportOrchestrator(manager).import_file(source)
    print(preview.status.value, preview.plugin_used)
    files = Tier1ImportSystem(Path(scratch) / "output", plugin_manager=manager).import_file(source)
    print(files[0].name)
```

- `ImportOrchestrator` returns UI statuses and conversion results in memory.
  `convert(manager, scope, source_id, path)` reads UTF-8 and returns documents
  with spans into each rendered artifact and the original byte digest, source
  ID and converter name. Reserve `<source_id>/0`, `<source_id>/1` and so on
  for the converter's outputs. Review mappings if a plugin changes their
  order. Generated block IDs can change on a new rendering.
- `Tier1ImportSystem` accepts UTF-8 or Latin-1, writes Markdown under
  `conversations/` and records paths and SHA-256 digests locally under
  `.aclarai/import_logs/imported_files.json`. Set `tier1=` and `logs=` to
  customize these locations. Choose relative paths inside the destination
  without `..` or symlinks. Repeated bytes already in the log raise
  `DuplicateDetectionError`.
- An occupied Markdown filename stays intact. The importer adds an underscore
  and the first 12 lowercase hex digits of the source file's SHA-256 digest
  before `.md`, then appends `_2`, `_3` and so on if needed. Use the paths
  returned by `import_file`. Atomic publication requires hard link support.
  Keep source and destination paths stable, separate and free of symlinks,
  including their parent directories. Directory scans skip symlinks. Use one
  writer. A batch and its best-effort duplicate log are separate writes.
  Check partial output before retrying to avoid additional copies.
- Built-in parsing handles speaker lines, timestamped `ENTRY [time] name >> text`
  and a single ChatGPT mapping with a selected `current_node` and text messages.
  It follows the selected parent chain, omitting sibling edits. A missing
  parent, cycle or unsupported selected content yields no conversation.
  Other exports may require a format plugin.
- Use authorized raw material only. The document APIs reject existing Hindsight
  knowledge. Generated pages marked `hindsight-generated` and reviewed notes
  containing `<!-- aclarai:review ` are excluded before plugin selection.
  Markers cannot identify unmarked private material. Keep vault notes,
  annotations and previously generated output out of the input directory.

## Legacy plugin migration

The application keeps its `aclarai_shared` imports, config adapter and CLI.
New plugins can import `Plugin` and `MarkdownOutput` from `aclarai_import`.
Implement `can_accept(raw_input)` and `convert(raw_input, path)` returning a list
of outputs. Use `manager.register_plugin(instance)` for an explicit instance,
or declare an installed entry point in the plugin's own project.

```toml
[project.entry-points."aclarai.plugins"]
my_format = "my_package:TranscriptPlugin"
```

Discovery is opt-in. `PluginManager(trusted_plugins=["my_format"])` loads
unique requested names in order before the built-in fallback. Missing,
ambiguous, invalid or broken entries are skipped with a warning. Review the
installed distributions before trusting any name. Plugins run arbitrary code
and have access to the full input and path.

By default no model or installed plugin runs, even with an API key present.
To supply an approved completion implementation, pass
`PluginManager(fallback=DefaultPlugin(llm, prompt_builder=builder))`.
The optional builder receives raw text and returns the prompt.
The model's `complete(prompt)` must return a response with `.text`.

With the application installed, the legacy command
`python -m aclarai_shared.scripts.import_cli --file session.txt --vault-path ./output`
writes Tier 1 files. `--directory` visits all files recursively unless
`--no-recursive` is set. `--trust-plugin NAME` is repeatable. The separate
`--use-configured-model` option enables the legacy OpenAI fallback using
the application's key, `model.fallback_plugin`, YAML prompt and optional
`llama-index-llms-openai` dependency. It can install a missing local prompt,
send unrecognized raw inputs externally and incur charges. Only enable it
with explicit permission for the selected input. It is unrelated to
Hindsight backfill.
