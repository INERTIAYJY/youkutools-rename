from __future__ import annotations

import os
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from .models import BatchPlan, FileMapping, MetadataState, NamingSettings, OperationMode, VideoItem
from .naming import compose_filename, validate_component, validate_settings


SAFE_WINDOWS_PATH_LENGTH = 240


def path_key(path: Path) -> str:
    """Windows target comparisons are case-insensitive, even when unit tests run elsewhere."""
    return os.path.abspath(os.path.normpath(str(path))).casefold()


def required_bytes(mappings: Iterable[FileMapping]) -> int:
    """Total source bytes for a set of mappings; used for disk-space preflight."""
    return sum(mapping.source.stat().st_size for mapping in mappings)


class BatchPlanner:
    def plan(
        self,
        items: list[VideoItem],
        settings: NamingSettings,
        mode: OperationMode,
        output_directory: Path | None = None,
    ) -> BatchPlan:
        global_errors = validate_settings(settings)
        if mode is OperationMode.COPY:
            if output_directory is None:
                global_errors.append("请选择复制输出目录")
            elif not output_directory.is_dir():
                global_errors.append("复制输出目录不存在或不可用")

        for item in items:
            item.errors.clear()
            item.warnings.clear()
            item.target = None
            if not item.source.is_file():
                item.errors.append("源文件不存在或不可访问")
            if item.metadata_state is MetadataState.PENDING:
                item.errors.append("等待元数据扫描完成")
            elif item.orientation not in {"横", "竖"}:
                item.errors.append("无法识别方向，请手动选择横或竖")
            elif item.metadata_state is MetadataState.ERROR and item.orientation_is_manual:
                item.warnings.append("已手动指定方向；原始元数据无法读取")
            item.errors.extend(validate_component("视频名称", item.video_name))
            if not item.errors and not global_errors:
                parent = item.source.parent if mode is OperationMode.RENAME else output_directory
                assert parent is not None
                filename = compose_filename(settings, item.video_name, item.orientation or "", item.source.suffix)
                if len(filename) > 255:
                    item.errors.append("目标文件名超过 Windows 常用长度限制")
                else:
                    target = parent / filename
                    if len(str(target)) > SAFE_WINDOWS_PATH_LENGTH:
                        item.errors.append("目标完整路径过长，请缩短字段或输出目录")
                    else:
                        item.target = target
                        if target.exists() and path_key(target) != path_key(item.source):
                            item.errors.append("目标文件已存在，禁止覆盖")

        grouped_targets: dict[str, list[VideoItem]] = defaultdict(list)
        for item in items:
            if item.target:
                grouped_targets[path_key(item.target)].append(item)
        for same_target_items in grouped_targets.values():
            if len(same_target_items) > 1:
                for item in same_target_items:
                    item.errors.append("本批次中存在重复目标名称")

        for item in items:
            # Keep an otherwise valid row selected while metadata is still loading.
            # Final metadata failures and all other validation errors default to unchecked.
            if item.errors and not (
                item.metadata_state is MetadataState.PENDING and item.errors == ["等待元数据扫描完成"]
            ):
                item.selected = False

        mappings = [
            FileMapping(item.source, item.target)
            for item in items
            if item.selected and item.target and not item.errors and path_key(item.source) != path_key(item.target)
        ]
        if mode is OperationMode.COPY and output_directory and mappings:
            needed = required_bytes(mappings)
            if shutil.disk_usage(output_directory).free < needed:
                global_errors.append("输出目录可用磁盘空间不足")
        return BatchPlan(mode=mode, settings=settings, mappings=mappings, global_errors=global_errors)
