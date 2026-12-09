mono_title: true

# `pxl clean`

Remove your local `pxl` configuration (`~/.config/pxl/config.json`) and optionally remove the local static site build directory (`~/.local/share/pxl/build`). Deployed files and S3 objects are unaffected.

## Usage

```bash
pxl clean [OPTIONS]
```

## Options

| Option | Description |
| --- | --- |
| `--build` | Also remove the local build directory. |
| `-y, --yes` | Skip confirmation prompt. |

## Examples

```bash
uv run pxl clean
uv run pxl clean --build --yes
```
