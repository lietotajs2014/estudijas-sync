"""Kopēšana uz Google Drive sinhronizēto mapi (bez API — to augšupielādē Google Drive for desktop)."""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

from .config import Config, State

log = logging.getLogger(__name__)
DIGEST_FILES = ("UZDEVUMI.md", "JAUNUMI.md", "termini.ics")


def file_category(rel: str) -> str:
    parts = rel.split("/")
    if len(parts) > 3 and parts[1] == "_Citām grupām":
        return parts[2]
    return parts[1] if len(parts) > 2 else ""


def _needs_copy(src: Path, dst: Path) -> bool:
    if not dst.exists():
        return True
    s, d = src.stat(), dst.stat()
    return s.st_size != d.st_size or s.st_mtime > d.st_mtime + 2


def mirror(cfg: Config, state: State) -> list[str]:
    """Atgriež nokopēto failu sarakstu (relatīvie ceļi)."""
    if not (cfg.drive_enabled and cfg.drive_folder):
        return []
    dst_root = Path(cfg.drive_folder)
    if not dst_root.parent.exists():
        raise FileNotFoundError(f"Drive mape nav atrasta: {dst_root.parent} (vai Drive for desktop ir palaists?)")
    out = cfg.output_dir
    cats = {c.casefold() for c in cfg.drive_categories}
    copied: list[str] = []
    for entry in state.files.values():
        rel = entry.get("path")
        if not rel:
            continue
        if cats and file_category(rel).casefold() not in cats:
            continue
        src, dst = out / rel, dst_root / rel
        if src.exists() and _needs_copy(src, dst):
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(rel)
    if cfg.drive_include_digest:
        for name in DIGEST_FILES:
            src = out / name
            if src.exists() and _needs_copy(src, dst_root / name):
                dst_root.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst_root / name)
    return copied

