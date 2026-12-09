from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PXL_DIR = Path.home() / Path(".config") / Path("pxl")
PXL_CONFIG = PXL_DIR / Path("config.json")


@dataclass
class Config:
    s3_endpoint: str
    s3_region: str
    s3_bucket: str
    s3_key_id: str
    s3_key_secret: str
    deploy_host: str
    deploy_user: str
    deploy_path: str
    public_image_url: str
    site_title: str = "Photos"

    def to_json(self) -> dict[str, str]:
        return {
            "s3_endpoint": self.s3_endpoint,
            "s3_region": self.s3_region,
            "s3_bucket": self.s3_bucket,
            "s3_key_id": self.s3_key_id,
            "s3_key_secret": self.s3_key_secret,
            "deploy_host": self.deploy_host,
            "deploy_user": self.deploy_user,
            "deploy_path": self.deploy_path,
            "public_image_url": self.public_image_url,
            "site_title": self.site_title,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Config:
        return cls(
            s3_endpoint=data["s3_endpoint"],
            s3_region=data["s3_region"],
            s3_bucket=data["s3_bucket"],
            s3_key_id=data["s3_key_id"],
            s3_key_secret=data["s3_key_secret"],
            deploy_host=data["deploy_host"],
            deploy_user=data["deploy_user"],
            deploy_path=data["deploy_path"],
            public_image_url=data.get("public_image_url", ""),
            site_title=data.get("site_title", "Photos"),
        )


def load_optional() -> Config | None:
    if not is_initialized():
        return None
    try:
        with PXL_CONFIG.open(encoding="utf-8") as f:
            config_json = json.load(f)
        return Config.from_json(config_json)
    except (OSError, json.JSONDecodeError, KeyError, TypeError):
        return None


def load() -> Config:
    if not is_initialized():
        print("Please run `pxl init` before running other commands", file=sys.stderr)
        sys.exit(1)

    cfg = load_optional()
    if cfg is None:
        print(
            "Corrupted pxl config. Please run `pxl init --force` or `pxl clean`.",
            file=sys.stderr,
        )
        sys.exit(1)

    return cfg


def save(cfg: Config) -> None:
    PXL_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(PXL_CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg.to_json(), f, indent=2)
        f.write("\n")
    os.chmod(PXL_CONFIG, 0o600)


def clean() -> bool:
    try:
        PXL_CONFIG.unlink()
        return True
    except FileNotFoundError:
        return False


def is_initialized() -> bool:
    return PXL_CONFIG.is_file()


def get_data_dir() -> Path:
    """Return the XDG data directory for pxl."""
    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data_home) if xdg_data_home else Path.home() / ".local" / "share"
    return base / "pxl"
