from pathlib import Path

from video_batch_renamer.models import MetadataState, NamingSettings, OperationMode, VideoItem
from video_batch_renamer.planner import BatchPlanner


def make_settings() -> NamingSettings:
    return NamingSettings("260803", "YJY", "大咖", "测试", "UE", "原创", "需求A")


def ready_item(path: Path, name: str) -> VideoItem:
    return VideoItem(
        source=path,
        video_name=name,
        metadata_state=MetadataState.READY,
        orientation="横",
        auto_orientation="横",
    )


def test_duplicate_targets_are_red_and_unchecked(tmp_path: Path) -> None:
    first = tmp_path / "广告_01.mp4"
    second = tmp_path / "广告_02.mp4"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    items = [ready_item(first, "广告"), ready_item(second, "广告")]
    plan = BatchPlanner().plan(items, make_settings(), OperationMode.RENAME)
    assert plan.mappings == []
    assert all(not item.selected for item in items)
    assert all(any("重复目标" in error for error in item.errors) for item in items)


def test_copy_plan_requires_output_directory_and_keeps_extension(tmp_path: Path) -> None:
    source = tmp_path / "广告.MOV"
    source.write_bytes(b"video")
    item = ready_item(source, "广告")
    plan = BatchPlanner().plan([item], make_settings(), OperationMode.COPY, tmp_path / "missing")
    assert "复制输出目录不存在" in plan.global_errors[0]
    output = tmp_path / "out"
    output.mkdir()
    plan = BatchPlanner().plan([item], make_settings(), OperationMode.COPY, output)
    assert plan.is_executable
    assert plan.mappings[0].target.name.endswith("-横.MOV")


def test_pending_items_stay_selected_during_scan(tmp_path: Path) -> None:
    source = tmp_path / "广告.mp4"
    source.write_bytes(b"video")
    item = VideoItem(source=source, video_name="广告", metadata_state=MetadataState.PENDING)
    plan = BatchPlanner().plan([item], make_settings(), OperationMode.RENAME)
    assert item.selected
    assert "等待元数据" in item.errors[0]
    assert plan.mappings == []


def test_clearing_manual_orientation_reverts_to_auto(tmp_path: Path) -> None:
    source = tmp_path / "广告.mp4"
    source.write_bytes(b"video")
    item = ready_item(source, "广告")
    item.set_manual_orientation("竖")
    assert item.orientation == "竖" and item.orientation_is_manual
    item.set_manual_orientation(None)
    assert item.orientation == "横" and not item.orientation_is_manual
    plan = BatchPlanner().plan([item], make_settings(), OperationMode.RENAME)
    assert plan.is_executable

