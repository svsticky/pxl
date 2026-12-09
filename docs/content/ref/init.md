mono_title: true

# `pxl init`

Initialize or update the `pxl` configuration stored at `~/.config/pxl/config.json` (saved with `0600` permissions).

## Usage

```bash
pxl init [OPTIONS]
```

## Options

| Option | Description |
| --- | --- |
| `--force` | Overwrite an existing configuration (pre-fills current values as defaults). |
| `--skip-test` | Skip testing the S3 bucket connection after saving. |

## Examples

```bash
uv run pxl init
uv run pxl init --force --skip-test
```
