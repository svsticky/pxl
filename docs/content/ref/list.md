mono_title: true

# `pxl list`

List all albums currently stored in remote `state.json`. This command is read-only and does not acquire `lock.json`.

## Usage

```bash
pxl list [OPTIONS]
```

## Options

| Option | Description |
| --- | --- |
| `--json` | Output album metadata as JSON instead of a formatted table. |

## Examples

```bash
uv run pxl list
uv run pxl list --json
```
