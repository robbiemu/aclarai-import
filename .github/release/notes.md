# aclarai-import changelog

## 0.2.0 · Coordinated beta

- Consolidated file conversion, attribution, plugin registration, default formats, block IDs and Tier 1 import into this standalone package.
- Plugin entry points require explicit trust. Configured model fallback requires a separate opt-in. Default conversion remains local.
- Raw unit IDs now include a digest of the source ID. Review old citations before reimporting material from earlier builds.
- Legacy duplicate logs remain compatible. Occupied filenames receive a suffix and earlier files stay intact. Use one writer, a symlink-free destination and a filesystem with hard links.

The package version is independent of the shared interface level, which remains at 1. Use the matching [coordinated release](https://github.com/robbiemu/aclarai/releases) and its exact dependency set in a fresh environment.
