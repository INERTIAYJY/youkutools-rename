import pytest

from video_batch_renamer.metadata import MetadataError, parse_probe_json


def test_uses_default_non_cover_stream_and_display_ratio() -> None:
    result = parse_probe_json(
        {
            "streams": [
                {
                    "codec_type": "video",
                    "width": 600,
                    "height": 600,
                    "disposition": {"attached_pic": 1},
                },
                {
                    "codec_type": "video",
                    "width": 1440,
                    "height": 1080,
                    "display_aspect_ratio": "16:9",
                    "disposition": {"default": 1, "attached_pic": 0},
                },
            ]
        }
    )
    assert result.orientation == "横"
    assert result.rotation == 0
    assert result.resolution_label == "1440 × 1080"


def test_applies_rotation_before_orientation() -> None:
    result = parse_probe_json(
        {
            "streams": [
                {
                    "codec_type": "video",
                    "width": 1920,
                    "height": 1080,
                    "display_aspect_ratio": "16:9",
                    "side_data_list": [{"rotation": -90}],
                    "disposition": {"default": 1, "attached_pic": 0},
                }
            ]
        }
    )
    assert result.rotation == 270
    assert result.orientation == "竖"


def test_square_is_vertical_and_missing_video_stream_fails() -> None:
    result = parse_probe_json(
        {"streams": [{"codec_type": "video", "width": 1080, "height": 1080, "disposition": {}}]}
    )
    assert result.orientation == "竖"
    with pytest.raises(MetadataError, match="有效视频流"):
        parse_probe_json({"streams": [{"codec_type": "audio"}]})


def test_rejects_malformed_payload_structure() -> None:
    with pytest.raises(MetadataError, match="无效元数据"):
        parse_probe_json(["not", "a", "dict"])  # type: ignore[arg-type]
    with pytest.raises(MetadataError, match="视频流信息"):
        parse_probe_json({"streams": "not-a-list"})  # type: ignore[dict-item]
    with pytest.raises(MetadataError, match="无效的视频流"):
        parse_probe_json({"streams": [{"codec_type": "video", "width": 100, "height": 100, "disposition": {}}, "junk"]})


def test_tolerates_non_dict_disposition_and_tags() -> None:
    result = parse_probe_json(
        {
            "streams": [
                {
                    "codec_type": "video",
                    "width": 1920,
                    "height": 1080,
                    "disposition": "unexpected",
                    "tags": ["not", "a", "dict"],
                    "side_data_list": "unexpected",
                }
            ]
        }
    )
    assert result.orientation == "横"
    assert result.rotation == 0

