from __future__ import annotations

import logging
import shlex
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import click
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

from pxl import config

logger = logging.getLogger("pxl")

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


@dataclass
class RsyncPlan:
    transfers: list[str]
    attr_updates: list[str]
    deletions: list[str]

    @property
    def total_ops(self) -> int:
        return len(self.transfers) + len(self.attr_updates) + len(self.deletions)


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


def parse_rsync_itemize(stdout: str) -> RsyncPlan:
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


def rsync_troubleshooting_hint(stderr_lines: list[str]) -> str | None:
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


def print_rsync_failure(
    phase: str,
    returncode: int,
    stderr_lines: list[str],
    *,
    err_console: Console,
    verbose: bool = False,
) -> None:
    reason = _RSYNC_EXIT_HINTS.get(returncode, "Unexpected rsync error")
    err_console.print(
        f"\n[red bold]Deploy {phase} failed[/red bold] "
        f"[red](rsync exit code {returncode}: {reason})[/red]"
    )

    non_empty = [line for line in stderr_lines if line.strip()]
    if non_empty:
        max_show = len(non_empty) if verbose else 20
        err_console.print("[red]rsync error output:[/red]")
        for line in non_empty[:max_show]:
            err_console.print(f"  {escape_markup(line)}")
        if len(non_empty) > max_show:
            err_console.print(
                f"  [dim]... and {len(non_empty) - max_show} more error line(s) "
                "(re-run with -v for full output)[/dim]"
            )

    hint = rsync_troubleshooting_hint(non_empty)
    if hint is not None:
        err_console.print(f"[yellow]{hint}[/yellow]")


def run_deploy(
    cfg: config.Config,
    output_dir: Path,
    *,
    checksum: bool = False,
    times: bool = True,
    dry_run: bool = False,
    yes: bool = False,
    verbose: bool = False,
    err_console: Console | None = None,
) -> None:
    if err_console is None:
        err_console = Console(stderr=True)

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
        print_rsync_failure(
            "dry-run",
            dry_result.returncode,
            dry_stderr,
            err_console=err_console,
            verbose=verbose,
        )
        sys.exit(dry_result.returncode)

    plan = parse_rsync_itemize(dry_result.stdout)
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
                err_console.print(f"  + {escape_markup(path)}")
            if len(plan.transfers) > max_show:
                err_console.print(f"  ... and {len(plan.transfers) - max_show} more")
        if plan.attr_updates:
            err_console.print("[dim]Timestamps to update in-place:[/dim]")
            for path in plan.attr_updates[:max_show]:
                err_console.print(f"  ~ {escape_markup(path)}")
            if len(plan.attr_updates) > max_show:
                err_console.print(f"  ... and {len(plan.attr_updates) - max_show} more")
        if plan.deletions:
            err_console.print("[yellow]Files to delete:[/yellow]")
            for path in plan.deletions[:max_show]:
                err_console.print(f"  - {escape_markup(path)}")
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
            err_console.print(f"  [yellow]- {escape_markup(path)}[/yellow]")
        if len(plan.deletions) > max_show:
            err_console.print(
                f"  [yellow]... and {len(plan.deletions) - max_show} more[/yellow]"
            )
        if not click.confirm("Continue?"):
            raise click.Abort()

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

    with subprocess.Popen(
        real_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as proc:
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
                        progress.console.print(f"  [dim]{escape_markup(line)}[/dim]")
                    if line.startswith(("*deleting", ">f", "<f", "cf", ".f")):
                        parts = line.split(None, 1)
                        label = parts[1] if len(parts) == 2 else line
                        if len(label) > 50:
                            label = f"...{label[-47:]}"
                        progress.advance(task_id)
                        progress.update(
                            task_id, description=f"Deploying ({escape_markup(label)})"
                        )
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            stderr_thread.join(timeout=2)
            err_console.print("\n[yellow]Deploy interrupted.[/yellow]")
            sys.exit(130)

        returncode = proc.wait()
        stderr_thread.join(timeout=5)
    elapsed = time.monotonic() - started

    if returncode != 0:
        print_rsync_failure(
            "transfer",
            returncode,
            stderr_lines,
            err_console=err_console,
            verbose=verbose,
        )
        sys.exit(returncode)

    logger.info("Deploy completed successfully in %.1fs", elapsed)
    err_console.print(f"[green]Deploy complete[/green] in {elapsed:.1f}s.")
