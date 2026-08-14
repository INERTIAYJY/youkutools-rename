from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Callable

from .models import BatchPlan, FileMapping, OperationMode
from .planner import path_key, required_bytes
from .storage import HistoryEntry, HistoryStore, TransactionJournal


ProgressCallback = Callable[[int, int], None]


class BatchExecutionError(RuntimeError):
    pass


def _move_no_overwrite(source: Path, target: Path) -> None:
    if target.exists():
        raise FileExistsError(f"目标已存在，禁止覆盖：{target}")
    os.rename(source, target)


def _temporary_name(batch_id: str, index: int, suffix: str, *, copy: bool = False) -> str:
    """Short deterministic temporary name; the full batch id is only persisted in the journal."""
    kind = "copy" if copy else "tmp"
    return f".__vbr_{kind}_{batch_id[:8]}_{index}{suffix}"


def check_temporary_paths(operations: list[dict[str, Any]]) -> None:
    """Reject transactions whose temporary path would exceed Windows limits before any move."""
    for operation in operations:
        temporary = Path(operation["temporary"])
        if len(temporary.name) > 255 or len(str(temporary)) > 255:
            raise BatchExecutionError(f"临时文件路径过长，无法安全执行：{temporary}")


class BatchExecutor:
    def __init__(
        self,
        history: HistoryStore | None = None,
        journal: TransactionJournal | None = None,
    ) -> None:
        self.history = history or HistoryStore()
        self.journal = journal or TransactionJournal()

    def execute(self, plan: BatchPlan, progress: ProgressCallback | None = None) -> HistoryEntry:
        if not plan.is_executable:
            raise BatchExecutionError("当前没有可执行的有效文件")
        if plan.mode is OperationMode.RENAME:
            self._verify_rename_mappings(plan.mappings)
            entry = self._rename_transaction(plan.mappings, progress, journal_mode="rename")
        else:
            self._verify_copy_mappings(plan.mappings)
            entry = self._copy_transaction(plan.mappings, progress)
        self.history.add(entry)
        return entry

    def undo_last_rename(self, progress: ProgressCallback | None = None) -> HistoryEntry:
        entry = self.history.last_undoable_rename()
        if entry is None:
            raise BatchExecutionError("没有可撤销的原地改名批次")
        reverse = [FileMapping(Path(raw["target"]), Path(raw["source"])) for raw in entry.mappings]
        self._verify_rename_mappings(reverse)
        self._rename_transaction(reverse, progress, journal_mode="undo")
        self.history.mark_undone(entry.batch_id)
        return entry

    def recover_pending(self) -> str | None:
        journal = self.journal.read()
        if not journal:
            return None
        operations = journal.get("operations", [])
        mode = journal.get("mode")
        if mode not in {"rename", "undo", "copy"}:
            return "发现无法识别的事务日志，未做任何处理；请人工检查后删除 pending_transaction.json"
        if operations and all(
            isinstance(operation, dict) and operation.get("state") == "final" for operation in operations
        ):
            # 所有操作都已到达 final 状态，事务实际已完成（可能崩溃于清理日志之前），
            # 此时回滚会撤销一次成功的改名/复制，因此直接清理日志。
            self.journal.clear()
            return None
        failures: list[str] = []
        for operation in reversed(operations):
            if not isinstance(operation, dict):
                failures.append("事务日志中包含无法识别的记录")
                continue
            try:
                source = Path(operation["source"])
                temporary = Path(operation["temporary"])
                target = Path(operation["target"])
            except (KeyError, TypeError) as exc:
                failures.append(f"事务日志记录缺少字段：{exc}")
                continue
            state = operation.get("state", "source")
            try:
                if mode in {"rename", "undo"}:
                    current = target if state == "final" else temporary if state == "temporary" else None
                    if current and current.exists() and not source.exists():
                        _move_no_overwrite(current, source)
                elif mode == "copy":
                    if state == "temporary" and temporary.exists():
                        temporary.unlink()
                    elif state == "final" and target.exists():
                        try:
                            size_matches = target.stat().st_size == int(operation["size"])
                        except (KeyError, TypeError, ValueError):
                            size_matches = False
                        if size_matches:
                            target.unlink()
            except OSError as exc:
                failures.append(str(exc))
        if failures:
            try:
                self.journal.write(journal)
            except OSError:
                pass
            return "发现未完成事务，但以下文件无法自动恢复：" + "；".join(failures)
        self.journal.clear()
        return "已自动恢复上次未完成的文件操作。"

    def _write_journal(self, journal: dict[str, Any]) -> None:
        """Persist the journal; a failure here must not trigger a stale-journal rollback."""
        try:
            self.journal.write(journal)
        except OSError as exc:
            raise BatchExecutionError(
                f"事务日志写入失败：{exc}；文件可能处于中间状态，请检查目录中的 .__vbr_* 临时文件"
            ) from exc

    def _clear_journal(self) -> None:
        # 清理失败时残留日志中的操作全部为 final 状态，下次启动会被安全清理，不会回滚。
        try:
            self.journal.clear()
        except OSError:
            pass

    def _verify_rename_mappings(self, mappings: list[FileMapping]) -> None:
        if not mappings:
            raise BatchExecutionError("没有需要改名的文件")
        source_keys = {path_key(mapping.source) for mapping in mappings}
        target_keys: set[str] = set()
        for mapping in mappings:
            if not mapping.source.is_file():
                raise BatchExecutionError(f"源文件不存在：{mapping.source}")
            target_key = path_key(mapping.target)
            if target_key in target_keys:
                raise BatchExecutionError("执行前发现重复目标名称")
            target_keys.add(target_key)
            if mapping.target.exists() and target_key not in source_keys:
                raise BatchExecutionError(f"目标文件已存在：{mapping.target}")

    def _verify_copy_mappings(self, mappings: list[FileMapping]) -> None:
        if not mappings:
            raise BatchExecutionError("没有需要复制的文件")
        target_keys: set[str] = set()
        for mapping in mappings:
            if not mapping.source.is_file():
                raise BatchExecutionError(f"源文件不存在：{mapping.source}")
            if not mapping.target.parent.is_dir():
                raise BatchExecutionError(f"输出目录不存在：{mapping.target.parent}")
            target_key = path_key(mapping.target)
            if target_key in target_keys or mapping.target.exists():
                raise BatchExecutionError(f"目标名称冲突：{mapping.target.name}")
            target_keys.add(target_key)
        if shutil.disk_usage(mappings[0].target.parent).free < required_bytes(mappings):
            raise BatchExecutionError("输出目录可用磁盘空间不足")

    def _rename_transaction(
        self,
        mappings: list[FileMapping],
        progress: ProgressCallback | None,
        journal_mode: str,
    ) -> HistoryEntry:
        batch_id = uuid.uuid4().hex
        operations = [
            {
                "source": str(mapping.source),
                "temporary": str(mapping.source.parent / _temporary_name(batch_id, index, mapping.source.suffix)),
                "target": str(mapping.target),
                "state": "source",
            }
            for index, mapping in enumerate(mappings)
        ]
        journal = {"batch_id": batch_id, "mode": journal_mode, "operations": operations}
        check_temporary_paths(operations)
        self._write_journal(journal)
        completed = 0
        total = len(operations) * 2
        try:
            for operation in operations:
                _move_no_overwrite(Path(operation["source"]), Path(operation["temporary"]))
                operation["state"] = "temporary"
                self._write_journal(journal)
                completed += 1
                if progress:
                    progress(completed, total)
            for operation in operations:
                _move_no_overwrite(Path(operation["temporary"]), Path(operation["target"]))
                operation["state"] = "final"
                self._write_journal(journal)
                completed += 1
                if progress:
                    progress(completed, total)
        except OSError as exc:
            recovery = self.recover_pending()
            raise BatchExecutionError(f"文件操作失败，已尝试回滚：{exc}" + (f"（{recovery}）" if recovery else "")) from exc
        self._clear_journal()
        return HistoryEntry.from_mappings(batch_id, OperationMode.RENAME, mappings)

    def _copy_transaction(self, mappings: list[FileMapping], progress: ProgressCallback | None) -> HistoryEntry:
        batch_id = uuid.uuid4().hex
        operations = [
            {
                "source": str(mapping.source),
                "temporary": str(mapping.target.parent / _temporary_name(batch_id, index, mapping.source.suffix, copy=True)),
                "target": str(mapping.target),
                "size": mapping.source.stat().st_size,
                "state": "source",
            }
            for index, mapping in enumerate(mappings)
        ]
        journal = {"batch_id": batch_id, "mode": "copy", "operations": operations}
        check_temporary_paths(operations)
        self._write_journal(journal)
        completed = 0
        total = len(operations) * 2
        try:
            for operation in operations:
                shutil.copy2(operation["source"], operation["temporary"])
                operation["state"] = "temporary"
                self._write_journal(journal)
                completed += 1
                if progress:
                    progress(completed, total)
            for operation in operations:
                _move_no_overwrite(Path(operation["temporary"]), Path(operation["target"]))
                operation["state"] = "final"
                self._write_journal(journal)
                completed += 1
                if progress:
                    progress(completed, total)
        except OSError as exc:
            recovery = self.recover_pending()
            raise BatchExecutionError(f"复制失败，已尝试清理本批结果：{exc}" + (f"（{recovery}）" if recovery else "")) from exc
        self._clear_journal()
        return HistoryEntry.from_mappings(batch_id, OperationMode.COPY, mappings)

