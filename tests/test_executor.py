from pathlib import Path

import pytest

import video_batch_renamer.executor as executor_module
from video_batch_renamer.executor import BatchExecutionError, BatchExecutor, check_temporary_paths
from video_batch_renamer.models import BatchPlan, FileMapping, NamingSettings, OperationMode
from video_batch_renamer.storage import HistoryStore, TransactionJournal


def blank_settings() -> NamingSettings:
    return NamingSettings("260803", "YJY", "大咖", "测试", "UE", "原创", "需求A")


def make_executor(tmp_path: Path) -> BatchExecutor:
    state = tmp_path / "state"
    return BatchExecutor(HistoryStore(state), TransactionJournal(state))


def test_rename_swap_and_undo(tmp_path: Path) -> None:
    first = tmp_path / "A.mp4"
    second = tmp_path / "B.mp4"
    first.write_text("A", encoding="utf-8")
    second.write_text("B", encoding="utf-8")
    plan = BatchPlan(
        mode=OperationMode.RENAME,
        settings=blank_settings(),
        mappings=[FileMapping(first, second), FileMapping(second, first)],
    )
    executor = make_executor(tmp_path)
    executor.execute(plan)
    assert first.read_text(encoding="utf-8") == "B"
    assert second.read_text(encoding="utf-8") == "A"
    executor.undo_last_rename()
    assert first.read_text(encoding="utf-8") == "A"
    assert second.read_text(encoding="utf-8") == "B"


def test_rename_failure_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "source.mp4"
    source.write_text("source", encoding="utf-8")
    target = tmp_path / "failure.mp4"
    plan = BatchPlan(OperationMode.RENAME, blank_settings(), [FileMapping(source, target)])
    original_move = executor_module._move_no_overwrite

    def fail_final_move(current: Path, destination: Path) -> None:
        if destination == target:
            raise OSError("injected failure")
        original_move(current, destination)

    monkeypatch.setattr(executor_module, "_move_no_overwrite", fail_final_move)
    executor = make_executor(tmp_path)
    with pytest.raises(BatchExecutionError, match="回滚"):
        executor.execute(plan)
    assert source.read_text(encoding="utf-8") == "source"
    assert not target.exists()
    assert not list(tmp_path.glob(".__vbr_tmp_*"))


def test_copy_transaction_preserves_source(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    source.write_text("content", encoding="utf-8")
    output = tmp_path / "out"
    output.mkdir()
    target = output / "renamed.mp4"
    plan = BatchPlan(OperationMode.COPY, blank_settings(), [FileMapping(source, target)])
    executor = make_executor(tmp_path)
    entry = executor.execute(plan)
    assert entry.mode == OperationMode.COPY.value
    assert source.read_text(encoding="utf-8") == "content"
    assert target.read_text(encoding="utf-8") == "content"


def test_recover_pending_restores_temporary_rename(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    source.write_text("content", encoding="utf-8")
    journal = TransactionJournal(tmp_path / "state")
    temporary = tmp_path / ".__vbr_tmp_aaaaaaaa_0.mp4"
    journal.write(
        {
            "batch_id": "a" * 32,
            "mode": "rename",
            "operations": [
                {"source": str(source), "temporary": str(temporary), "target": str(tmp_path / "target.mp4"), "state": "temporary"}
            ],
        }
    )
    source.rename(temporary)  # 模拟崩溃时文件停在临时名
    executor = make_executor(tmp_path)
    assert executor.recover_pending() is not None
    assert source.read_text(encoding="utf-8") == "content"
    assert not temporary.exists()
    assert journal.read() is None


def test_recover_pending_cleans_copy_temporary(tmp_path: Path) -> None:
    temporary = tmp_path / ".__vbr_copy_bbbbbbbb_0.mp4"
    temporary.write_text("content", encoding="utf-8")
    journal = TransactionJournal(tmp_path / "state")
    journal.write(
        {
            "batch_id": "b" * 32,
            "mode": "copy",
            "operations": [
                {
                    "source": str(tmp_path / "source.mp4"),
                    "temporary": str(temporary),
                    "target": str(tmp_path / "target.mp4"),
                    "size": 7,
                    "state": "temporary",
                }
            ],
        }
    )
    executor = make_executor(tmp_path)
    assert executor.recover_pending() is not None
    assert not temporary.exists()
    assert journal.read() is None


def test_recover_pending_unknown_mode_keeps_journal(tmp_path: Path) -> None:
    journal = TransactionJournal(tmp_path / "state")
    journal.write({"batch_id": "c" * 32, "mode": "bogus", "operations": []})
    executor = make_executor(tmp_path)
    message = executor.recover_pending()
    assert message is not None and "无法识别" in message
    assert journal.read() is not None


def test_recover_pending_does_not_roll_back_completed_journal(tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    target = tmp_path / "target.mp4"
    target.write_text("content", encoding="utf-8")  # 改名已完成，文件已在目标名
    journal = TransactionJournal(tmp_path / "state")
    journal.write(
        {
            "batch_id": "d" * 32,
            "mode": "rename",
            "operations": [
                {"source": str(source), "temporary": str(tmp_path / ".__vbr_tmp_dddddddd_0.mp4"), "target": str(target), "state": "final"}
            ],
        }
    )
    executor = make_executor(tmp_path)
    assert executor.recover_pending() is None
    assert target.exists()
    assert not source.exists()
    assert journal.read() is None


def test_check_temporary_paths_rejects_overlong_path() -> None:
    operations = [{"temporary": "x" * 300}]
    with pytest.raises(BatchExecutionError, match="临时文件路径过长"):
        check_temporary_paths(operations)
    check_temporary_paths([{"temporary": str(Path.cwd() / ".__vbr_tmp_short_0.mp4")}])

