from __future__ import annotations

import datetime
import getpass
import json
import logging
import socket
import sys
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config as BotoConfig

from pxl import compress, config, state

_S3_DELETE_BATCH_LIMIT = 1000
logger = logging.getLogger("pxl")


@dataclass
class Client:
    boto: Any
    cfg: config.Config


@dataclass
class Lock:
    user: str
    hostname: str
    start_time: datetime.datetime

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Lock:
        return cls(
            user=data["user"],
            hostname=data["hostname"],
            start_time=datetime.datetime.fromisoformat(data["start_time"]),
        )

    def to_json(self) -> dict[str, str]:
        return {
            "user": self.user,
            "hostname": self.hostname,
            "start_time": self.start_time.isoformat(timespec="seconds"),
        }

    @classmethod
    def new(cls) -> Lock:
        return cls(
            user=getpass.getuser(),
            hostname=socket.gethostname(),
            start_time=datetime.datetime.now(),
        )


@dataclass
class UploadBatchResult:
    overview: state.Overview
    album: state.Album
    uploaded: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)


def make_boto_client(cfg: config.Config, *, max_pool_connections: int = 10) -> Any:
    """Create an independent boto3 S3 client."""
    endpoint_url = f"https://{cfg.s3_region}.{cfg.s3_endpoint}"
    session = boto3.session.Session()
    return session.client(
        service_name="s3",
        aws_access_key_id=cfg.s3_key_id,
        aws_secret_access_key=cfg.s3_key_secret,
        endpoint_url=endpoint_url,
        config=BotoConfig(max_pool_connections=max_pool_connections),
    )


def test_connection(cfg: config.Config) -> tuple[bool, str]:
    """Verify S3 credentials and bucket access using HeadBucket."""
    try:
        boto = make_boto_client(cfg)
        boto.head_bucket(Bucket=cfg.s3_bucket)
        return True, f"Successfully connected to bucket '{cfg.s3_bucket}'."
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _read_existing_lock(boto: Any, bucket: str) -> tuple[Lock | None, bool]:
    """
    Read remote `lock.json` if present.

    Returns `(lock, is_corrupt)`:
    - `(None, False)` when no lock exists
    - `(Lock, False)` when a valid lock exists
    - `(None, True)` when `lock.json` exists but cannot be parsed
    """
    try:
        object_data = boto.get_object(Key="lock.json", Bucket=bucket)
    except boto.exceptions.NoSuchKey:
        return None, False

    try:
        lock_json = json.load(object_data["Body"])
        if not isinstance(lock_json, dict):
            return None, True
        return Lock.from_json(lock_json), False
    except (json.JSONDecodeError, KeyError, ValueError, TypeError):
        return None, True


@contextmanager
def client(
    cfg: config.Config,
    *,
    break_lock: bool = False,
    read_only: bool = False,
) -> Iterator[Client]:
    """Context manager for an S3 client with optional write locking."""
    boto = make_boto_client(cfg)

    placed_lock = False
    try:
        existing_lock, lock_corrupt = _read_existing_lock(boto, cfg.s3_bucket)
        if existing_lock is not None or lock_corrupt:
            if existing_lock is not None:
                lock_info = (
                    f"{existing_lock.user}@{existing_lock.hostname} "
                    f"since {existing_lock.start_time}"
                )
            else:
                lock_info = "unknown owner (corrupted lock.json)"

            if read_only:
                print(
                    f"Note: remote state is currently locked by {lock_info}; "
                    "reading latest committed state.",
                    file=sys.stderr,
                )
            elif not break_lock:
                print("Lock exists, aborting.", file=sys.stderr)
                print(f"The state was locked by {lock_info}.", file=sys.stderr)
                print("Pass --force to break the lock.", file=sys.stderr)
                sys.exit(1)
            else:
                print(f"Breaking lock set by {lock_info}.", file=sys.stderr)

        if not read_only:
            logger.debug("Acquiring remote lock.json in bucket '%s'", cfg.s3_bucket)
            boto.put_object(
                Body=json.dumps(Lock.new().to_json()),
                Bucket=cfg.s3_bucket,
                ContentType="application/json",
                Key="lock.json",
            )
            placed_lock = True

        yield Client(boto=boto, cfg=cfg)

    finally:
        if placed_lock:
            logger.debug("Releasing remote lock.json in bucket '%s'", cfg.s3_bucket)
            try:
                boto.delete_objects(
                    Delete={"Objects": [{"Key": "lock.json"}]}, Bucket=cfg.s3_bucket
                )
            except Exception as exc:  # noqa: BLE001
                logger.error("Failed to release remote lock.json: %s", exc)
                print(
                    f"Warning: failed to release remote lock.json ({exc}). "
                    "Pass --force on the next write command if the lock remains.",
                    file=sys.stderr,
                )
        if hasattr(boto, "close"):
            boto.close()


def load_state(s3_client: Client) -> state.Overview | None:
    """Fetch and parse remote state.json. Returns None if it does not exist yet."""
    try:
        pxl_state_json = get_json(s3_client, "state.json")
    except s3_client.boto.exceptions.NoSuchKey:
        return None
    overview = state.Overview.from_json(pxl_state_json)
    if overview is None:
        raise ValueError("Remote state.json is malformed.")
    return overview


def save_state(s3_client: Client, overview: state.Overview) -> None:
    """Persist overview to remote state.json."""
    private_json(s3_client, json.dumps(overview.to_json()), "state.json")


def public_image_with_size(
    s3_client: Client,
    local_filename: Path,
    *,
    source_hash: str | None = None,
) -> state.Image:
    """Convert, compress, and upload all JPEG variants for a single image."""
    file_uuid = uuid.uuid4()
    uploaded_keys: list[str] = []

    with tempfile.TemporaryDirectory(prefix="pxl-") as tmpdir:
        local_scaled_files = compress.compress_image(local_filename, Path(tmpdir))
        try:
            for size, scaled_filename in local_scaled_files.items():
                object_name = f"{file_uuid}{size.path_suffix}.jpg"
                public_image(s3_client, scaled_filename, object_name)
                uploaded_keys.append(object_name)
        except Exception:
            if uploaded_keys:
                try:
                    delete_images(s3_client, uploaded_keys)
                except Exception as cleanup_exc:  # noqa: BLE001
                    logger.warning(
                        "Failed to clean up partial S3 objects %s: %s",
                        uploaded_keys,
                        cleanup_exc,
                    )
            raise

        available_sizes = list(local_scaled_files.keys())

    return state.Image(
        remote_uuid=file_uuid,
        available_sizes=available_sizes,
        source_hash=source_hash,
    )


def public_image(s3_client: Client, local_filename: Path, object_name: str) -> None:
    """Upload a local JPEG image as world-readable under `object_name`."""
    extra_args = {
        "ContentType": "image/jpeg",
        "ACL": "public-read",
        "ContentDisposition": "attachment",
        "CacheControl": "must-revalidate",
    }
    s3_client.boto.upload_file(
        Filename=str(local_filename),
        Bucket=s3_client.cfg.s3_bucket,
        ExtraArgs=extra_args,
        Key=object_name,
    )


def upload_batch(
    s3_client: Client,
    overview: state.Overview,
    album: state.Album,
    files: list[Path],
    *,
    workers: int = 4,
    checkpoint_interval: int = 20,
    on_progress: Callable[[Path, str], None] | None = None,
    worker_client_factory: Callable[[], Client] | None = None,
) -> UploadBatchResult:
    """
    Concurrently convert and upload `files` into `album`, skipping duplicates
    already recorded via `source_hash` and checkpointing `state.json` periodically
    and on interruption so uploaded photos are never orphaned.
    """
    result = UploadBatchResult(overview=overview, album=album)
    seen_hashes: set[str] = {
        img.source_hash for img in album.images if img.source_hash is not None
    }

    to_upload: list[tuple[int, Path, str]] = []
    for idx, path in enumerate(files):
        try:
            file_hash = compress.compute_file_hash(path)
        except OSError as exc:
            result.failed.append((path, str(exc)))
            if on_progress is not None:
                on_progress(path, "failed")
            continue

        if file_hash in seen_hashes:
            result.skipped.append(path)
            if on_progress is not None:
                on_progress(path, "skipped")
            continue

        seen_hashes.add(file_hash)
        to_upload.append((idx, path, file_hash))

    if not to_upload:
        return result

    completed: dict[int, state.Image] = {}
    processed: set[int] = set()
    since_checkpoint = 0
    thread_local = threading.local()
    clients_lock = threading.Lock()
    created_clients: list[Client] = []

    def _get_worker_client() -> Client:
        if workers <= 1:
            return s3_client
        worker_client: Client | None = getattr(thread_local, "client", None)
        if worker_client is None:
            if worker_client_factory is not None:
                worker_client = worker_client_factory()
            else:
                worker_client = Client(
                    boto=make_boto_client(s3_client.cfg),
                    cfg=s3_client.cfg,
                )
            thread_local.client = worker_client
            with clients_lock:
                created_clients.append(worker_client)
        return worker_client

    def _upload_one(path: Path, file_hash: str) -> state.Image:
        worker_client = _get_worker_client()
        return public_image_with_size(worker_client, path, source_hash=file_hash)

    def _commit_progress() -> tuple[state.Overview, state.Album]:
        ordered_new = [completed[i] for i in sorted(completed)]
        updated_album = album.add_images(ordered_new)
        updated_overview = overview.add_or_replace_album(updated_album)
        save_state(s3_client, updated_overview)
        return updated_overview, updated_album

    max_workers = max(1, workers)
    interrupted = False
    try:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_map: dict[Future[state.Image], tuple[int, Path]] = {
                executor.submit(_upload_one, path, file_hash): (idx, path)
                for idx, path, file_hash in to_upload
            }
            try:
                for future in as_completed(future_map):
                    idx, path = future_map[future]
                    processed.add(idx)
                    try:
                        image = future.result()
                    except Exception as exc:  # noqa: BLE001
                        logger.error("Failed to process/upload %s: %s", path, exc)
                        result.failed.append((path, str(exc)))
                        if on_progress is not None:
                            on_progress(path, "failed")
                        continue

                    logger.debug(
                        "Uploaded %s -> %s (%d variants)",
                        path.name,
                        image.remote_uuid,
                        len(image.available_sizes),
                    )
                    completed[idx] = image
                    result.uploaded.append(path)
                    since_checkpoint += 1
                    if on_progress is not None:
                        on_progress(path, "uploaded")

                    if since_checkpoint >= checkpoint_interval:
                        logger.info(
                            "Checkpointing state.json after %d uploaded images",
                            len(completed),
                        )
                        _commit_progress()
                        since_checkpoint = 0
            except KeyboardInterrupt:
                interrupted = True
                for fut in future_map:
                    fut.cancel()

        if interrupted:
            for fut, (idx, path) in future_map.items():
                if idx not in processed and not fut.cancelled():
                    processed.add(idx)
                    try:
                        completed[idx] = fut.result()
                        result.uploaded.append(path)
                    except Exception as exc:  # noqa: BLE001
                        logger.error("Failed to process/upload %s: %s", path, exc)
                        result.failed.append((path, str(exc)))
            if completed:
                _commit_progress()
            raise KeyboardInterrupt
    finally:
        for worker_client in created_clients:
            if hasattr(worker_client.boto, "close"):
                worker_client.boto.close()

    if completed:
        updated_overview, updated_album = _commit_progress()
        result.overview = updated_overview
        result.album = updated_album
    return result


def get_json(s3_client: Client, object_name: str) -> Any:
    resp = s3_client.boto.get_object(Bucket=s3_client.cfg.s3_bucket, Key=object_name)
    contents = resp["Body"].read()
    return json.loads(contents)


def private_json(s3_client: Client, contents: str, object_name: str) -> None:
    """Upload a JSON string as private under `object_name`."""
    s3_client.boto.put_object(
        Body=contents,
        Bucket=s3_client.cfg.s3_bucket,
        ContentType="application/json",
        Key=object_name,
    )


def delete_images(
    s3_client: Client,
    keys: list[str],
    *,
    on_batch: Callable[[int], None] | None = None,
) -> int:
    """Delete S3 object keys in batches of up to 1,000. Returns count deleted."""
    unique_keys = list(dict.fromkeys(keys))
    deleted = 0
    for start in range(0, len(unique_keys), _S3_DELETE_BATCH_LIMIT):
        batch = unique_keys[start : start + _S3_DELETE_BATCH_LIMIT]
        resp = s3_client.boto.delete_objects(
            Delete={"Objects": [{"Key": key} for key in batch]},
            Bucket=s3_client.cfg.s3_bucket,
        )
        if isinstance(resp, dict):
            errors = resp.get("Errors")
            if errors:
                details = ", ".join(
                    f"{err.get('Key', '?')}: {err.get('Message') or err.get('Code', 'unknown error')}"
                    for err in errors[:5]
                )
                extra = f" (+{len(errors) - 5} more)" if len(errors) > 5 else ""
                raise RuntimeError(
                    f"S3 failed to delete {len(errors)} object(s): {details}{extra}"
                )
        deleted += len(batch)
        if on_batch is not None:
            on_batch(len(batch))
    return deleted


def album_s3_keys(album: state.Album) -> list[str]:
    """Return all S3 object keys belonging to `album`."""
    keys: list[str] = []
    for image in album.images:
        for size in image.available_sizes:
            keys.append(f"{image.remote_uuid}{size.path_suffix}.jpg")
    return keys
