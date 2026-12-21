"""Named processing profiles (host/profiles/<name>.json).

A profile is a full set of detector parameters (detector.Params) used to turn raw samples
into results. While a profile is being tuned it is unlocked and can be edited. Once it is
locked (`latency.py profile lock NAME`), the file stores a SHA-256 of its parameters and
load() refuses it if anything changed, so every result made with that profile name was
made with the same parameters. To change a locked profile, copy it under a new name.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from detector import Params

PROFILE_DIR = Path(__file__).resolve().parent / "profiles"


class ProfileError(Exception):
    pass


@dataclass
class Profile:
    name: str
    params: Params
    locked: bool
    note: str = ""


def params_hash(p: Params) -> str:
    canonical = json.dumps(asdict(p), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _path(name: str, directory: Path) -> Path:
    if not name or any(c in name for c in "/\\.") or name.startswith("-"):
        raise ProfileError(f"bad profile name {name!r}")
    return directory / f"{name}.json"


def load(name: str, directory: Path = PROFILE_DIR) -> Profile:
    path = _path(name, directory)
    if not path.exists():
        have = ", ".join(list_names(directory)) or "none"
        raise ProfileError(f"no profile {name!r} in {directory} (have: {have})")
    data = json.loads(path.read_text(encoding="utf-8"))
    raw = data.get("params", {})
    unknown = set(raw) - set(Params.names())
    if unknown:
        raise ProfileError(f"profile {name}: unknown parameters {sorted(unknown)}")
    locked = bool(data.get("locked", False))
    if locked:
        missing = set(Params.names()) - set(raw)
        if missing:
            raise ProfileError(f"locked profile {name} must list every parameter; missing {sorted(missing)}")
    params = Params.from_dict(raw)
    if locked and params_hash(params) != data.get("sha256"):
        raise ProfileError(f"locked profile {name} was edited (hash mismatch). "
                           f"Restore it, or save the new parameters under a new name.")
    return Profile(name, params, locked, data.get("note", ""))


def save(profile: Profile, directory: Path = PROFILE_DIR) -> Path:
    path = _path(profile.name, directory)
    data = {"note": profile.note, "locked": profile.locked, "params": asdict(profile.params)}
    if profile.locked:
        data["sha256"] = params_hash(profile.params)
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def lock(name: str, directory: Path = PROFILE_DIR) -> Profile:
    prof = load(name, directory)
    if prof.locked:
        raise ProfileError(f"profile {name} is already locked")
    # Write every parameter explicitly, so a later change to the defaults can't alter it.
    prof.locked = True
    save(prof, directory)
    return prof


def list_names(directory: Path = PROFILE_DIR) -> list[str]:
    return sorted(p.stem for p in directory.glob("*.json")) if directory.exists() else []
