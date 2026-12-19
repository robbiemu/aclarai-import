# aclarai-import
Format adapters that turn conversations, papers, experiments and Markdown into attributed source passages for aclarai.

Install v1 contracts first and run `python -m pip install .`. Use
`document(scope, source_id, text, kind, author=...)` for raw UTF-8 conversation,
paper, experiment and markdown material. Supply a stable external source ID.
Conversation lines can start with a speaker and colon. Blank lines delimit other
passages. Offsets are Unicode code points into the original text.

For a deliberately selected legacy installation, call
`convert(manager, scope, source_id, path)` with its PluginManager. Legacy plugins
may invoke models. Only use permitted raw inputs. Each rendering has its own
revision and spans, plus original byte digest and converter provenance.
