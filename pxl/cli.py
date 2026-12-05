from __future__ import annotations

import copy
import datetime
import functools
import http.server
import json
import shlex
import shutil
import socketserver
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import click
from dateutil import parser
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeRemainingColumn,
)
from rich.table import Table

from pxl import compress, config, generate, log, state, upload

package_dir = Path(__file__).resolve().parent
repo_root = package_dir.parent

if (package_dir / "design").is_dir():
    design_dir = package_dir / "design"
else:
    design_dir = repo_root / "design"

build_path = log.get_data_dir() / "build"

console = Console()
err_console = Console(stderr=True)
logger = log.get_logger()

_RSYNC_EXIT_HINTS: dict[int, str] = {
    1: "Syntax or usage error",
    2: "Protocol incompatibility",
    10: "Error in socket I/O",
    11: "Error in file I/O (e.g. disk full or permission denied)",
    12: "Error in rsync protocol data stream (remote rsync or SSH closed)",
    20: "Interrupted by signal",
    23: "Partial transfer: some files or attributes could not be transferred",
    24: "Partial transfer: some source files vanished",
    255: "SSH connection failed",
}


class _ReusableTCPServer(socketserver.TCPServer):
    allow_reuse_address = True


@dataclass
class RsyncPlan:
    transfers: list[str]
    attr_updates: list[str]
    deletions: list[str]

    @property
    def total_ops(self) -> int:
        return len(self.transfers) + len(self.attr_updates) + len(self.deletions)


def validate_date(value: str) -> datetime.datetime:
    try:
        date: datetime.datetime = parser.parse(value)
    except (ValueError, OverflowError) as exc:
        raise click.BadParameter("Wrong date input.") from exc
    return date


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
                f"[red]Album '{album_name}' does not exist.[/red] "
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
        try:
            overview = upload.load_state(s3_client)
        except Exception as exc:
            logger.exception("Failed to load remote state")
            err_console.print(f"[red]Failed to load remote state:[/red] {exc}")
            err_console.print(f"[dim]Full log: {log.get_log_file()}[/dim]")
            sys.exit(1)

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


def _parse_rsync_itemize(stdout: str) -> RsyncPlan:
    """Parse `rsync --itemize-changes` output into transfers, attribute updates, and deletions."""
    transfers: list[str] = []
    attr_updates: list[str] = []
    deletions: list[str] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("*deleting"):
            parts = line.split(None, 1)
            if len(parts) == 2:
                deletions.append(parts[1])
        elif line.startswith((">f", "<f", "cf")):
            parts = line.split(" ", 1)
            if len(parts) == 2:
                transfers.append(parts[1])
        elif line.startswith(".f"):
            parts = line.split(" ", 1)
            if len(parts) == 2:
                attr_updates.append(parts[1])
    return RsyncPlan(
        transfers=transfers,
        attr_updates=attr_updates,
        deletions=deletions,
    )


def _rsync_troubleshooting_hint(stderr_lines: list[str]) -> str | None:
    joined = "\n".join(stderr_lines).lower()
    if "failed to set times" in joined and "operation not permitted" in joined:
        return (
            "Hint: Existing files on the server appear to be owned by another user, "
            "so rsync cannot update their timestamps in-place. Either fix ownership "
            "on the server (`chown -R`) or deploy with `pxl deploy --checksum --no-times`."
        )
    if "permission denied" in joined:
        return (
            "Hint: Check SSH credentials/keys and write permissions on the remote "
            "deploy directory."
        )
    if "host key verification failed" in joined:
        return "Hint: Verify the server's SSH host key by connecting once with `ssh`."
    return None


def _print_rsync_failure(phase: str, returncode: int, stderr_lines: list[str]) -> None:
    reason = _RSYNC_EXIT_HINTS.get(returncode, "Unexpected rsync error")
    err_console.print(
        f"\n[red bold]Deploy {phase} failed[/red bold] "
        f"[red](rsync exit code {returncode}: {reason})[/red]"
    )

    non_empty = [line for line in stderr_lines if line.strip()]
    if non_empty:
        max_show = 20
        err_console.print("[red]rsync error output:[/red]")
        for line in non_empty[:max_show]:
            err_console.print(f"  {line}")
        if len(non_empty) > max_show:
            err_console.print(
                f"  [dim]... and {len(non_empty) - max_show} more error line(s)[/dim]"
            )

    hint = _rsync_troubleshooting_hint(non_empty)
    if hint is not None:
        err_console.print(f"[yellow]{hint}[/yellow]")

    err_console.print(f"[dim]Full log saved to: {log.get_log_file()}[/dim]")


def _run_deploy(
    cfg: config.Config,
    *,
    checksum: bool = False,
    times: bool = True,
    dry_run: bool = False,
    yes: bool = False,
    verbose: bool = False,
) -> None:
    output_dir = build_path
    if not output_dir.is_dir():
        err_console.print(
            "[red]No build output to deploy.[/red] "
            "Run [bold]pxl build[/bold] or [bold]pxl publish[/bold] first."
        )
        sys.exit(1)

    if shutil.which("rsync") is None:
        err_console.print("[red]rsync is not installed or not found on PATH.[/red]")
        sys.exit(1)

    dry_cmd = build_deploy_rsync(
        output_dir, cfg, dry_run=True, checksum=checksum, times=times
    )
    logger.info("Running rsync dry-run: %s", shlex.join(dry_cmd))

    with err_console.status("Checking remote differences with rsync..."):
        dry_result = subprocess.run(
            dry_cmd, capture_output=True, text=True, check=False
        )

    dry_stderr = dry_result.stderr.splitlines()
    for line in dry_stderr:
        if line.strip():
            logger.error("rsync dry-run stderr: %s", line)

    if dry_result.returncode != 0:
        _print_rsync_failure("dry-run", dry_result.returncode, dry_stderr)
        sys.exit(dry_result.returncode)

    plan = _parse_rsync_itemize(dry_result.stdout)
    logger.info(
        "Deploy plan: %d upload(s), %d timestamp update(s), %d deletion(s)",
        len(plan.transfers),
        len(plan.attr_updates),
        len(plan.deletions),
    )

    plan_parts = [
        f"[bold]{len(plan.transfers)}[/bold] file(s) to upload",
    ]
    if plan.attr_updates:
        plan_parts.append(f"[bold]{len(plan.attr_updates)}[/bold] timestamp update(s)")
    plan_parts.append(f"[bold]{len(plan.deletions)}[/bold] file(s) to delete")
    err_console.print(f"Deploy plan: {', '.join(plan_parts)}.")

    if dry_run:
        max_show = 25
        if plan.transfers:
            err_console.print("[cyan]Files to upload:[/cyan]")
            for path in plan.transfers[:max_show]:
                err_console.print(f"  + {path}")
            if len(plan.transfers) > max_show:
                err_console.print(f"  ... and {len(plan.transfers) - max_show} more")
        if plan.attr_updates:
            err_console.print("[dim]Timestamps to update in-place:[/dim]")
            for path in plan.attr_updates[:max_show]:
                err_console.print(f"  ~ {path}")
            if len(plan.attr_updates) > max_show:
                err_console.print(f"  ... and {len(plan.attr_updates) - max_show} more")
        if plan.deletions:
            err_console.print("[yellow]Files to delete:[/yellow]")
            for path in plan.deletions[:max_show]:
                err_console.print(f"  - {path}")
            if len(plan.deletions) > max_show:
                err_console.print(f"  ... and {len(plan.deletions) - max_show} more")
        return

    if plan.total_ops == 0:
        err_console.print("[green]Remote site is already up to date.[/green]")
        return

    if plan.deletions and not yes:
        max_show = 25
        err_console.print(
            f"[yellow]Warning: rsync will delete {len(plan.deletions)} remote file(s):[/yellow]"
        )
        for path in plan.deletions[:max_show]:
            err_console.print(f"  [yellow]- {path}[/yellow]")
        if len(plan.deletions) > max_show:
            err_console.print(
                f"  [yellow]... and {len(plan.deletions) - max_show} more[/yellow]"
            )
        if not click.confirm("Continue?"):
            err_console.print("Aborted.")
            return

    real_cmd = build_deploy_rsync(
        output_dir, cfg, dry_run=False, checksum=checksum, times=times
    )
    logger.info("Running rsync deploy: %s", shlex.join(real_cmd))

    started = time.monotonic()
    stderr_lines: list[str] = []

    def _drain_stderr(stream: object) -> None:
        if not hasattr(stream, "__iter__"):
            return
        for raw_line in stream:
            line = str(raw_line).rstrip("\r\n")
            if line:
                stderr_lines.append(line)
                logger.error("rsync stderr: %s", line)

    proc = subprocess.Popen(
        real_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    stderr_thread = threading.Thread(
        target=_drain_stderr, args=(proc.stderr,), daemon=True
    )
    stderr_thread.start()

    try:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeRemainingColumn(),
            console=err_console,
        ) as progress:
            task_id = progress.add_task(
                "Deploying via rsync", total=max(1, plan.total_ops)
            )
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                logger.debug("rsync: %s", line)
                if verbose:
                    progress.console.print(f"  [dim]{line}[/dim]")
                if line.startswith(("*deleting", ">f", "<f", "cf", ".f")):
                    parts = line.split(None, 1)
                    label = parts[1] if len(parts) == 2 else line
                    if len(label) > 50:
                        label = f"...{label[-47:]}"
                    progress.advance(task_id)
                    progress.update(task_id, description=f"Deploying ({label})")
    except KeyboardInterrupt:
        proc.terminate()
        proc.wait()
        stderr_thread.join(timeout=2)
        err_console.print("\n[yellow]Deploy interrupted.[/yellow]")
        sys.exit(130)

    returncode = proc.wait()
    stderr_thread.join(timeout=5)
    elapsed = time.monotonic() - started

    if returncode != 0:
        _print_rsync_failure("transfer", returncode, stderr_lines)
        sys.exit(returncode)

    logger.info("Deploy completed successfully in %.1fs", elapsed)
    err_console.print(f"[green]Deploy complete[/green] in {elapsed:.1f}s.")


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
    log.setup_logging(verbose=verbose)
    logger.debug("pxl invoked with args: %s", sys.argv[1:])


def _is_verbose(ctx: click.Context, local_verbose: bool = False) -> bool:
    root_verbose = bool(ctx.obj.get("verbose", False)) if ctx.obj else False
    if local_verbose and not root_verbose:
        log.setup_logging(verbose=True)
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
    err_console.print("Defaults are shown in [brackets].\n")

    s3_endpoint = click.prompt(
        "S3 endpoint",
        default=existing.s3_endpoint if existing else "digitaloceanspaces.com",
    )
    s3_region = click.prompt(
        "S3 region",
        default=existing.s3_region if existing else "ams3",
    )
    s3_bucket = click.prompt(
        "S3 bucket",
        default=existing.s3_bucket if existing else None,
    )
    s3_key_id = click.prompt(
        "S3 key ID",
        default=existing.s3_key_id if existing else None,
    )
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
    )
    deploy_user = click.prompt(
        "Deploy user",
        default=existing.deploy_user if existing else None,
    )
    deploy_path = click.prompt(
        "Deploy path",
        default=existing.deploy_path if existing else None,
    )
    public_image_url = click.prompt(
        "Public image base URL (optional)",
        default=existing.public_image_url if existing else "",
    )
    site_title = click.prompt(
        "Site title",
        default=existing.site_title if existing else "Photos",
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
            err_console.print(f"[green]{message}[/green]")
        else:
            logger.warning("S3 connection test failed: %s", message)
            err_console.print(f"[yellow]S3 connection check failed:[/yellow] {message}")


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
        try:
            overview = upload.load_state(s3_client)
        except Exception as exc:
            logger.exception("Failed to load remote state")
            err_console.print(f"[red]Failed to load remote state:[/red] {exc}")
            err_console.print(f"[dim]Full log: {log.get_log_file()}[/dim]")
            sys.exit(1)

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
    deploy: bool,
    force: bool,
    verbose: bool,
) -> None:
    """Edit the name and date of an album."""
    is_verbose = _is_verbose(ctx, verbose)
    cfg = config.load()
    with upload.client(cfg, break_lock=force) as s3_client:
        try:
            overview = upload.load_state(s3_client) or state.Overview.empty()
        except Exception as exc:
            logger.exception("Failed to load remote state")
            err_console.print(f"[red]Failed to load remote state:[/red] {exc}")
            err_console.print(f"[dim]Full log: {log.get_log_file()}[/dim]")
            sys.exit(1)

        old_album = _pick_album(overview, album_name)

        resolved_name = (
            new_name
            if new_name is not None
            else click.prompt(
                "What should the new album name be?", default=old_album.name_display
            )
        )
        if new_date is not None:
            resolved_date = validate_date(new_date)
        else:
            resolved_date = click.prompt(
                "What should the new album date be?",
                default=str(old_album.created),
                value_proc=validate_date,
            )

        alt_album = overview.get_album_by_name(resolved_name)
        if alt_album and resolved_name != old_album.name_display:
            if not yes:
                click.confirm(
                    f"An album named '{resolved_name}' already exists. Merge albums?",
                    abort=True,
                )
            merged_album = copy.deepcopy(alt_album)
            merged_album.created = resolved_date
            merged_album.images = alt_album.images + old_album.images
            overview = overview.remove_album(old_album)
            overview = overview.edit_album(alt_album, merged_album)
            upload.save_state(s3_client, overview)
            logger.info(
                "Merged album '%s' into '%s'",
                old_album.name_display,
                merged_album.name_display,
            )
            err_console.print(
                f"[green]Merged '{old_album.name_display}' into '{merged_album.name_display}'.[/green]"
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
                f"[green]Updated album '{updated_album.name_display}' "
                f"(slug: {updated_album.name_nav}).[/green]"
            )

    if deploy:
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
    "-y", "--yes", is_flag=True, help="Auto-confirm appending to existing album"
)
@click.option(
    "--deploy",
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
    deploy: bool,
    force: bool,
    verbose: bool,
) -> None:
    """Convert and upload a directory of photos to S3."""
    is_verbose = _is_verbose(ctx, verbose)
    cfg = config.load()

    dir_path = Path(dir_name)
    if not dir_path.is_dir():
        err_console.print(f"[red]{dir_path} is not a directory.[/red]")
        sys.exit(1)

    image_files = compress.find_images(dir_path)
    if not image_files:
        supported = ", ".join(
            sorted(ext.lstrip(".").upper() for ext in compress.SUPPORTED_EXTENSIONS)
        )
        err_console.print(
            f"[red]{dir_path} does not contain any supported image files.[/red]\n"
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

    detected_date = compress.extract_capture_date(image_files)
    if detected_date is not None:
        logger.debug("Detected EXIF capture date: %s", detected_date.isoformat())
        err_console.print(
            f"Detected capture date from EXIF: [cyan]{detected_date.strftime('%Y-%m-%d %H:%M')}[/cyan]"
        )

    started = time.monotonic()
    with upload.client(cfg, break_lock=force) as s3_client:
        resolved_name = (
            album_name
            if album_name is not None
            else click.prompt(
                "What name should the album have?",
                default=dir_path.resolve().name.title(),
            )
        )

        try:
            overview = upload.load_state(s3_client) or state.Overview.empty()
        except Exception as exc:
            logger.exception("Failed to load remote state")
            err_console.print(f"[red]Failed to load remote state:[/red] {exc}")
            err_console.print(f"[dim]Full log: {log.get_log_file()}[/dim]")
            sys.exit(1)

        album = overview.get_album_by_name(resolved_name)
        if album is not None:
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
                f"Creating new album [bold]{resolved_name}[/bold] (slug: {slug})."
            )
            album = state.Album(
                name_display=resolved_name,
                name_nav=slug,
                created=resolved_date,
                images=[],
            )

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeRemainingColumn(),
            console=err_console,
        ) as progress:
            task_id = progress.add_task(
                f"Uploading to {album.name_display}", total=len(image_files)
            )

            def _on_progress(path: Path, status: str) -> None:
                progress.advance(task_id)
                progress.update(
                    task_id,
                    description=f"Uploading ({status}: {path.name})",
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
            err_console.print(f"  - {path.name}: {reason}")
        err_console.print(f"[dim]Full log saved to: {log.get_log_file()}[/dim]")

    if deploy:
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
@click.option("--bind", default="", help="Address to bind on (default: all interfaces)")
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

    url = f"http://localhost:{port}"
    if not no_browser:
        click.launch(url)

    server_address = (bind, port)
    handler_class = functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=str(output_dir)
    )
    with _ReusableTCPServer(server_address, handler_class) as httpd:
        err_console.print(
            f"Serving [bold]{output_dir}[/bold] at {url} (Ctrl-C to stop)"
        )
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
    "--build",
    "do_build",
    is_flag=True,
    help="Run `pxl build` before deploying",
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
    do_build: bool,
    dry_run: bool,
    yes: bool,
    verbose: bool,
) -> None:
    """Deploy the static output via rsync."""
    is_verbose = _is_verbose(ctx, verbose)
    if not config.is_initialized():
        err_console.print(
            "[red]Config not initialized.[/red] Please run [bold]pxl init[/bold] first."
        )
        sys.exit(1)

    cfg = config.load()
    if do_build:
        _run_build(cfg)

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


def build_deploy_rsync(
    output_dir: Path,
    cfg: config.Config,
    dry_run: bool = False,
    checksum: bool = False,
    times: bool = True,
) -> list[str]:
    """
    Build the rsync command for deploying static output.

    Uses `--times --omit-dir-times` by default to match deterministic
    content-based file mtimes in O(1) stat() calls without attempting to
    modify directory timestamps. Uses `--itemize-changes` so pxl can render
    clean progress bars and capture stderr without flooding the terminal.
    """
    result = [
        "rsync",
        "--recursive",
        "--itemize-changes",
        "--compress",
        "--partial",
        "--delete",
    ]

    if times:
        result.append("--times")
        result.append("--omit-dir-times")

    if checksum:
        result.append("--checksum")

    if dry_run:
        result.append("--dry-run")

    result.append(f"{output_dir}/")
    result.append(f"{cfg.deploy_user}@{cfg.deploy_host}:{cfg.deploy_path}")
    return result


@cli.command(name="delete")
@click.argument("album_name", required=False)
@click.option("-y", "--yes", is_flag=True, help="Skip confirmation prompt")
@click.option(
    "--deploy",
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
    deploy: bool,
    force: bool,
    verbose: bool,
) -> None:
    """Delete an album and all of its pictures from S3."""
    is_verbose = _is_verbose(ctx, verbose)
    cfg = config.load()

    with upload.client(cfg, break_lock=force) as s3_client:
        try:
            overview = upload.load_state(s3_client) or state.Overview.empty()
        except Exception as exc:
            logger.exception("Failed to load remote state")
            err_console.print(f"[red]Failed to load remote state:[/red] {exc}")
            err_console.print(f"[dim]Full log: {log.get_log_file()}[/dim]")
            sys.exit(1)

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
                    f"Deleting S3 objects for {album.name_display}", total=len(keys)
                )
                upload.delete_images(
                    s3_client,
                    keys,
                    on_batch=lambda count: progress.advance(task_id, count),
                )

        overview = overview.remove_album(album)
        upload.save_state(s3_client, overview)
        logger.info(
            "Deleted album '%s' (%d photos, %d S3 objects)",
            album.name_display,
            photo_count,
            len(keys),
        )
        err_console.print(
            f"[green]Deleted album '{album.name_display}' "
            f"({photo_count} photo(s), {len(keys)} S3 object(s)).[/green]"
        )

    if deploy:
        _run_build(cfg)
        _run_deploy(cfg, yes=yes, verbose=is_verbose)
    else:
        err_console.print(
            "[dim]Tip: run 'pxl publish' to build and deploy your changes.[/dim]"
        )


def main() -> None:
    cli()
