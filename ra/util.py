"""Paths, config, and YAML/JSON IO shared by every ra module."""
from __future__ import annotations

import datetime as _dt
import json
import re
from io import StringIO
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parent.parent
BANK = ROOT / "bank"
APPS = ROOT / "applications"
TEMPLATES = ROOT / "templates"
CONFIG_PATH = ROOT / "config.yaml"
LOCAL_CONFIG_PATH = ROOT / "config.local.yaml"     # this person's own settings; never committed

_yaml_rt = YAML()            # round-trip: preserves comments/order when we write bank files back
_yaml_rt.preserve_quotes = True
_yaml_rt.width = 4096
_yaml_rt.indent(mapping=2, sequence=4, offset=2)


def load_yaml(path: Path) -> Any:
    with open(path, encoding="utf-8") as f:
        return _yaml_rt.load(f)


def dump_yaml(data: Any, path: Path) -> None:
    buf = StringIO()
    _yaml_rt.dump(data, buf)
    path.write_text(buf.getvalue(), encoding="utf-8")


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def dump_json(data: Any, path: Path) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _plain(obj):
    if hasattr(obj, "items"):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def _overlay(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _overlay(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


_config_cache: dict = {}


def config() -> dict:
    """config.yaml with this person's config.local.yaml laid over it. Re-read only when a file changes, because
    this is called very often. Treat the result as read-only."""
    paths = [p for p in (CONFIG_PATH, LOCAL_CONFIG_PATH) if p.exists()]
    stamp = tuple((str(p), p.stat().st_mtime_ns) for p in paths)
    if _config_cache.get("stamp") != stamp:
        data: dict = {}
        for p in paths:
            data = _overlay(data, _plain(load_yaml(p)) or {})
        _config_cache.update(stamp=stamp, data=data)
    return dict(_config_cache["data"])


def save_local_config(changes: dict) -> None:
    """Merge `changes` into config.local.yaml (the Settings page writes here; config.yaml stays as shipped)."""
    cur = _plain(load_yaml(LOCAL_CONFIG_PATH)) if LOCAL_CONFIG_PATH.exists() else {}
    dump_yaml(_overlay(cur or {}, changes), LOCAL_CONFIG_PATH)


def today() -> str:
    return _dt.date.today().isoformat()


def slug(text: str, max_len: int = 60) -> str:
    """File-system-safe name. Long names are cut at a word boundary, never mid-word."""
    s = re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")
    if len(s) > max_len:
        cut = s[:max_len + 1]
        s = cut[:cut.rindex("_")] if "_" in cut[max_len // 2:] else s[:max_len]
    return s.rstrip("_") or "Untitled"


def app_dir(path_like: str | Path) -> Path:
    """Accept an absolute path, a path relative to ROOT, or 'Company/Role' relative to applications/."""
    p = Path(path_like)
    for cand in (p, ROOT / p, APPS / p):
        if cand.is_dir():
            return cand.resolve()
    raise SystemExit(f"application folder not found: {path_like}")


def rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return Path(p).as_posix()
