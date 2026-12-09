# Installation

This page documents how to get `pxl` up and running. You only need:

 - [`git`](https://git-scm.com/)
 - [`uv`](https://docs.astral.sh/uv/) (handles Python 3.12+ and all dependencies automatically)

## Install `uv`

Follow the [official `uv` installation instructions][uv-install]. On Linux and
macOS you can run:

```bash
$ curl -LsSf https://astral.sh/uv/install.sh | sh
```

Open a new terminal and verify `uv` is available:

```bash
$ uv --version
```

## Run `pxl` from the repository

Clone the repository and run `pxl` with `uv run`:

```bash
# Get the code and change directories
$ git clone https://github.com/svsticky/pxl.git
$ cd pxl

# Run the app! uv automatically sets up Python and dependencies.
$ uv run pxl --help
Usage: pxl [OPTIONS] COMMAND [ARGS]...

  Photo management script for S3 albums.

Options:
  -v, --verbose  Enable verbose debug logging to stderr
  --help         Show this message and exit.

Commands:
  build    Incrementally build the static site from remote state.
  clean    Clean pxl configuration (and optionally build cache) from system.
  delete   Delete an album and all of its pictures from S3.
  deploy   Deploy the static output via rsync.
  edit     Edit the name and date of an album.
  init     Initialize pxl configuration.
  list     List all albums stored in S3.
  preview  Run a local webserver on build output.
  publish  Build the static site and deploy it in one step.
  upload   Convert and upload a directory of photos to S3.
```

You can also pre-sync the environment explicitly with `uv sync --no-dev` (or
`uv sync` if you also want development tools like `ruff`, `mypy`, and `mkdocs`).

## Global installation (optional)

If you want `pxl` available globally on your `$PATH` from any directory, install
it as a `uv` tool:

```bash
$ uv tool install .
$ pxl --help
```

`pxl` writes its static site build output to `~/.local/share/pxl/build` (or
`$XDG_DATA_HOME/pxl/build` if `XDG_DATA_HOME` is set).

If you saw the help output above: Congrats! You're golden!

 [uv-install]: https://docs.astral.sh/uv/getting-started/installation/
