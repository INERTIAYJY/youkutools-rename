from __future__ import annotations

import os
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from .executor import BatchExecutionError, BatchExecutor
from .metadata import MetadataError, MetadataReader
from .models import MetadataState, NamingSettings, OperationMode, ProbeResult, VideoItem
from .naming import source_to_item_name
from .planner import BatchPlanner, path_key
from .storage import HistoryStore, SettingsStore


VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".mkv", ".avi", ".wmv", ".m4v", ".webm", ".mts", ".m2ts", ".ts"})


class _ProbeTaskSignals(QtCore.QObject):
    result = QtCore.Signal(int, int, object, str)  # generation, index, probe, error
    done = QtCore.Signal(int)  # generation


class _ProbeTask(QtCore.QRunnable):
    def __init__(
        self,
        index: int,
        source: Path,
        reader: MetadataReader,
        generation: int,
        signals: _ProbeTaskSignals,
    ) -> None:
        super().__init__()
        self.index = index
        self.source = source
        self.reader = reader
        self.generation = generation
        self.signals = signals

    def run(self) -> None:
        try:
            probe = self.reader.probe(self.source)
            self.signals.result.emit(self.generation, self.index, probe, "")
        except MetadataError as exc:
            self.signals.result.emit(self.generation, self.index, None, str(exc))
        except Exception as exc:  # pragma: no cover - worker-thread guard: exceptions must never escape QRunnable
            self.signals.result.emit(self.generation, self.index, None, f"读取元数据失败：{exc}")
        finally:
            self.signals.done.emit(self.generation)


class ScanController(QtCore.QObject):
    result = QtCore.Signal(int, int, object, str)
    progress = QtCore.Signal(int, int)
    finished = QtCore.Signal(bool)

    def __init__(self, reader: MetadataReader, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self.reader = reader
        self.pool = QtCore.QThreadPool(self)
        self.pool.setMaxThreadCount(4)
        self._signals = _ProbeTaskSignals()
        self._signals.result.connect(self.result)
        self._signals.done.connect(self._task_done)
        self._generation = 0
        self._completed = 0
        self._total = 0

    def start(self, sources: list[tuple[int, Path]]) -> None:
        # 每次 start 递增代号，旧代任务的 result/done 信号会被忽略，
        # 避免扫描中再次添加文件时进度与完成状态被过期任务污染。
        self._generation += 1
        generation = self._generation
        self._completed = 0
        self._total = len(sources)
        if not sources:
            self.finished.emit(False)
            return
        for index, source in sources:
            self.pool.start(_ProbeTask(index, source, self.reader, generation, self._signals))

    def cancel(self) -> None:
        self._generation += 1
        self.finished.emit(True)

    def is_current(self, generation: int) -> bool:
        return generation == self._generation

    @QtCore.Slot(int)
    def _task_done(self, generation: int) -> None:
        if generation != self._generation:
            return
        self._completed += 1
        self.progress.emit(self._completed, self._total)
        if self._completed >= self._total:
            self.finished.emit(False)


class OperationWorker(QtCore.QThread):
    progress = QtCore.Signal(int, int)
    completed = QtCore.Signal(object)
    failed = QtCore.Signal(str)

    def __init__(self, executor: BatchExecutor, action: str, plan=None, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self.executor = executor
        self.action = action
        self.plan = plan

    def run(self) -> None:
        try:
            callback = lambda current, total: self.progress.emit(current, total)
            if self.action == "execute":
                result = self.executor.execute(self.plan, callback)
            else:
                result = self.executor.undo_last_rename(callback)
            self.completed.emit(result)
        except BatchExecutionError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # pragma: no cover - final UI guard for external file-system failures
            self.failed.emit(f"发生未预期错误：{exc}")


class HistoryDialog(QtWidgets.QDialog):
    def __init__(self, history: HistoryStore, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("最近操作记录")
        self.resize(720, 360)
        table = QtWidgets.QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["时间", "操作", "文件数", "状态"])
        table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        for entry in history.list_entries():
            row = table.rowCount()
            table.insertRow(row)
            operation = "原地改名" if entry.mode == OperationMode.RENAME.value else "复制并改名"
            status = "已撤销" if entry.undone else "已完成"
            values = [entry.created_at.replace("T", " "), operation, str(len(entry.mappings)), status]
            for column, value in enumerate(values):
                table.setItem(row, column, QtWidgets.QTableWidgetItem(value))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(table)
        layout.addWidget(buttons)


class MainWindow(QtWidgets.QMainWindow):
    HEADERS = ["选择", "原文件", "视频名称", "分辨率", "旋转", "横/竖", "目标文件名", "状态"]

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("批量视频命名工具")
        self.resize(1280, 820)
        self.setAcceptDrops(True)
        self.settings_store = SettingsStore()
        self.history_store = HistoryStore()
        self.executor = BatchExecutor(self.history_store)
        self.planner = BatchPlanner()
        self.reader = MetadataReader()
        self.scanner = ScanController(self.reader, self)
        self.scanner.result.connect(self._on_probe_result)
        self.scanner.progress.connect(self._on_scan_progress)
        self.scanner.finished.connect(self._on_scan_finished)
        self.items: list[VideoItem] = []
        self.current_plan = None
        self._populating_table = False
        self._operation_worker: OperationWorker | None = None
        self._scan_replan_timer = QtCore.QTimer(self)
        self._scan_replan_timer.setSingleShot(True)
        self._scan_replan_timer.timeout.connect(self.replan)
        self._build_ui()
        QtCore.QTimer.singleShot(0, self._recover_pending_transaction)

    def _build_ui(self) -> None:
        saved = self.settings_store.load()
        root = QtWidgets.QWidget()
        root_layout = QtWidgets.QVBoxLayout(root)
        root_layout.setContentsMargins(18, 16, 18, 16)
        root_layout.setSpacing(12)

        field_group = QtWidgets.QGroupBox("命名字段 · 所有字段用 - 连接")
        grid = QtWidgets.QGridLayout(field_group)
        self.date_edit = QtWidgets.QDateEdit(QtCore.QDate.currentDate())
        self.date_edit.setDisplayFormat("yyMMdd")
        self.date_edit.setCalendarPopup(True)
        self.author_edit = QtWidgets.QLineEdit(str(saved["author"]))
        self.project_buttons: list[QtWidgets.QRadioButton] = []
        project_widget = QtWidgets.QWidget()
        project_layout = QtWidgets.QHBoxLayout(project_widget)
        project_layout.setContentsMargins(0, 0, 0, 0)
        project_layout.setSpacing(16)
        saved_project = str(saved.get("project", "大咖"))
        if saved_project not in {"大咖", "鱼乐", "乐乐"}:
            saved_project = "大咖"
        for project in ("大咖", "鱼乐", "乐乐"):
            button = QtWidgets.QRadioButton(project)
            button.setProperty("choice", project)
            button.setChecked(saved_project == project)
            self.project_buttons.append(button)
            project_layout.addWidget(button)
        project_layout.addStretch()
        self.theme_edit = QtWidgets.QLineEdit(str(saved["theme"]))
        self.creative_edit = QtWidgets.QLineEdit(str(saved["creative_type"]))
        self.originality_buttons: list[QtWidgets.QRadioButton] = []
        originality_widget = QtWidgets.QWidget()
        originality_layout = QtWidgets.QHBoxLayout(originality_widget)
        originality_layout.setContentsMargins(0, 0, 0, 0)
        originality_layout.setSpacing(16)
        for originality in ("原创", "迭代"):
            button = QtWidgets.QRadioButton(originality)
            button.setProperty("choice", originality)
            button.setChecked(str(saved.get("originality", "")) == originality)
            self.originality_buttons.append(button)
            originality_layout.addWidget(button)
        originality_layout.addStretch()
        self.requirement_edit = QtWidgets.QLineEdit(str(saved["requirement_name"]))
        fields = [
            ("日期", self.date_edit),
            ("作者", self.author_edit),
            ("项目", project_widget),
            ("主题", self.theme_edit),
            ("创意类型", self.creative_edit),
            ("原创 / 迭代", originality_widget),
            ("需求库名称", self.requirement_edit),
        ]
        for index, (label, widget) in enumerate(fields):
            row, column = divmod(index, 4)
            grid.addWidget(QtWidgets.QLabel(label), row * 2, column)
            grid.addWidget(widget, row * 2 + 1, column)
        root_layout.addWidget(field_group)

        control_layout = QtWidgets.QHBoxLayout()
        self.rename_radio = QtWidgets.QRadioButton("原地改名（可撤销）")
        self.copy_radio = QtWidgets.QRadioButton("复制并改名")
        self.rename_radio.setChecked(saved.get("mode") != OperationMode.COPY.value)
        self.copy_radio.setChecked(saved.get("mode") == OperationMode.COPY.value)
        self.output_edit = QtWidgets.QLineEdit()
        self.output_edit.setPlaceholderText("复制模式：选择输出目录")
        self.output_button = QtWidgets.QPushButton("选择输出目录")
        control_layout.addWidget(self.rename_radio)
        control_layout.addWidget(self.copy_radio)
        control_layout.addSpacing(14)
        control_layout.addWidget(self.output_edit, 1)
        control_layout.addWidget(self.output_button)
        root_layout.addLayout(control_layout)

        import_layout = QtWidgets.QHBoxLayout()
        self.add_files_button = QtWidgets.QPushButton("添加视频文件")
        self.add_folder_button = QtWidgets.QPushButton("添加文件夹（不含子目录）")
        self.cancel_scan_button = QtWidgets.QPushButton("取消扫描")
        self.clear_button = QtWidgets.QPushButton("清空列表")
        import_layout.addWidget(self.add_files_button)
        import_layout.addWidget(self.add_folder_button)
        import_layout.addWidget(self.cancel_scan_button)
        import_layout.addWidget(self.clear_button)
        import_layout.addStretch()
        import_layout.addWidget(QtWidgets.QLabel("支持拖入视频文件或文件夹"))
        root_layout.addLayout(import_layout)

        self.table = QtWidgets.QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(6, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(7, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.itemChanged.connect(self._on_table_item_changed)
        root_layout.addWidget(self.table, 1)

        footer_layout = QtWidgets.QHBoxLayout()
        self.progress = QtWidgets.QProgressBar()
        self.progress.setTextVisible(True)
        self.summary_label = QtWidgets.QLabel("尚未添加视频")
        self.history_button = QtWidgets.QPushButton("历史记录")
        self.undo_button = QtWidgets.QPushButton("撤销最近改名")
        self.execute_button = QtWidgets.QPushButton("开始执行")
        self.execute_button.setObjectName("primaryButton")
        footer_layout.addWidget(self.progress, 1)
        footer_layout.addWidget(self.summary_label, 2)
        footer_layout.addWidget(self.history_button)
        footer_layout.addWidget(self.undo_button)
        footer_layout.addWidget(self.execute_button)
        root_layout.addLayout(footer_layout)
        self.setCentralWidget(root)

        self.rename_radio.toggled.connect(self._update_mode_controls)
        self.copy_radio.toggled.connect(self._update_mode_controls)
        self.output_button.clicked.connect(self.choose_output_directory)
        self.output_edit.editingFinished.connect(self.replan)
        self.add_files_button.clicked.connect(self.choose_files)
        self.add_folder_button.clicked.connect(self.choose_folder)
        self.cancel_scan_button.clicked.connect(self.cancel_scan)
        self.clear_button.clicked.connect(self.clear_items)
        self.execute_button.clicked.connect(self.execute_current_plan)
        self.undo_button.clicked.connect(self.undo_last_rename)
        self.history_button.clicked.connect(lambda: HistoryDialog(self.history_store, self).exec())
        self.date_edit.dateChanged.connect(self.replan)
        self.author_edit.editingFinished.connect(self.replan)
        self.theme_edit.editingFinished.connect(self.replan)
        self.creative_edit.editingFinished.connect(self.replan)
        self.requirement_edit.editingFinished.connect(self.replan)
        for button in self.project_buttons + self.originality_buttons:
            button.toggled.connect(self.replan)
        self._update_mode_controls()

    def _update_mode_controls(self) -> None:
        copying = self.copy_radio.isChecked()
        self.output_edit.setEnabled(copying)
        self.output_button.setEnabled(copying)
        self.undo_button.setEnabled(not copying and self.history_store.last_undoable_rename() is not None)
        self.replan()

    def current_mode(self) -> OperationMode:
        return OperationMode.COPY if self.copy_radio.isChecked() else OperationMode.RENAME

    def current_settings(self) -> NamingSettings:
        return NamingSettings(
            date_code=self.date_edit.date().toString("yyMMdd"),
            author=self.author_edit.text(),
            project=next((button.property("choice") for button in self.project_buttons if button.isChecked()), ""),
            theme=self.theme_edit.text(),
            creative_type=self.creative_edit.text(),
            originality=next((button.property("choice") for button in self.originality_buttons if button.isChecked()), ""),
            requirement_name=self.requirement_edit.text(),
        )

    def current_output_directory(self) -> Path | None:
        value = self.output_edit.text().strip()
        return Path(value) if value else None

    def choose_output_directory(self) -> None:
        selected = QtWidgets.QFileDialog.getExistingDirectory(self, "选择复制输出目录", self.output_edit.text() or str(Path.home()))
        if selected:
            self.output_edit.setText(selected)
            self.replan()

    def choose_files(self) -> None:
        filter_text = "视频文件 (" + " ".join(f"*{extension}" for extension in sorted(VIDEO_EXTENSIONS)) + ")"
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "选择视频文件", str(Path.home()), filter_text)
        self.add_paths([Path(path) for path in paths])

    def choose_folder(self) -> None:
        selected = QtWidgets.QFileDialog.getExistingDirectory(self, "选择视频文件夹", str(Path.home()))
        if selected:
            self.add_paths([Path(selected)])

    def add_paths(self, paths: list[Path]) -> None:
        existing = {path_key(item.source) for item in self.items}
        candidates: list[Path] = []
        unsupported = 0
        for path in paths:
            if path.is_dir():
                try:
                    children = list(path.iterdir())
                except OSError:
                    children = []
                for child in children:
                    if child.is_file() and child.suffix.lower() in VIDEO_EXTENSIONS:
                        candidates.append(child)
            elif path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS:
                candidates.append(path)
            else:
                unsupported += 1
        added_indexes: list[tuple[int, Path]] = []
        for candidate in candidates:
            absolute = Path(os.path.abspath(candidate))
            key = path_key(absolute)
            if key in existing:
                continue
            existing.add(key)
            self.items.append(VideoItem(source=absolute, video_name=source_to_item_name(absolute)))
            added_indexes.append((len(self.items) - 1, absolute))
        if not added_indexes:
            message = "没有发现新的受支持视频文件"
            if unsupported:
                message += "；已忽略不支持的路径"
            self.summary_label.setText(message)
            return
        # 重新扫描所有仍处于 PENDING 的行：包括本次新增项，以及上次
        # 扫描被取消时未完成读取的旧项，避免旧行永久停留在"等待元数据"。
        pending_indexes = [index for index, item in enumerate(self.items) if item.metadata_state is MetadataState.PENDING]
        self.progress.setRange(0, len(pending_indexes))
        self.progress.setValue(0)
        self.summary_label.setText(f"已添加 {len(added_indexes)} 个视频，正在读取元数据…")
        self.replan()
        self.scanner.start(pending_indexes)

    def clear_items(self) -> None:
        if self.items and QtWidgets.QMessageBox.question(self, "清空列表", "确定清空当前待处理的视频列表吗？") != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self.scanner.cancel()
        self.items.clear()
        self.replan()

    def cancel_scan(self) -> None:
        # cancel() 会同步发出 finished(True)，因此先设置提示文案再取消。
        self.summary_label.setText("正在取消元数据扫描…")
        self.scanner.cancel()

    def _on_probe_result(self, generation: int, index: int, probe: object, error: str) -> None:
        if not self.scanner.is_current(generation):
            return
        if index >= len(self.items):
            return
        item = self.items[index]
        if isinstance(probe, ProbeResult):
            item.apply_probe(probe)
        else:
            item.apply_metadata_error(error or "无法读取视频元数据")
        if not self._scan_replan_timer.isActive():
            self._scan_replan_timer.start(80)

    def _on_scan_progress(self, current: int, total: int) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(current)

    def _on_scan_finished(self, cancelled: bool) -> None:
        self.replan()
        self.summary_label.setText("元数据扫描已取消" if cancelled else f"元数据扫描完成：共 {len(self.items)} 个视频")

    def replan(self, *_unused) -> None:
        output = self.current_output_directory()
        self.current_plan = self.planner.plan(self.items, self.current_settings(), self.current_mode(), output)
        self._refresh_table()
        if self.current_plan.global_errors:
            self.summary_label.setText("；".join(self.current_plan.global_errors))
        elif self.items:
            ready = len(self.current_plan.mappings)
            error_count = sum(1 for item in self.items if item.errors)
            self.summary_label.setText(f"可执行 {ready} 个，需处理 {error_count} 个")
        else:
            self.summary_label.setText("尚未添加视频")

    def _refresh_table(self) -> None:
        self._populating_table = True
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(self.items))
            for row, item in enumerate(self.items):
                self._set_check_item(row, item)
                self._set_text_item(row, 1, item.original_filename, editable=False)
                self._set_text_item(row, 2, item.video_name, editable=True)
                self._set_text_item(row, 3, item.resolution_label, editable=False)
                self._set_text_item(row, 4, item.rotation_label, editable=False)
                self._set_orientation_combo(row, item)
                self._set_text_item(row, 6, item.target.name if item.target else "—", editable=False)
                status_item = self._set_text_item(row, 7, item.status_text, editable=False)
                if item.errors:
                    status_item.setForeground(QtGui.QColor("#b42318"))
                    status_item.setToolTip("\n".join(item.errors))
                elif item.metadata_state is MetadataState.PENDING:
                    status_item.setForeground(QtGui.QColor("#667085"))
                else:
                    status_item.setForeground(QtGui.QColor("#027a48"))
        finally:
            self.table.setUpdatesEnabled(True)
            self._populating_table = False

    def _set_check_item(self, row: int, item: VideoItem) -> None:
        checkbox = QtWidgets.QTableWidgetItem()
        checkbox.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
        checkbox.setCheckState(QtCore.Qt.CheckState.Checked if item.selected else QtCore.Qt.CheckState.Unchecked)
        if item.errors:
            checkbox.setToolTip(item.status_text)
        self.table.setItem(row, 0, checkbox)

    def _set_text_item(self, row: int, column: int, text: str, *, editable: bool) -> QtWidgets.QTableWidgetItem:
        table_item = QtWidgets.QTableWidgetItem(text)
        flags = QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable
        if editable:
            flags |= QtCore.Qt.ItemFlag.ItemIsEditable
        table_item.setFlags(flags)
        table_item.setToolTip(text)
        self.table.setItem(row, column, table_item)
        return table_item

    def _set_orientation_combo(self, row: int, item: VideoItem) -> None:
        combo = QtWidgets.QComboBox()
        combo.setMinimumWidth(104)
        combo.setToolTip("选择横/竖方向；选择“自动”可恢复元数据识别结果")
        if item.auto_orientation:
            combo.addItem(f"自动：{item.auto_orientation}", None)
        else:
            combo.addItem("请选择", None)
        combo.addItem("横", "横")
        combo.addItem("竖", "竖")
        if item.orientation_is_manual and item.orientation in {"横", "竖"}:
            combo.setCurrentIndex(1 if item.orientation == "横" else 2)
        else:
            combo.setCurrentIndex(0)
        combo.currentIndexChanged.connect(lambda _value, current_row=row, current_combo=combo: self._orientation_changed(current_row, current_combo))
        self.table.setCellWidget(row, 5, combo)

    def _on_table_item_changed(self, table_item: QtWidgets.QTableWidgetItem) -> None:
        if self._populating_table or table_item.row() >= len(self.items):
            return
        item = self.items[table_item.row()]
        if table_item.column() == 0:
            item.selected = table_item.checkState() == QtCore.Qt.CheckState.Checked
            # 勾选状态影响可执行数量，立即刷新摘要与目标列。
            self.replan()
        elif table_item.column() == 2:
            item.video_name = table_item.text()
            self.replan()

    def _orientation_changed(self, row: int, combo: QtWidgets.QComboBox) -> None:
        if self._populating_table or row >= len(self.items):
            return
        orientation = combo.currentData()
        self.items[row].set_manual_orientation(orientation if orientation in {"横", "竖"} else None)
        self.replan()

    def execute_current_plan(self) -> None:
        self.replan()
        if not self.current_plan or not self.current_plan.is_executable:
            details = "；".join(self.current_plan.global_errors) if self.current_plan else ""
            QtWidgets.QMessageBox.warning(self, "无法执行", details or "请先修正红色错误并勾选至少一个有效视频。")
            return
        action_label = "复制并改名" if self.current_plan.mode is OperationMode.COPY else "原地改名"
        answer = QtWidgets.QMessageBox.question(
            self,
            "确认执行",
            f"将对 {len(self.current_plan.mappings)} 个视频执行“{action_label}”。\n已存在的文件不会被覆盖。是否继续？",
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self._set_busy(True)
        self.progress.setRange(0, len(self.current_plan.mappings) * 2)
        self.progress.setValue(0)
        self._operation_worker = OperationWorker(self.executor, "execute", self.current_plan, self)
        self._operation_worker.progress.connect(self._on_operation_progress)
        self._operation_worker.completed.connect(self._on_operation_success)
        self._operation_worker.failed.connect(self._on_operation_failure)
        self._operation_worker.start()

    def undo_last_rename(self) -> None:
        entry = self.history_store.last_undoable_rename()
        if not entry:
            QtWidgets.QMessageBox.information(self, "无法撤销", "没有可撤销的原地改名批次。")
            return
        answer = QtWidgets.QMessageBox.question(self, "确认撤销", f"将撤销最近一次原地改名（{len(entry.mappings)} 个文件）。是否继续？")
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self._set_busy(True)
        self.progress.setRange(0, len(entry.mappings) * 2)
        self.progress.setValue(0)
        self._operation_worker = OperationWorker(self.executor, "undo", parent=self)
        self._operation_worker.progress.connect(self._on_operation_progress)
        self._operation_worker.completed.connect(self._on_undo_success)
        self._operation_worker.failed.connect(self._on_operation_failure)
        self._operation_worker.start()

    def _on_operation_progress(self, current: int, total: int) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(current)

    def _on_operation_success(self, entry) -> None:
        self._save_form_settings()
        if entry.mode == OperationMode.RENAME.value:
            mapping_lookup = {path_key(Path(raw["source"])): Path(raw["target"]) for raw in entry.mappings}
            for item in self.items:
                replacement = mapping_lookup.get(path_key(item.source))
                if replacement:
                    item.source = replacement
        self._set_busy(False)
        self.replan()
        QtWidgets.QMessageBox.information(self, "执行完成", f"已完成 {len(entry.mappings)} 个文件操作。")

    def _on_undo_success(self, entry) -> None:
        mapping_lookup = {path_key(Path(raw["target"])): Path(raw["source"]) for raw in entry.mappings}
        for item in self.items:
            replacement = mapping_lookup.get(path_key(item.source))
            if replacement:
                item.source = replacement
        self._set_busy(False)
        self.replan()
        QtWidgets.QMessageBox.information(self, "撤销完成", f"已恢复 {len(entry.mappings)} 个文件名。")

    def _on_operation_failure(self, message: str) -> None:
        self._set_busy(False)
        self.replan()
        QtWidgets.QMessageBox.critical(self, "操作失败", message)

    def _set_busy(self, busy: bool) -> None:
        for widget in [self.execute_button, self.undo_button, self.add_files_button, self.add_folder_button, self.clear_button]:
            widget.setEnabled(not busy)
        self.setCursor(QtCore.Qt.CursorShape.WaitCursor if busy else QtCore.Qt.CursorShape.ArrowCursor)

    def _save_form_settings(self) -> None:
        settings = self.current_settings()
        self.settings_store.save(
            {
                "author": settings.author,
                "project": settings.project,
                "theme": settings.theme,
                "creative_type": settings.creative_type,
                "originality": settings.originality,
                "requirement_name": settings.requirement_name,
                "mode": self.current_mode().value,
            }
        )

    def _recover_pending_transaction(self) -> None:
        result = self.executor.recover_pending()
        if result:
            QtWidgets.QMessageBox.warning(self, "恢复未完成操作", result)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802 - Qt override
        worker = self._operation_worker
        if worker is not None and worker.isRunning():
            answer = QtWidgets.QMessageBox.question(
                self,
                "退出确认",
                "文件操作仍在进行中，立即退出可能留下未完成的事务（下次启动会尝试恢复）。确定退出吗？",
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            worker.wait()
        self.scanner.cancel()
        self.scanner.pool.waitForDone()
        self._save_form_settings()
        event.accept()

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:  # noqa: N802 - Qt override
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QtGui.QDropEvent) -> None:  # noqa: N802 - Qt override
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.add_paths(paths)
        event.acceptProposedAction()
