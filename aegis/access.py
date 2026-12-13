"""Key-based access to preconfigured databases. Request data never selects a path."""

import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, Request

from .demo import Sandbox


def digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def validate_names(names):
    if (
        not names
        or len(set(names)) != len(names)
        or any(
            not isinstance(n, str) or not re.fullmatch("[a-z][a-z0-9_-]{0,39}", n)
            for n in names
        )
    ):
        raise ValueError(
            "Use unique lowercase workspace names starting with a letter (up to 40 characters)"
        )


def initialize(directory, names):
    """Create an entirely new directory. Only token digests go to disk."""
    validate_names(names)
    root = Path(directory)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    keys = {
        name: {role: secrets.token_urlsafe(32) for role in ("viewer", "editor")}
        for name in names
    }
    manifest = {
        name: {role: digest(token) for role, token in pair.items()}
        for name, pair in keys.items()
    }
    (root / "access.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return keys


@dataclass(frozen=True)
class Workspace:
    name: str
    role: str
    demo: Sandbox


class Access:
    def __init__(self, path, *, queued=False, directory=None, key=None):
        self.entries = {}
        self.local = None
        if directory is not None:
            if queued or key is not None:
                raise ValueError(
                    "Use a workspace directory separately from --queued and AEGIS_ACCESS_KEY"
                )
            root = Path(directory).resolve(strict=True)
            data = json.loads((root / "access.json").read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Invalid workspace manifest")
            validate_names(list(data))
            for name, pair in data.items():
                if not isinstance(pair, dict) or set(pair) != {"viewer", "editor"}:
                    raise ValueError(
                        "Each workspace requires both viewer and editor digests"
                    )
                db = root / f"{name}.sqlite3"
                if db.is_symlink() or (db.exists() and db.stat().st_nlink != 1):
                    raise ValueError("Use dedicated workspace database files")
                demo = Sandbox(db)
                for role, hashed in pair.items():
                    if (
                        not isinstance(hashed, str)
                        or not re.fullmatch("[a-f0-9]{64}", hashed)
                        or hashed in self.entries
                    ):
                        raise ValueError("Invalid or duplicate key digest")
                    self.entries[hashed] = Workspace(name, role, demo)
        else:
            if key is not None and not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", key):
                raise ValueError(
                    "AEGIS_ACCESS_KEY must contain 32 to 128 URL-safe characters"
                )
            workspace = Workspace("Workspace", "editor", Sandbox(path, queued=queued))
            if key is None:
                self.local = workspace
            else:
                self.entries[digest(key)] = workspace

    def resolve(self, request: Request):
        if self.local:
            return self.local
        headers = request.headers.getlist("authorization")
        scheme, _, token = (
            headers[0].partition(" ") if len(headers) == 1 else ("", "", "")
        )
        if scheme.lower() == "bearer" and token:
            hashed = digest(token)
            for expected, workspace in self.entries.items():
                if hmac.compare_digest(expected, hashed):
                    if (
                        request.method not in ("GET", "HEAD")
                        and workspace.role != "editor"
                    ):
                        raise HTTPException(403, "Editor access required")
                    return workspace
        raise HTTPException(
            401, "Workspace key required", headers={"WWW-Authenticate": "Bearer"}
        )

    def databases(self):
        if self.local:
            return [self.local.demo]
        return list({entry.demo for entry in self.entries.values()})


def rotate(directory, name, role):
    """Replace one credential in an offline manifest with an atomic rename."""
    validate_names([name])
    path = Path(directory) / "access.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if role not in ("editor", "viewer") or name not in data:
        raise ValueError("Unknown workspace or role")
    token = secrets.token_urlsafe(32)
    data[name][role] = digest(token)
    temporary = path.with_name("access." + secrets.token_hex(8) + ".tmp")
    with temporary.open("x", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    temporary.replace(path)
    return token
