import json
from pathlib import Path

from video_batch_renamer.models import FileMapping, OperationMode
from video_batch_renamer.storage import HistoryEntry, HistoryStore, SettingsStore, TransactionJournal


def test_settings_round_trip_and_corrupt_fallback(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    defaults = store.load()
    assert defaults["author"] == "YJY"
    store.save({"author": "张三", "theme": "新主题"})
    loaded = store.load()
    assert loaded["author"] == "张三"
    assert loaded["theme"] == "新主题"
    store.path.write_text("{invalid json", encoding="utf-8")
    assert store.load()["author"] == "YJY"


def test_projects_legacy_field_is_not_persisted(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path)
    store.save({"author": "A"})
    payload = json.loads(store.path.read_text(encoding="utf-8"))
    assert "projects" not in payload
    # 读取兼容：旧文件里的 projects 仍会被接受
    store.path.write_text(json.dumps({"author": "B", "projects": ["X"]}, ensure_ascii=False), encoding="utf-8")
    assert store.load()["author"] == "B"


def test_history_caps_at_twenty_and_tracks_undo(tmp_path: Path) -> None:
    store = HistoryStore(tmp_path)
    for index in range(25):
        entry = HistoryEntry.from_mappings(
            f"batch{index}",
            OperationMode.RENAME,
            [FileMapping(Path(f"src{index}.mp4"), Path(f"dst{index}.mp4"))],
        )
        store.add(entry)
    entries = store.list_entries()
    assert len(entries) == 20
    assert entries[0].batch_id == "batch24"
    assert store.last_undoable_rename().batch_id == "batch24"
    store.mark_undone("batch24")
    assert store.last_undoable_rename().batch_id == "batch23"


def test_corrupt_history_returns_empty(tmp_path: Path) -> None:
    store = HistoryStore(tmp_path)
    store.path.write_text("{bad", encoding="utf-8")
    assert store.list_entries() == []


def test_journal_write_read_clear(tmp_path: Path) -> None:
    journal = TransactionJournal(tmp_path)
    journal.clear()  # 不存在的日志清理不应抛异常
    payload = {"mode": "rename", "operations": []}
    journal.write(payload)
    assert journal.read() == payload
    journal.clear()
    assert journal.read() is None
