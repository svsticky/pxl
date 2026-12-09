mono_title: true

# `pxl publish`

Build the static site from remote `state.json` and deploy it via `rsync` in a single command (equivalent to `pxl build` followed by `pxl deploy`).

## Usage

```bash
pxl publish [OPTIONS]
```

## Options

| Option | Description |
| --- | --- |
| `--checksum` | Use `rsync --checksum` instead of fast `--times` comparison. |
| `--times / --no-times` | Preserve file modification times (default: `--times`). |
| `--dry-run` | Build locally and preview deploy changes without modifying the remote server. |
| `-y, --yes` | Skip the remote file deletion confirmation prompt. |
| `-v, --verbose` | Show detailed rsync output and debug logs on stderr. |

## Examples

```bash
uv run pxl publish
uv run pxl publish --dry-run
```
