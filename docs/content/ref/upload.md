mono_title: true

# `pxl upload`

Convert and upload a local directory of photos (top-level files only) to S3 and record them in `state.json`.

Supported input formats: **JPG/JPEG, PNG, HEIC/HEIF, WebP, TIFF, BMP**. All images are converted to EXIF-stripped, properly oriented progressive JPEGs. Already-uploaded files are skipped by SHA-256 hash so interrupted uploads can be resumed safely.

## Usage

```bash
pxl upload [OPTIONS] DIR_NAME
```

## Arguments

| Argument | Description |
| --- | --- |
| `DIR_NAME` | Path to a directory containing supported image files. |

## Options

| Option | Description |
| --- | --- |
| `--name TEXT` | Album display name (prompts interactively if omitted). |
| `--date TEXT` | Album date for new albums (defaults to median EXIF capture date). |
| `--workers INTEGER` | Number of parallel conversion/upload workers (`1`–`32`, default `4`). |
| `-y, --yes` | Auto-confirm appending to an existing album (and remote deploy deletions when combined with `--deploy`). |
| `--deploy` | Automatically build and deploy after uploading (skipped if any photo fails). |
| `--force` | Break an existing remote `lock.json`. |
| `-v, --verbose` | Enable verbose debug logging to stderr. |

## Examples

```bash
uv run pxl upload ./photos
uv run pxl upload ./photos --name "Intro Camp" --date "2025-08-20" --deploy
```
