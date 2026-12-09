mono_title: true

# `pxl delete`

Permanently delete an album and all of its photo objects from S3 (batched up to 1,000 keys per request), then remove it from `state.json`.

## Usage

```bash
pxl delete [OPTIONS] [ALBUM_NAME]
```

## Arguments

| Argument | Description |
| --- | --- |
| `ALBUM_NAME` | Optional album name or slug (exact, slug, or case-insensitive match). Omit to pick interactively. |

## Options

| Option | Description |
| --- | --- |
| `-y, --yes` | Skip confirmation prompt (and remote deploy deletions when combined with `--deploy`). |
| `--deploy` | Automatically build and deploy after deleting. |
| `--force` | Break an existing remote `lock.json`. |
| `-v, --verbose` | Enable verbose debug logging to stderr. |

## Examples

```bash
uv run pxl delete
uv run pxl delete "Old Party" --yes --deploy
```
