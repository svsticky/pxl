# `pxl`

Create beautiful static image galleries that work without JavaScript and can be
hosted from any webserver.

 - [**Live demo**][pxl-demo]
 - [**User documentation**][pxl-docs]

![Pxl Photo Viewer][pxl-screenshot]

## Quickstart

`pxl` uses [`uv`](https://docs.astral.sh/uv/) (Python 3.12+).

```bash
# Clone the repository
git clone https://github.com/svsticky/pxl.git
cd pxl

# Run pxl (uv automatically installs Python and dependencies)
uv run pxl --help
```

Or install `pxl` globally as a `uv` tool:

```bash
uv tool install .
pxl --help
```

Typical workflow:

```bash
uv run pxl init                  # Configure S3 and deploy credentials
uv run pxl list                  # List existing albums
uv run pxl upload /path/to/imgs  # Convert (JPG/PNG/HEIC/WebP/...) & upload photos
uv run pxl build                 # Incrementally generate the static HTML gallery
uv run pxl preview               # Preview locally on http://localhost:8000
uv run pxl deploy                # Fast incremental deploy via rsync --times
uv run pxl publish               # Build and deploy in one step
```

You can also upload and immediately publish in a single command:

```bash
uv run pxl upload /path/to/imgs --deploy
```

Please refer to the [**User documentation**][pxl-docs] for full details.

## Development

```bash
uv sync                          # Install runtime and dev dependencies
uv run pytest                    # Run test suite
uv run ruff check .              # Lint
uv run ruff format --check .     # Check formatting
uv run mypy --strict pxl         # Type check
uv run mkdocs serve              # Preview documentation locally
```

Please also refer to the [**Development documentation**][pxl-docs-dev].

## License

`pxl` is licensed under the Mozilla Public License. Refer to
[`LICENSE`][pxl-license] for details.

 [pxl-demo]: https://pxl-demo.svsticky.nl/
 [pxl-docs]: https://pxl-docs.svsticky.nl/
 [pxl-docs-dev]: https://pxl-docs.svsticky.nl/git-conventions
 [pxl-license]: ./LICENSE
 [pxl-screenshot]: ./docs/photo-viewer.png
