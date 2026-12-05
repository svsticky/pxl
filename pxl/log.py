from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path


def get_data_dir() -> Path:
    """Return the XDG data directory for pxl."""
    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data_home) if xdg_data_home else Path.home() / ".local" / "share"
    return base / "pxl"


def get_log_file() -> Path:
    """Return the persistent pxl log file path."""
    return get_data_dir() / "pxl.log"


def get_logger() -> logging.Logger:
    """Return the shared pxl application logger."""
    return logging.getLogger("pxl")


def setup_logging(*, verbose: bool = False, log_file: Path | None = None) -> Path:
    """
    Configure rotating file logging (DEBUG+) and optional verbose stderr logging.
    Returns the active log file path.
    """
    logger = get_logger()
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    # Clear existing handlers so repeated calls (e.g. in tests) don't duplicate logs
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    target_log = log_file if log_file is not None else get_log_file()
    target_log.parent.mkdir(parents=True, exist_ok=True)

    file_handler = RotatingFileHandler(
        target_log,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(file_handler)

    if verbose:
        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(logging.DEBUG)
        stream_handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        logger.addHandler(stream_handler)

    return target_log
