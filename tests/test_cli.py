from __future__ import annotations

import datetime
import io
import json
import os
import stat
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from click.testing import CliRunner
from PIL import Image

from pxl import cli, config, state, upload


class _FakeExceptions:
    class NoSuchKey(Exception):
        pass


class _FakeBoto:
    def __init__(self, initial_state: state.Overview | None = None) -> None:
        self.exceptions = _FakeExceptions
        self.objects: dict[str, bytes] = {}
        self.uploaded_keys: list[str] = []
        self.deleted_batches: list[list[str]] = []
        if initial_state is not None:
            self.objects["state.json"] = json.dumps(initial_state.to_json()).encode()

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        _ = Bucket
        if Key not in self.objects:
            raise self.exceptions.NoSuchKey(Key)
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(
        self,
        Body: str | bytes,
        Bucket: str,
        ContentType: str,
        Key: str,
    ) -> None:
        _ = (Bucket, ContentType)
        self.objects[Key] = Body.encode() if isinstance(Body, str) else Body

    def upload_file(
        self,
        Filename: str,
        Bucket: str,
        ExtraArgs: dict[str, str],
        Key: str,
    ) -> None:
        _ = (Bucket, ExtraArgs)
        self.objects[Key] = Path(Filename).read_bytes()
        self.uploaded_keys.append(Key)

    def delete_objects(
        self,
        Delete: dict[str, list[dict[str, str]]],
        Bucket: str,
    ) -> None:
        _ = Bucket
        keys = [item["Key"] for item in Delete["Objects"]]
        self.deleted_batches.append(keys)
        for key in keys:
            self.objects.pop(key, None)


def _sample_config() -> config.Config:
    return config.Config(
        s3_endpoint="digitaloceanspaces.com",
        s3_region="ams3",
        s3_bucket="test-bucket",
        s3_key_id="key",
        s3_key_secret="secret",
        deploy_host="example.com",
        deploy_user="deploy",
        deploy_path="/var/www/photos",
        public_image_url="https://cdn.example.com",
        site_title="Test Gallery",
    )


def test_build_deploy_rsync_defaults_to_times_and_supports_checksum(
    tmp_path: Path,
) -> None:
    cfg = _sample_config()
    cmd_default = cli.build_deploy_rsync(tmp_path, cfg, dry_run=False, checksum=False)
    assert "--times" in cmd_default
    assert "--omit-dir-times" in cmd_default
    assert "--itemize-changes" in cmd_default
    assert "--checksum" not in cmd_default
    assert "--progress" not in cmd_default

    cmd_checksum = cli.build_deploy_rsync(tmp_path, cfg, dry_run=False, checksum=True)
    assert "--times" in cmd_checksum
    assert "--omit-dir-times" in cmd_checksum
    assert "--checksum" in cmd_checksum

    cmd_no_times = cli.build_deploy_rsync(
        tmp_path, cfg, dry_run=False, checksum=True, times=False
    )
    assert "--times" not in cmd_no_times
    assert "--omit-dir-times" not in cmd_no_times
    assert "--checksum" in cmd_no_times

    cmd_dry = cli.build_deploy_rsync(tmp_path, cfg, dry_run=True, checksum=False)
    assert "--dry-run" in cmd_dry
    assert "--itemize-changes" in cmd_dry
    assert "--checksum" not in cmd_dry


def test_config_save_sets_0600_permissions(tmp_path: Path, monkeypatch: Any) -> None:
    cfg_dir = tmp_path / ".config" / "pxl"
    cfg_file = cfg_dir / "config.json"
    monkeypatch.setattr(config, "PXL_DIR", cfg_dir)
    monkeypatch.setattr(config, "PXL_CONFIG", cfg_file)

    cfg = _sample_config()
    config.save(cfg)

    mode = stat.S_IMODE(os.stat(cfg_file).st_mode)
    assert mode == 0o600
    assert config.load() == cfg


def test_list_cmd_json_output_is_read_only(monkeypatch: Any) -> None:
    album = state.Album(
        created=datetime.datetime(2025, 4, 1, 12, 0),
        images=[
            state.Image(
                remote_uuid=uuid.uuid4(),
                available_sizes=[state.Size.original],
            )
        ],
        name_display="Spring Hike",
        name_nav="spring-hike",
    )
    fake_boto = _FakeBoto(state.Overview(albums=[album]))
    read_only_flags: list[bool] = []

    @contextmanager
    def _fake_client(
        cfg: config.Config, *, break_lock: bool = False, read_only: bool = False
    ) -> Iterator[upload.Client]:
        _ = break_lock
        read_only_flags.append(read_only)
        yield upload.Client(boto=fake_boto, cfg=cfg)

    monkeypatch.setattr(config, "load", _sample_config)
    monkeypatch.setattr(upload, "client", _fake_client)

    runner = CliRunner()
    res = runner.invoke(cli.cli, ["list", "--json"])
    assert res.exit_code == 0
    assert read_only_flags == [True]
    data = json.loads(res.output)
    assert data[0]["name_display"] == "Spring Hike"
    assert data[0]["photo_count"] == 1


def test_delete_cmd_requires_confirmation_and_batches_s3_deletes(
    monkeypatch: Any,
) -> None:
    images = [
        state.Image(
            remote_uuid=uuid.uuid4(),
            available_sizes=[state.Size.original, state.Size.thumbnail_w_400],
        )
        for _ in range(5)
    ]
    album = state.Album(
        created=datetime.datetime(2025, 1, 1),
        images=images,
        name_display="Old Party",
        name_nav="old-party",
    )
    fake_boto = _FakeBoto(state.Overview(albums=[album]))

    @contextmanager
    def _fake_client(
        cfg: config.Config, *, break_lock: bool = False, read_only: bool = False
    ) -> Iterator[upload.Client]:
        _ = (break_lock, read_only)
        yield upload.Client(boto=fake_boto, cfg=cfg)

    monkeypatch.setattr(config, "load", _sample_config)
    monkeypatch.setattr(upload, "client", _fake_client)

    runner = CliRunner()
    # Declining confirmation aborts without deleting anything
    res_abort = runner.invoke(cli.cli, ["delete", "Old Party"], input="n\n")
    assert res_abort.exit_code != 0
    assert fake_boto.deleted_batches == []

    # Confirming deletes all 10 keys in a single batched S3 request
    res_ok = runner.invoke(cli.cli, ["delete", "Old Party", "--yes"])
    assert res_ok.exit_code == 0
    assert len(fake_boto.deleted_batches) == 1
    assert len(fake_boto.deleted_batches[0]) == 10

    saved = state.Overview.from_json(json.loads(fake_boto.objects["state.json"]))
    assert saved is not None
    assert saved.albums == []


def test_upload_converts_png_and_skips_duplicates_on_rerun(
    tmp_path: Path, monkeypatch: Any
) -> None:
    photos_dir = tmp_path / "trip"
    photos_dir.mkdir()
    Image.new("RGBA", (800, 600), (20, 40, 60, 255)).save(
        photos_dir / "pic1.png", format="PNG"
    )
    Image.new("RGB", (600, 400), (200, 100, 50)).save(
        photos_dir / "pic2.webp", format="WEBP"
    )

    fake_boto = _FakeBoto(state.Overview.empty())

    @contextmanager
    def _fake_client(
        cfg: config.Config, *, break_lock: bool = False, read_only: bool = False
    ) -> Iterator[upload.Client]:
        _ = (break_lock, read_only)
        yield upload.Client(boto=fake_boto, cfg=cfg)

    monkeypatch.setattr(config, "load", _sample_config)
    monkeypatch.setattr(upload, "client", _fake_client)

    runner = CliRunner()
    res1 = runner.invoke(
        cli.cli,
        [
            "upload",
            str(photos_dir),
            "--name",
            "Weekend Trip",
            "--date",
            "2025-07-04",
            "--workers",
            "1",
        ],
    )
    assert res1.exit_code == 0, res1.output
    # Both images are 600-800px wide -> 2 variants each (original + w_400) = 4 JPEG uploads
    assert len(fake_boto.uploaded_keys) == 4
    assert all(key.endswith(".jpg") for key in fake_boto.uploaded_keys)

    # Re-running upload into same album skips both files as duplicates
    res2 = runner.invoke(
        cli.cli,
        [
            "upload",
            str(photos_dir),
            "--name",
            "Weekend Trip",
            "--workers",
            "1",
            "--yes",
        ],
    )
    assert res2.exit_code == 0, res2.output
    assert len(fake_boto.uploaded_keys) == 4  # no new uploads


def test_parse_rsync_itemize_separates_transfers_and_deletions() -> None:
    sample = (
        "*deleting   old-album/index.html\n"
        "*deleting   old-album/\n"
        ">f+++++++++ new-album/index.html\n"
        ">f..t...... index.html\n"
        ".f..t...... unchanged-album/index.html\n"
        "cd+++++++++ new-album/\n"
    )
    plan = cli._parse_rsync_itemize(sample)
    assert plan.transfers == ["new-album/index.html", "index.html"]
    assert plan.attr_updates == ["unchanged-album/index.html"]
    assert plan.deletions == ["old-album/index.html", "old-album/"]
    assert plan.total_ops == 5


def test_deploy_surfaces_rsync_stderr_and_hint_on_code_23(
    tmp_path: Path, monkeypatch: Any
) -> None:
    build_dir = tmp_path / "build"
    build_dir.mkdir()
    (build_dir / "index.html").write_text("<html></html>")

    log_path = tmp_path / "pxl.log"
    monkeypatch.setattr(cli.log, "get_log_file", lambda: log_path)
    monkeypatch.setattr(config, "is_initialized", lambda: True)
    monkeypatch.setattr(config, "load", _sample_config)
    monkeypatch.setattr(cli, "build_path", build_dir)
    monkeypatch.setattr(cli.shutil, "which", lambda _name: "/usr/bin/rsync")

    class _FakeDryProc:
        returncode = 0
        stdout = ".f..t...... index.html\n"
        stderr = ""

    class _FakePopen:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            self.stdout = io.StringIO(".f..t...... index.html\n")
            self.stderr = io.StringIO(
                'rsync: [generator] failed to set times on "/var/www/index.html": '
                "Operation not permitted (1)\n"
                "rsync error: some files/attrs were not transferred (code 23)\n"
            )

        def wait(self) -> int:
            return 23

    monkeypatch.setattr(cli.subprocess, "run", lambda *_a, **_kw: _FakeDryProc())
    monkeypatch.setattr(cli.subprocess, "Popen", _FakePopen)

    runner = CliRunner()
    res = runner.invoke(cli.cli, ["deploy", "--checksum"])
    assert res.exit_code == 23
    assert "failed to set times" in res.output
    assert "--no-times" in res.output
    assert log_path.is_file()
    assert "Operation not permitted" in log_path.read_text()


def test_publish_runs_build_and_skips_second_rsync_when_up_to_date(
    tmp_path: Path, monkeypatch: Any
) -> None:
    fake_boto = _FakeBoto(state.Overview.empty())

    @contextmanager
    def _fake_client(
        cfg: config.Config, *, break_lock: bool = False, read_only: bool = False
    ) -> Iterator[upload.Client]:
        _ = (break_lock, read_only)
        yield upload.Client(boto=fake_boto, cfg=cfg)

    rsync_calls: list[list[str]] = []

    class _FakeProc:
        def __init__(self) -> None:
            self.returncode = 0
            self.stdout = ""
            self.stderr = ""

    def _fake_run(cmd: list[str], **_kwargs: Any) -> _FakeProc:
        rsync_calls.append(cmd)
        return _FakeProc()

    monkeypatch.setattr(config, "load", _sample_config)
    monkeypatch.setattr(upload, "client", _fake_client)
    monkeypatch.setattr(cli, "build_path", tmp_path / "build")
    monkeypatch.setattr(cli.shutil, "which", lambda _name: "/usr/bin/rsync")
    monkeypatch.setattr(cli.subprocess, "run", _fake_run)

    runner = CliRunner()
    res = runner.invoke(cli.cli, ["publish"])
    assert res.exit_code == 0, res.output
    # Only the dry-run check was needed since remote is already up to date
    assert len(rsync_calls) == 1
    assert "--dry-run" in rsync_calls[0]
    assert "--times" in rsync_calls[0]
    assert "--checksum" not in rsync_calls[0]
