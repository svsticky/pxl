mono_title: true

# `pxl preview`

Serve the local build directory (`~/.local/share/pxl/build`) using Python's built-in HTTP server. Run `pxl build` first.

## Usage

```bash
pxl preview [OPTIONS]
```

## Options

| Option | Description |
| --- | --- |
| `--port INTEGER` | Port to listen on (default: `8000`). |
| `--bind TEXT` | Address to bind on (default: `127.0.0.1`; pass `0.0.0.0` for all interfaces). |
| `--no-browser` | Do not open a web browser automatically. |

## Examples

```bash
uv run pxl preview
uv run pxl preview --port 8080 --bind 0.0.0.0 --no-browser
```
