mono_title: true

# `pxl edit`

Edit the display name and date of an existing album in remote `state.json`. Renaming to an existing album name offers to merge the two albums. When at least one of `--name` or `--date` is passed, the omitted field keeps its current value without prompting.

## Usage

```bash
pxl edit [OPTIONS] [ALBUM_NAME]
```

## Arguments

| Argument | Description |
| --- | --- |
| `ALBUM_NAME` | Optional album name or slug (exact, slug, or case-insensitive match). Omit to pick interactively. |

## Options

| Option | Description |
| --- | --- |
| `--name TEXT` | New album display name. |
| `--date TEXT` | New album date. |
| `-y, --yes` | Auto-confirm merge and deploy prompts. |
| `--deploy` | Automatically build and deploy after editing. |
| `--force` | Break an existing remote `lock.json`. |
| `-v, --verbose` | Enable verbose debug logging to stderr. |

## Examples

```bash
uv run pxl edit
uv run pxl edit "summer-camp" --name "Summer Camp 2025" --date "2025-07-04" --deploy
```
