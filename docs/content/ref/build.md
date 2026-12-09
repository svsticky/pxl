mono_title: true

# `pxl build`

Incrementally build the static HTML gallery from remote `state.json` into `~/.local/share/pxl/build` (or `$XDG_DATA_HOME/pxl/build`).

This command is read-only and does not acquire `lock.json`. Every generated file receives a deterministic content-based mtime so `pxl deploy` can skip unchanged files quickly with `rsync --times`, and stale files from deleted/renamed albums are automatically pruned.

## Usage

```bash
pxl build [OPTIONS]
```

## Options

| Option | Description |
| --- | --- |
| `-v, --verbose` | Enable verbose debug logging to stderr. |

## Examples

```bash
uv run pxl build
```
