# High-level Implementation

Please read [Philosophy and goals](./philosophy.md) for background first.

We'd also like to link to an Architecture document about why things are this
way, but it needs to be written first.

## Upload

 1. Scan a local directory (top-level only) for supported image formats
    (JPEG, PNG, HEIC/HEIF, WebP, TIFF, BMP) and detect a default capture date
    from the median EXIF timestamp.
 2. Acquire the remote `lock.json` and download the current `state.json` from S3.
 3. Hash each source file (SHA-256) and skip images already present in the album.
 4. In parallel worker threads, orient each image from EXIF, strip EXIF metadata,
    composite alpha onto white, preserve ICC profiles, and encode progressive
    JPEG variants (original, 1600px display, 400px thumbnail — without upscaling).
 5. Upload variants to S3 under a random UUID and periodically checkpoint
    `state.json` so interrupted uploads can be resumed cleanly.
 6. Save the updated `state.json` to S3 and release `lock.json`.

## Generate and deploy

 1. Download `state.json` from S3 (read-only, without locking).
 2. Render the index page (grouped by academic year), each album page, and each
    photo viewer page with HTML autoescaping enabled.
 3. Incrementally write changed files and static assets to
    `~/.local/share/pxl/build`, assigning deterministic content-based mtimes and
    pruning stale files.
 4. Deploy the build directory to the webserver via `rsync --times --omit-dir-times --delete`.
