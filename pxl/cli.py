from __future__ import annotations

import copy
import datetime
import functools
import http.server
import json
import logging
import shutil
import socketserver
import sys
import time
from pathlib import Path

import click
from dateutil import parser
from rich.console import Console
from rich.markup import escape as escape_markup
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeRemainingColumn,
)
from rich.table import Table

from pxl import compress, config, deploy, generate, state, upload

package_dir = Path(__file__).resolve().parent
repo_root = package_dir.parent

if (package_dir / "design").is_dir():
    design_dir = package_dir / "design"
else:
    design_dir = repo_root / "design"

build_path = config.get_data_dir() / "build"

console = Console()
err_console = Console(stderr=True)
logger = logging.getLogger("pxl")


class _ReusableTCPServer(socketserver.TCPServer):
    allow_reuse_address = True


def _configure_logging(*, verbose: bool) -> None:
    """Configure stderr debug logging when verbose mode is requested."""
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    if verbose:
        logger.setLevel(logging.DEBUG)
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setLevel(logging.DEBUG)
        stream_handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        logger.addHandler(stream_handler)
    else:
        logger.setLevel(logging.WARNING)
        logger.addHandler(logging.NullHandler())


def validate_date(value: str) -> datetime.datetime:
    try:
        date: datetime.datetime = parser.parse(value)
    except (ValueError, OverflowError) as exc:
        raise click.BadParameter("Wrong date input.") from exc
    if date.tzinfo is not None:
        date = date.astimezone().replace(tzinfo=None)
    return date


def _normalize_endpoint(endpoint: str) -> tuple[str, bool]:
    """Strip whitespace, accidental http(s):// scheme, and trailing slashes."""
    raw = endpoint.strip()
    cleaned = raw
    for prefix in ("https://", "http://"):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix) :]
            break
    cleaned = cleaned.rstrip("/")
    return cleaned, cleaned != raw


def _load_state_or_exit(s3_client: upload.Client) -> state.Overview | None:
    try:
        return upload.load_state(s3_client)
    except Exception as exc:
        logger.exception("Failed to load remote state")
        err_console.print(
            f"[red]Failed to load remote state:[/red] {escape_markup(str(exc))}"
        )
        sys.exit(1)


def _render_albums_table(overview: state.Overview) -> Table:
    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("#", justify="right", style="dim", no_wrap=True)
    table.add_column("Album", style="bold")
    table.add_column("Date", no_wrap=True)
    table.add_column("Photos", justify="right", no_wrap=True)
    table.add_column("Slug", style="dim")

    for idx, album in enumerate(overview.sorted_albums(), start=1):
        table.add_row(
            str(idx),
            album.name_display,
            album.created_human,
            str(len(album.images)),
            album.name_nav,
        )
    return table


def _pick_album(overview: state.Overview, album_name: str | None) -> state.Album:
    albums = overview.sorted_albums()
    if not albums:
        err_console.print("[red]No albums found in remote state.[/red]")
        sys.exit(1)

    if album_name is not None:
        found = overview.find_album(album_name)
        if found is None:
            err_console.print(
                f"[red]Album '{escape_markup(album_name)}' does not exist.[/red] "
                "Run [bold]pxl list[/bold] to see available albums."
            )
            sys.exit(1)
        return found

    console.print(_render_albums_table(overview))
    choice: int = click.prompt(
        "Select album number",
        type=click.IntRange(1, len(albums)),
    )
    return albums[choice - 1]


def _run_build(cfg: config.Config) -> generate.BuildStats:
    output_dir = build_path
    output_dir.mkdir(parents=True, exist_ok=True)

    started = time.monotonic()
    err_console.print(f"Building site to [bold]{output_dir}[/bold]...")
    logger.info("Starting build into %s", output_dir)

    with upload.client(cfg, read_only=True) as s3_client:
        overview = _load_state_or_exit(s3_client)

        if overview is None:
            err_console.print(
                "[red]Remote state not found.[/red] Please run [bold]pxl upload[/bold] first."
            )
            sys.exit(1)

        bucket_puburl = f"https://{cfg.s3_bucket}.{cfg.s3_region}.{cfg.s3_endpoint}"
        stats = generate.build(
            overview=overview,
            output_dir=output_dir,
            template_dir=design_dir,
            bucket_puburl=bucket_puburl,
            public_image_url=cfg.public_image_url,
            site_title=cfg.site_title,
        )

    elapsed = time.monotonic() - started
    err_console.print(
        f"[green]Build complete[/green] in {elapsed:.1f}s: "
        f"{stats.written} written, {stats.unchanged} unchanged, {stats.removed} removed."
    )
    return stats


def _run_deploy(
    cfg: config.Config,
    *,
    checksum: bool = False,
    times: bool = True,
    dry_run: bool = False,
    yes: bool = False,
    verbose: bool = False,
) -> None:
    deploy.run_deploy(
        cfg,
        build_path,
        checksum=checksum,
        times=times,
        dry_run=dry_run,
        yes=yes,
        verbose=verbose,
        err_console=err_console,
    )


@click.group(name="pxl")
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    default=False,
    help="Enable verbose debug logging to stderr",
)
@click.pass_context
def cli(ctx: click.Context, verbose: bool) -> None:
    """Photo management script for S3 albums."""
    ctx.ensure_object(dict)
    ctx.obj["verbose"] = verbose
    _configure_logging(verbose=verbose)
    logger.debug("pxl invoked with args: %s", sys.argv[1:])


def _is_verbose(ctx: click.Context, local_verbose: bool = False) -> bool:
    root_verbose = bool(ctx.obj.get("verbose", False)) if ctx.obj else False
    if local_verbose and not root_verbose:
        _configure_logging(verbose=True)
    return root_verbose or local_verbose


@cli.command(name="init")
@click.option("--force", is_flag=True, default=False, help="Overwrite existing config")
@click.option(
    "--skip-test",
    is_flag=True,
    default=False,
    help="Skip testing S3 connection after saving",
)
def init_cmd(force: bool, skip_test: bool) -> None:
    """Initialize pxl configuration."""
    existing = config.load_optional()
    if config.is_initialized() and not force:
        err_console.print(
            "[yellow]pxl is already initialized.[/yellow] Add [bold]--force[/bold] to update."
        )
        sys.exit(1)

    err_console.print("We need some information. Please answer the prompts.")
    err_console.print(r"Defaults are shown in \[brackets]." + "\n")

    raw_s3_endpoint = click.prompt(
        "S3 endpoint",
        default=existing.s3_endpoint if existing else "digitaloceanspaces.com",
    )
    s3_endpoint, endpoint_normalized = _normalize_endpoint(raw_s3_endpoint)
    if endpoint_normalized:
        err_console.print(
            f"[dim]Normalized S3 endpoint to '{escape_markup(s3_endpoint)}'.[/dim]"
        )
    s3_region = click.prompt(
        "S3 region",
        default=existing.s3_region if existing else "ams3",
    ).strip()
    s3_bucket = click.prompt(
        "S3 bucket",
        default=existing.s3_bucket if existing else None,
    ).strip()
    s3_key_id = click.prompt(
        "S3 key ID",
        default=existing.s3_key_id if existing else None,
    ).strip()
    if existing is not None:
        secret_input = click.prompt(
            "S3 key secret (leave blank to keep existing)",
            default="",
            show_default=False,
            hide_input=True,
        )
        s3_key_secret = secret_input or existing.s3_key_secret
    else:
        s3_key_secret = click.prompt("S3 key secret (not shown)", hide_input=True)

    deploy_host = click.prompt(
        "Deploy host",
        default=existing.deploy_host if existing else None,
    ).strip()
    deploy_user = click.prompt(
        "Deploy user",
        default=existing.deploy_user if existing else None,
    ).strip()
    deploy_path = click.prompt(
        "Deploy path",
        default=existing.deploy_path if existing else None,
    ).strip()
    public_image_url = (
        click.prompt(
            "Public image base URL (optional)",
            default=existing.public_image_url if existing else "",
        )
        .strip()
        .rstrip("/")
    )
    site_title = (
        click.prompt(
            "Site title",
            default=existing.site_title if existing else "Photos",
        ).strip()
        or "Photos"
    )

    cfg = config.Config(
        s3_endpoint=s3_endpoint,
        s3_region=s3_region,
        s3_bucket=s3_bucket,
        s3_key_id=s3_key_id,
        s3_key_secret=s3_key_secret,
        deploy_host=deploy_host,
        deploy_user=deploy_user,
        deploy_path=deploy_path,
        public_image_url=public_image_url,
        site_title=site_title,
    )

    config.save(cfg)
    logger.info("Saved configuration to %s", config.PXL_CONFIG)
    err_console.print(f"[green]Configuration saved to {config.PXL_CONFIG}[/green]")

    if not skip_test and click.confirm("Test S3 connection now?", default=True):
        ok, message = upload.test_connection(cfg)
        if ok:
            logger.info("S3 connection test succeeded: %s", message)
            err_console.print(f"[green]{escape_markup(message)}[/green]")
        else:
            logger.warning("S3 connection test failed: %s", message)
            err_console.print(
                f"[yellow]S3 connection check failed:[/yellow] {escape_markup(message)}"
            )


@cli.command(name="clean")
@click.option(
    "--build", "clean_build", is_flag=True, help="Also remove local build dir"
)
@click.option("-y", "--yes", is_flag=True, help="Skip confirmation prompt")
def clean_cmd(clean_build: bool, yes: bool) -> None:
    """Clean pxl configuration (and optionally build cache) from system."""
    err_console.print("This operation will remove your `pxl` configuration.")
    if clean_build:
        err_console.print(
            f"It will also remove the local build directory ({build_path})."
        )
    err_console.print("Any deployed files or uploaded images are unaffected.\n")

    if not yes:
        click.confirm("Do you want to continue?", abort=True)

    if config.clean():
        logger.info("Removed config file %s", config.PXL_CONFIG)
        err_console.print("[green]Config cleaned.[/green]")
    else:
        err_console.print("No config file found to remove.")

    if clean_build and build_path.is_dir():
        shutil.rmtree(build_path)
        logger.info("Removed build directory %s", build_path)
        err_console.print(f"[green]Removed build directory {build_path}.[/green]")


@cli.command(name="list")
@click.option("--json", "as_json", is_flag=True, help="Output albums as JSON")
def list_cmd(as_json: bool) -> None:
    """List all albums stored in S3."""
    cfg = config.load()
    with upload.client(cfg, read_only=True) as s3_client:
        overview = _load_state_or_exit(s3_client)

    if overview is None or not overview.albums:
        if as_json:
            click.echo("[]")
        else:
            err_console.print("No albums found.")
        return

    albums = overview.sorted_albums()
    if as_json:
        payload = [
            {
                "name_display": album.name_display,
                "name_nav": album.name_nav,
                "created": album.created.isoformat(timespec="seconds"),
                "photo_count": len(album.images),
            }
            for album in albums
        ]
        click.echo(json.dumps(payload, indent=2))
        return

    console.print(_render_albums_table(overview))
    total_photos = sum(len(album.images) for album in albums)
    console.print(f"[dim]{len(albums)} album(s), {total_photos} photo(s) total[/dim]")


@cli.command(name="edit")
@click.argument("album_name", required=False)
@click.option("--name", "new_name", default=None, help="New album display name")
@click.option("--date", "new_date", default=None, help="New album date")
@click.option("-y", "--yes", is_flag=True, help="Auto-confirm merge/deploy prompts")
@click.option(
    "--deploy",
    "do_deploy",
    is_flag=True,
    help="Automatically build and deploy after editing",
)
@click.option("--force", is_flag=True, help="Force break remote lock")
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose logging")
@click.pass_context
def edit_cmd(
    ctx: click.Context,
    album_name: str | None,
    new_name: str | None,
    new_date: str | None,
    yes: bool,
    do_deploy: bool,
    force: bool,
    verbose: bool,
) -> None:
    """Edit the name and date of an album."""
    is_verbose = _is_verbose(ctx, verbose)
    cfg = config.load()
    with upload.client(cfg, break_lock=force) as s3_client:
        overview = _load_state_or_exit(s3_client) or state.Overview.empty()

        old_album = _pick_album(overview, album_name)

        if new_name is None and new_date is None:
            resolved_name = click.prompt(
                "What should the new album name be?", default=old_album.name_display
            ).strip()
            resolved_date = click.prompt(
                "What should the new album date be?",
                default=old_album.created.strftime("%Y-%m-%d %H:%M:%S"),
                value_proc=validate_date,
            )
        else:
            resolved_name = (
                new_name.strip() if new_name is not None else old_album.name_display
            )
            resolved_date = (
                validate_date(new_date) if new_date is not None else old_album.created
            )

        if not resolved_name:
            err_console.print("[red]Album name cannot be empty.[/red]")
            sys.exit(1)

        alt_album = overview.get_album_by_name(resolved_name)
        if alt_album and resolved_name != old_album.name_display:
            if not yes:
                click.confirm(
                    f"An album named '{resolved_name}' already exists. Merge albums?",
                    abort=True,
                )
            merged_album = copy.deepcopy(alt_album)
            merged_album.created = resolved_date
            seen_uuids = {img.remote_uuid for img in alt_album.images}
            merged_album.images = list(alt_album.images) + [
                img for img in old_album.images if img.remote_uuid not in seen_uuids
            ]
            overview = overview.remove_album(old_album)
            overview = overview.edit_album(alt_album, merged_album)
            upload.save_state(s3_client, overview)
            logger.info(
                "Merged album '%s' into '%s'",
                old_album.name_display,
                merged_album.name_display,
            )
            err_console.print(
                f"[green]Merged '{escape_markup(old_album.name_display)}' "
                f"into '{escape_markup(merged_album.name_display)}'.[/green]"
            )
        else:
            updated_album = copy.deepcopy(old_album)
            updated_album.name_display = resolved_name
            if resolved_name != old_album.name_display:
                updated_album.name_nav = overview.unique_slug(
                    resolved_name, exclude=old_album
                )
            updated_album.created = resolved_date

            overview = overview.edit_album(old_album, updated_album)
            upload.save_state(s3_client, overview)
            logger.info(
                "Updated album '%s' -> '%s' (slug: %s)",
                old_album.name_display,
                updated_album.name_display,
                updated_album.name_nav,
            )
            err_console.print(
                f"[green]Updated album '{escape_markup(updated_album.name_display)}' "
                f"(slug: {updated_album.name_nav}).[/green]"
            )

    if do_deploy:
        _run_build(cfg)
        _run_deploy(cfg, yes=yes, verbose=is_verbose)
    else:
        err_console.print(
            "[dim]Tip: run 'pxl publish' to build and deploy your changes.[/dim]"
        )


@cli.command(name="upload")
@click.argument("dir_name")
@click.option("--name", "album_name", default=None, help="Album display name")
@click.option("--date", "album_date", default=None, help="Album date")
@click.option(
    "--workers",
    default=4,
    show_default=True,
    type=click.IntRange(1, 32),
    help="Number of parallel conversion/upload workers",
)
@click.option(
    "-y",
    "--yes",
    is_flag=True,
    help="Auto-confirm appending to existing album (and deploy deletions with --deploy)",
)
@click.option(
    "--deploy",
    "do_deploy",
    is_flag=True,
    help="Automatically build and deploy after uploading",
)
@click.option("--force", is_flag=True, help="Force break remote lock")
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose logging")
@click.pass_context
def upload_cmd(
    ctx: click.Context,
    dir_name: str,
    album_name: str | None,
    album_date: str | None,
    workers: int,
    yes: bool,
    do_deploy: bool,
    force: bool,
    verbose: bool,
) -> None:
    """Convert and upload a directory of photos to S3."""
    is_verbose = _is_verbose(ctx, verbose)
    cfg = config.load()

    dir_path = Path(dir_name)
    if not dir_path.is_dir():
        err_console.print(
            f"[red]{escape_markup(str(dir_path))} is not a directory.[/red]"
        )
        sys.exit(1)

    image_files = compress.find_images(dir_path)
    if not image_files:
        supported = ", ".join(
            sorted(ext.lstrip(".").upper() for ext in compress.SUPPORTED_EXTENSIONS)
        )
        err_console.print(
            f"[red]{escape_markup(str(dir_path))} does not contain any supported image files.[/red]\n"
            f"Supported formats: {supported}"
        )
        sys.exit(1)

    format_summary = ", ".join(
        f"{count} {fmt}"
        for fmt, count in compress.summarize_formats(image_files).items()
    )
    logger.info(
        "Found %d image(s) in %s (%s)", len(image_files), dir_path, format_summary
    )
    err_console.print(
        f"Found [bold]{len(image_files)}[/bold] image(s) ({format_summary})."
    )

    detected_date: datetime.datetime | None = None
    if album_date is None:
        detected_date = compress.extract_capture_date(image_files)
        if detected_date is not None:
            logger.debug("Detected EXIF capture date: %s", detected_date.isoformat())
            err_console.print(
                f"Detected capture date from EXIF: [cyan]{detected_date.strftime('%Y-%m-%d %H:%M')}[/cyan]"
            )

    with upload.client(cfg, break_lock=force) as s3_client:
        resolved_name = (
            album_name
            if album_name is not None
            else click.prompt(
                "What name should the album have?",
                default=dir_path.resolve().name.title(),
            )
        ).strip()

        if not resolved_name:
            err_console.print("[red]Album name cannot be empty.[/red]")
            sys.exit(1)

        overview = _load_state_or_exit(s3_client) or state.Overview.empty()

        album = overview.get_album_by_name(resolved_name)
        if album is not None:
            if album_date is not None:
                err_console.print(
                    "[yellow]Note: --date is ignored when appending to an existing album.[/yellow]"
                )
            if not yes:
                click.confirm(
                    f"Album '{resolved_name}' already exists ({len(album.images)} photos). "
                    "Add to existing album?",
                    abort=True,
                )
        else:
            if album_date is not None:
                resolved_date = validate_date(album_date)
            else:
                default_date = (
                    detected_date
                    if detected_date is not None
                    else datetime.datetime.now()
                )
                resolved_date = click.prompt(
                    "What date was the album created?",
                    default=default_date.strftime("%Y-%m-%d %H:%M:%S"),
                    value_proc=validate_date,
                )

            slug = overview.unique_slug(resolved_name)
            logger.info("Creating album '%s' (slug: %s)", resolved_name, slug)
            err_console.print(
                f"Creating new album [bold]{escape_markup(resolved_name)}[/bold] (slug: {slug})."
            )
            album = state.Album(
                name_display=resolved_name,
                name_nav=slug,
                created=resolved_date,
                images=[],
            )

        started = time.monotonic()
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeRemainingColumn(),
            console=err_console,
        ) as progress:
            task_id = progress.add_task(
                f"Uploading to {escape_markup(album.name_display)}",
                total=len(image_files),
            )

            def _on_progress(path: Path, status: str) -> None:
                progress.advance(task_id)
                progress.update(
                    task_id,
                    description=f"Uploading ({status}: {escape_markup(path.name)})",
                )

            try:
                batch_result = upload.upload_batch(
                    s3_client,
                    overview,
                    album,
                    image_files,
                    workers=workers,
                    on_progress=_on_progress,
                )
            except KeyboardInterrupt:
                logger.warning("Upload interrupted by user; checkpoint saved")
                err_console.print(
                    "\n[yellow]Upload interrupted.[/yellow] "
                    "Completed photos were saved to state.json; re-run to resume."
                )
                sys.exit(130)

    elapsed = time.monotonic() - started
    logger.info(
        "Upload finished in %.1fs: %d uploaded, %d skipped, %d failed",
        elapsed,
        len(batch_result.uploaded),
        len(batch_result.skipped),
        len(batch_result.failed),
    )
    err_console.print(
        f"[green]Done[/green] in {elapsed:.1f}s: "
        f"{len(batch_result.uploaded)} uploaded, "
        f"{len(batch_result.skipped)} skipped (duplicates), "
        f"{len(batch_result.failed)} failed."
    )
    if batch_result.failed:
        err_console.print("[red]Failed files:[/red]")
        for path, reason in batch_result.failed:
            err_console.print(
                f"  - {escape_markup(path.name)}: {escape_markup(reason)}"
            )
        if do_deploy:
            err_console.print(
                "[yellow]Skipping --deploy because some uploads failed.[/yellow] "
                "Fix or re-run [bold]pxl upload[/bold], or run [bold]pxl publish[/bold] "
                "to deploy the uploaded photos."
            )
        sys.exit(1)

    if do_deploy:
        _run_build(cfg)
        _run_deploy(cfg, yes=yes, verbose=is_verbose)
    else:
        err_console.print(
            "[dim]Tip: run 'pxl publish' to build and deploy your changes.[/dim]"
        )


@cli.command(name="build")
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose logging")
@click.pass_context
def build_cmd(ctx: click.Context, verbose: bool) -> None:
    """Incrementally build the static site from remote state."""
    _is_verbose(ctx, verbose)
    cfg = config.load()
    _run_build(cfg)


@cli.command(name="preview")
@click.option("--port", default=8000, show_default=True, type=int, help="Port to use")
@click.option(
    "--bind",
    default="127.0.0.1",
    show_default=True,
    help="Address to bind on (use 0.0.0.0 for all interfaces)",
)
@click.option(
    "--no-browser", is_flag=True, help="Do not open a web browser automatically"
)
def preview_cmd(port: int, bind: str, no_browser: bool) -> None:
    """Run a local webserver on build output."""
    output_dir = build_path
    if not output_dir.is_dir():
        err_console.print(
            "[red]No output to serve.[/red] Please run [bold]pxl build[/bold] first."
        )
        sys.exit(1)

    url_host = "localhost" if bind in ("", "0.0.0.0", "::", "127.0.0.1") else bind
    url = f"http://{url_host}:{port}"

    server_address = (bind, port)
    handler_class = functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=str(output_dir)
    )
    with _ReusableTCPServer(server_address, handler_class) as httpd:
        err_console.print(
            f"Serving [bold]{escape_markup(str(output_dir))}[/bold] at {url} (Ctrl-C to stop)"
        )
        if not no_browser:
            click.launch(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            err_console.print("\nStopped preview server.")


@cli.command(name="deploy")
@click.option(
    "--checksum",
    is_flag=True,
    help="Use rsync --checksum instead of fast --times comparison",
)
@click.option(
    "--times/--no-times",
    default=True,
    show_default=True,
    help="Preserve file modification times (disable if remote files are owned by another user)",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Preview files that would be uploaded or deleted without changing remote",
)
@click.option("-y", "--yes", is_flag=True, help="Skip delete confirmation prompt")
@click.option("-v", "--verbose", is_flag=True, help="Show detailed rsync/debug logs")
@click.pass_context
def deploy_cmd(
    ctx: click.Context,
    checksum: bool,
    times: bool,
    dry_run: bool,
    yes: bool,
    verbose: bool,
) -> None:
    """Deploy the static output via rsync."""
    is_verbose = _is_verbose(ctx, verbose)
    cfg = config.load()
    _run_deploy(
        cfg,
        checksum=checksum,
        times=times,
        dry_run=dry_run,
        yes=yes,
        verbose=is_verbose,
    )


@cli.command(name="publish")
@click.option(
    "--checksum",
    is_flag=True,
    help="Use rsync --checksum instead of fast --times comparison",
)
@click.option(
    "--times/--no-times",
    default=True,
    show_default=True,
    help="Preserve file modification times (disable if remote files are owned by another user)",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Build locally and preview deploy changes without modifying remote",
)
@click.option("-y", "--yes", is_flag=True, help="Skip delete confirmation prompt")
@click.option("-v", "--verbose", is_flag=True, help="Show detailed rsync/debug logs")
@click.pass_context
def publish_cmd(
    ctx: click.Context,
    checksum: bool,
    times: bool,
    dry_run: bool,
    yes: bool,
    verbose: bool,
) -> None:
    """Build the static site and deploy it in one step."""
    is_verbose = _is_verbose(ctx, verbose)
    cfg = config.load()
    _run_build(cfg)
    _run_deploy(
        cfg,
        checksum=checksum,
        times=times,
        dry_run=dry_run,
        yes=yes,
        verbose=is_verbose,
    )


@cli.command(name="delete")
@click.argument("album_name", required=False)
@click.option(
    "-y",
    "--yes",
    is_flag=True,
    help="Skip confirmation prompt (and deploy deletions with --deploy)",
)
@click.option(
    "--deploy",
    "do_deploy",
    is_flag=True,
    help="Automatically build and deploy after deleting",
)
@click.option("--force", is_flag=True, help="Force break remote lock")
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose logging")
@click.pass_context
def delete_cmd(
    ctx: click.Context,
    album_name: str | None,
    yes: bool,
    do_deploy: bool,
    force: bool,
    verbose: bool,
) -> None:
    """Delete an album and all of its pictures from S3."""
    is_verbose = _is_verbose(ctx, verbose)
    cfg = config.load()

    with upload.client(cfg, break_lock=force) as s3_client:
        overview = _load_state_or_exit(s3_client) or state.Overview.empty()

        album = _pick_album(overview, album_name)
        photo_count = len(album.images)

        if not yes:
            click.confirm(
                f"Permanently delete album '{album.name_display}' "
                f"and all {photo_count} photo(s) from S3?",
                abort=True,
            )

        keys = upload.album_s3_keys(album)
        if keys:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                MofNCompleteColumn(),
                console=err_console,
            ) as progress:
                task_id = progress.add_task(
                    f"Deleting S3 objects for {escape_markup(album.name_display)}",
                    total=len(keys),
                )
                try:
                    upload.delete_images(
                        s3_client,
                        keys,
                        on_batch=lambda count: progress.advance(task_id, count),
                    )
                except RuntimeError as exc:
                    logger.error("Failed to delete S3 objects: %s", exc)
                    err_console.print(
                        f"[red]Failed to delete S3 objects:[/red] {escape_markup(str(exc))}\n"
                        "[yellow]Remote state.json was not modified; re-run `pxl delete` to retry.[/yellow]"
                    )
                    sys.exit(1)

        overview = overview.remove_album(album)
        upload.save_state(s3_client, overview)
        logger.info(
            "Deleted album '%s' (%d photos, %d S3 objects)",
            album.name_display,
            photo_count,
            len(keys),
        )
        err_console.print(
            f"[green]Deleted album '{escape_markup(album.name_display)}' "
            f"({photo_count} photo(s), {len(keys)} S3 object(s)).[/green]"
        )

    if do_deploy:
        _run_build(cfg)
        _run_deploy(cfg, yes=yes, verbose=is_verbose)
    else:
        err_console.print(
            "[dim]Tip: run 'pxl publish' to build and deploy your changes.[/dim]"
        )


def main() -> None:
    cli()
