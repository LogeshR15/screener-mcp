"""
Safe read/write for the user's local JSON state (portfolio, notebook).

These files are the only copy of the user's data, so a read failure must never
be treated as "no data": the next save would overwrite everything. Reads raise
``ToolError("local_data_unreadable")`` instead, and writes go through a temp
file + ``os.replace`` so a crash mid-write can't leave a truncated file. The
previous version is kept as ``<file>.bak``.
"""

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Optional

from .envelope import ToolError


def read_json(path: Path, label: str = "local data") -> Optional[Any]:
    """Return the parsed JSON at ``path``, or None if the file doesn't exist.

    Any other failure (bad JSON, bad encoding, permissions) raises ToolError so
    the caller stops before it saves over the user's data.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        raise _unreadable(path, label, e) from e
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise _unreadable(path, label, e) from e


def write_json_atomic(path: Path, data: Any) -> None:
    """Write ``data`` as JSON atomically, keeping the old file as ``<file>.bak``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            shutil.copy2(path, backup_path(path))
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def backup_path(path: Path) -> Path:
    return path.with_name(path.name + ".bak")


def unreadable_error(path: Path, label: str, problem: str) -> ToolError:
    """A ToolError for a file that parsed but doesn't have the expected shape."""
    return _unreadable(path, label, problem)


def _unreadable(path: Path, label: str, problem: Any) -> ToolError:
    bak = backup_path(path)
    hint = f" A previous version may be at {bak}." if bak.exists() else ""
    return ToolError(
        f"Could not read your {label} at {path} ({problem}). Nothing was changed. "
        f"Fix or move the file and try again.{hint}",
        "local_data_unreadable",
        path=str(path),
    )
