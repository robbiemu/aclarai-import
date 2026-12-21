# aclarai-import

This library turns a selected chat export into attributed passages for [aclarai](https://github.com/robbiemu/aclarai). It provides the default client's parser. Use the client for an end-to-end vault, or this library to inspect conversations in memory. No database, model or login is required.

## Read a conversation

Use Python 3.11+ in a fresh environment. From the extracted 0.4.0 kit, install this library and its only dependency, `aclarai-contracts==0.4.0`.

```sh
python -m pip install --no-index --find-links ./wheels aclarai-import==0.4.0
```

```python
from aclarai_contracts import Scope
from aclarai_import import parse_chats

raw = b'[{"id":"site","messages":[{"role":"user","content":"Where should we plant?"}]}]'
documents, unsupported = parse_chats(Scope("chats", "local"), raw, "export.json")
assert not unsupported
turn = documents[0].passages[0]
assert (turn.role, turn.text) == ("user", "Where should we plant?")
```

Pass the selected file's UTF-8 bytes and name. `parse_chats` never opens that path or loads plugins. It accepts a ChatGPT-style mapping with a selected `current_node`, a simple `messages` object as above, or an array of conversations with stable string IDs. It keeps visible text and skips hidden, tool and system messages in mapped exports. Simple messages use `user` or `assistant` and text content. Plain `.txt` and `.md` files take one `Name: message` or `ENTRY [time] Name >> message` per nonblank line.

Check the returned one-based positions of unsupported records. A partial selected branch, non-text visible content or unattributed continuation can exclude a whole conversation. Invalid containers and conflicting revisions raise `ValueError`. A filename supplies identity for a plain transcript or single object without an ID. The source revision follows title and turns. Offsets refer to the normalized `speaker: text` sequence joined with line feeds.

## Raw graph documents

The older `document` API below accepts a different input shape. Its spans refer directly to the supplied source text. With matching contracts and test dependencies available, contributors can install `.[test]` from this repository and run `python -m pytest tests`.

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

## Legacy Tier 1 conversion

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from aclarai_import import ImportOrchestrator, PluginManager, Tier1ImportSystem

with TemporaryDirectory() as scratch:
    root = Path(scratch).resolve()
    source = root / "session.txt"
    source.write_text("Host: Ready\nGuest: Yes", encoding="utf-8")
    manager = PluginManager()
    preview = ImportOrchestrator(manager).import_file(source)
    print(preview.status.value, preview.plugin_used)
    files = Tier1ImportSystem(root / "output", plugin_manager=manager).import_file(source)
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
  knowledge. Generated pages marked `aclarai-generated` or `hindsight-generated` and reviewed notes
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
