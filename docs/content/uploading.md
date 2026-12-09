# Uploading & Managing Albums

Once `pxl` is [configured][pxl-config], you can upload directories of photos,
list/edit/delete existing albums, and build/preview/publish your static gallery.

## Listing albums

View all albums currently stored in S3 (read-only, no lock required):

```bash
$ uv run pxl list
$ uv run pxl list --json
```

## Uploading an album

Pass a directory containing photos (top-level only, not recursive) to
`pxl upload`. Supported formats are **JPG/JPEG, PNG, HEIC/HEIF, WebP, TIFF,
and BMP** — all images are automatically converted to EXIF-stripped, properly
oriented JPEGs (compositing transparent PNGs onto white and preserving ICC
color profiles).

```bash
$ uv run pxl upload /path/to/photos
```

`pxl` will prompt you for (unless passed via `--name` / `--date`):

 - **Album name** (defaults to the directory name in Title Case). If an album
   with that name already exists, `pxl` asks whether to append the new photos
   to it.
 - **Album date** (for new albums; auto-detected from the median EXIF capture
   date of your photos, falling back to the current date/time).

Images are converted and uploaded in parallel (`--workers`, default `4`),
resized into original, 1600px display, and 400px thumbnail variants (without
upscaling smaller images). Progress is checkpointed periodically to
`state.json`, and already-uploaded photos are automatically skipped via their
SHA-256 hash if you re-run or resume an interrupted upload.

You can upload, build, and deploy in a single step with `--deploy`:

```bash
$ uv run pxl upload /path/to/photos --name "Summer Camp" --deploy
```

## Building, previewing & publishing

Generate the static HTML gallery incrementally from remote `state.json`
(read-only, no lock required):

```bash
$ uv run pxl build
```

Preview the generated site locally:

```bash
$ uv run pxl preview            # Serves on http://localhost:8000 (127.0.0.1) by default
$ uv run pxl preview --port 8080 --bind 0.0.0.0 --no-browser
```

Or build and deploy in one command:

```bash
$ uv run pxl publish
$ uv run pxl publish --dry-run
```

See [Deployment][pxl-deploy] for full deployment options.

## Editing & deleting albums

Both `edit` and `delete` accept an optional album name (exact name, slug, or
case-insensitive match) — omit it to choose interactively from a numbered list:

```bash
$ uv run pxl edit               # Interactive album picker
$ uv run pxl edit "Album Name" --name "New Name" --date "2025-07-01" --deploy
$ uv run pxl delete             # Interactive picker + confirmation prompt
$ uv run pxl delete "Album Name" --yes --deploy
```

`pxl delete` asks for confirmation before removing anything and deletes S3
objects in batches of up to 1,000 keys per request.

## State locking (`--force`)

Commands that modify S3 state (`upload`, `edit`, `delete`) create a remote
`lock.json` file to prevent concurrent edits. Read-only commands (`list`,
`build`) do not require a lock. If an interrupted write left a stale lock
behind, pass `--force` to break it:

```bash
$ uv run pxl upload --force /path/to/photos
```

 [pxl-config]: /configuration
 [pxl-deploy]: /deployment
