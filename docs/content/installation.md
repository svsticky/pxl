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
  --help  Show this message and exit.

Commands:
  build    Build a static site based on current state.
  clean    Clean pxl files from system
  delete   Delete an album and its pictures.
  deploy   Deploy the static output.
  edit     Edit the name and date of an album
  init     Initialize pxl configuration
  preview  Run a local webserver on build output
  upload   Upload a directory to the photo hosting.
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

When installed as a tool, `pxl` writes its build output to
`~/.local/share/pxl/build` instead of `ignore/build`.

If you saw the help output above: Congrats! You're golden!

 [uv-install]: https://docs.astral.sh/uv/getting-started/installation/
