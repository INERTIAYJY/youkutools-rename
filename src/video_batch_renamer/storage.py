from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import FileMapping, OperationMode


DEFAULT_PROJECTS = ["大咖", "乐乐", "鱼乐"]


def application_data_directory() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local"))
    path = base / "VideoBatchRenamer"
    try:
        path.mkdir(parents=True, exist_ok=True)
        return path
    except OSError:
        # A portable app can be launched from a restricted/sandboxed account.
        # Fall back to its working directory instead of failing before the UI opens.
        fallback = Path.cwd() / ".video_batch_renamer_data"
        try:
            fallback.mkdir(parents=True, exist_ok=True)
            return fallback
        except OSError:
            # 工作目录同样不可写时直接使用当前目录，避免启动即崩溃。
            return Path.cwd()


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _read_json(path: Path, fallback: Any) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return fallback


class SettingsStore:
    def __init__(self, directory: Path | None = None) -> None:
        self.path = (directory or application_data_directory()) / "settings.json"

    def load(self) -> dict[str, Any]:
        defaults = {
            "author": "YJY",
            "project": "大咖",
            "projects": DEFAULT_PROJECTS.copy(),
            "theme": "测试",
            "creative_type": "UE",
            "originality": "",
            "requirement_name": "",
            "mode": OperationMode.RENAME.value,
        }
        saved = _read_json(self.path, {})
        if not isinstance(saved, dict):
            return defaults
        defaults.update({key: value for key, value in saved.items() if key in defaults})
        if not isinstance(defaults["projects"], list) or not defaults["projects"]:
            defaults["projects"] = DEFAULT_PROJECTS.copy()
        return defaults

    def save(self, values: dict[str, Any]) -> None:
        payload = self.load()
        payload.update(values)
        # "projects" 是历史遗留字段，UI 固定三个项目，不写入以避免死数据。
        payload.pop("projects", None)
        _atomic_write_json(self.path, payload)


@dataclass(slots=True)
class HistoryEntry:
    batch_id: str
    created_at: str
    mode: str
    mappings: list[dict[str, str]]
    undone: bool = False

    @classmethod
    def from_mappings(cls, batch_id: str, mode: OperationMode, mappings: list[FileMapping]) -> "HistoryEntry":
        return cls(
            batch_id=batch_id,
            created_at=datetime.now().isoformat(timespec="seconds"),
            mode=mode.value,
            mappings=[{"source": str(mapping.source), "target": str(mapping.target)} for mapping in mappings],
        )


class HistoryStore:
    def __init__(self, directory: Path | None = None) -> None:
        self.path = (directory or application_data_directory()) / "history.json"

    def list_entries(self) -> list[HistoryEntry]:
        data = _read_json(self.path, [])
        if not isinstance(data, list):
            return []
        entries: list[HistoryEntry] = []
        for raw in data:
            try:
                entries.append(HistoryEntry(**raw))
            except (TypeError, ValueError):
                continue
        return entries

    def _save_entries(self, entries: list[HistoryEntry]) -> None:
        _atomic_write_json(self.path, [asdict(entry) for entry in entries[:20]])

    def add(self, entry: HistoryEntry) -> None:
        entries = self.list_entries()
        entries.insert(0, entry)
        self._save_entries(entries)

    def last_undoable_rename(self) -> HistoryEntry | None:
        return next(
            (entry for entry in self.list_entries() if entry.mode == OperationMode.RENAME.value and not entry.undone),
            None,
        )

    def mark_undone(self, batch_id: str) -> None:
        entries = self.list_entries()
        for entry in entries:
            if entry.batch_id == batch_id:
                entry.undone = True
                break
        self._save_entries(entries)


class TransactionJournal:
    """Durable enough to recover a partially completed rename after an app crash."""

    def __init__(self, directory: Path | None = None) -> None:
        self.path = (directory or application_data_directory()) / "pending_transaction.json"

    def read(self) -> dict[str, Any] | None:
        payload = _read_json(self.path, None)
        return payload if isinstance(payload, dict) else None

    def write(self, payload: dict[str, Any]) -> None:
        _atomic_write_json(self.path, payload)

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
