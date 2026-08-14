from pathlib import Path

from video_batch_renamer.models import NamingSettings
from video_batch_renamer.naming import compose_filename, extract_video_name, validate_component, validate_settings


def settings() -> NamingSettings:
    return NamingSettings("260803", "YJY", "大咖", "测试", "UE", "原创", "需求A")


def test_extracts_name_before_first_underscore() -> None:
    assert extract_video_name(Path("夏日广告_01_终版.MP4")) == "夏日广告"
    assert extract_video_name(Path("夏日广告.mp4")) == "夏日广告"


def test_unformatted_name_dashes_are_cleaned_on_import() -> None:
    assert extract_video_name(Path("my-video_01.mp4")) == "my_video"
    assert extract_video_name(Path("a-b-c.mp4")) == "a_b_c"


def test_preformatted_file_uses_eighth_segment() -> None:
    path = Path("260701-YJY-大咖-旧主题-UE-迭代-需求A-旧片名-竖.mov")
    assert extract_video_name(path) == "旧片名"


def test_composes_exact_format_and_preserves_extension() -> None:
    assert compose_filename(settings(), "夏日广告", "横", ".MP4") == "260803-YJY-大咖-测试-UE-原创-需求A-夏日广告-横.MP4"


def test_component_validation_rejects_separator_and_windows_characters() -> None:
    errors = validate_component("主题", "测试-版本?")
    assert any("半角横杠" in error for error in errors)
    assert any("禁用字符" in error for error in errors)
    assert any("保留名称" in error for error in validate_component("主题", "CON.txt"))
    assert validate_settings(settings()) == []
