mono_title: true

# `pxl deploy`

Deploy the locally built static site to the configured webserver using `rsync`. Runs a dry-run diff first, prompts before deleting remote files, and shows transfer progress.

## Usage

```bash
pxl deploy [OPTIONS]
```

## Options

| Option | Description |
| --- | --- |
| `--checksum` | Use `rsync --checksum` instead of fast `--times` comparison. |
| `--times / --no-times` | Preserve file modification times (default: `--times`; pass `--no-times` if remote files are owned by another user). |
| `--dry-run` | Preview files that would be uploaded, updated, or deleted without modifying the remote server. |
| `-y, --yes` | Skip the remote file deletion confirmation prompt. |
| `-v, --verbose` | Show detailed rsync output and debug logs on stderr. |

## Examples

```bash
uv run pxl deploy
uv run pxl deploy --dry-run
uv run pxl deploy --checksum
uv run pxl deploy --checksum --no-times
```
