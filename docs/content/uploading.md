# Uploading & Managing Albums

Once `pxl` is [configured][pxl-config], you can upload directories of JPEG
photos, edit or delete existing albums, and build/preview your static gallery.

## Uploading an album

Pass a directory containing `.jpg` / `.JPG` / `.jpeg` files (top-level only,
not recursive) to `pxl upload`:

```bash
$ uv run pxl upload /path/to/photos
```

`pxl` will prompt you for:

 - **Album name** (defaults to the directory name in Title Case). If an album
   with that name already exists, `pxl` asks whether to append the new photos
   to it.
 - **Album date** (for new albums; defaults to the current date/time).

Each image is oriented from EXIF metadata, compressed into original, 1600px
display, and 400px thumbnail variants, and uploaded to your S3 bucket under a
random UUID. The remote `state.json` file is updated automatically.

## Building & previewing the site

After uploading (or editing/deleting), generate the static HTML gallery from
the remote `state.json`:

```bash
$ uv run pxl build
```

Then preview the generated site locally:

```bash
$ uv run pxl preview            # Serves on http://localhost:8000 by default
$ uv run pxl preview --port 8080 --bind 127.0.0.1
```

When everything looks right, see [Deployment][pxl-deploy] to publish the site.

## Editing & deleting albums

To rename an album or change its date (renaming to an existing album's name
offers to merge them):

```bash
$ uv run pxl edit "Album Name"
```

To delete an album and all of its images from S3:

```bash
$ uv run pxl delete "Album Name"
```

Remember to run `uv run pxl build` and `uv run pxl deploy` afterward so the
published site reflects your changes.

## State locking (`--force`)

Commands that read or write S3 state (`upload`, `edit`, `delete`, `build`)
create a remote `lock.json` file to prevent concurrent edits. If a previous run
was interrupted and left a stale lock behind, pass `--force` to break it:

```bash
$ uv run pxl upload --force /path/to/photos
```

 [pxl-config]: /configuration
 [pxl-deploy]: /deployment
