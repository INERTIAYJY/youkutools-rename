from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .models import ProbeResult


class MetadataError(RuntimeError):
    pass


def bundled_ffprobe_path() -> Path | None:
    """Locate ffprobe next to the frozen application before using the system PATH."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "ffprobe.exe")
        candidates.append(Path(sys.executable).parent / "ffprobe.exe")
    package_root = Path(__file__).resolve().parents[2]
    candidates.append(package_root / "resources" / "ffprobe.exe")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    found = shutil.which("ffprobe")
    return Path(found) if found else None


def _parse_ratio(value: str | None, fallback_width: int, fallback_height: int) -> float:
    if isinstance(value, str) and ":" in value:
        try:
            numerator, denominator = value.split(":", 1)
            parsed = float(numerator) / float(denominator)
            if parsed > 0:
                return parsed
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    return fallback_width / fallback_height


def _read_rotation(stream: dict[str, Any]) -> int:
    raw_rotation: Any = None
    side_data_list = stream.get("side_data_list")
    if isinstance(side_data_list, list):
        for side_data in side_data_list:
            if isinstance(side_data, dict) and "rotation" in side_data:
                raw_rotation = side_data["rotation"]
                break
    if raw_rotation is None:
        tags = stream.get("tags")
        raw_rotation = tags.get("rotate", 0) if isinstance(tags, dict) else 0
    try:
        return int(round(float(raw_rotation))) % 360
    except (TypeError, ValueError):
        return 0


def _disposition_flag(stream: dict[str, Any], flag: str) -> int:
    disposition = stream.get("disposition")
    if isinstance(disposition, dict):
        return disposition.get(flag, 0)
    return 0


def parse_probe_json(payload: dict[str, Any]) -> ProbeResult:
    if not isinstance(payload, dict):
        raise MetadataError("ffprobe 返回了无效元数据")
    streams = payload.get("streams")
    if not isinstance(streams, list):
        raise MetadataError("ffprobe 未返回视频流信息")
    video_streams: list[dict[str, Any]] = []
    for stream in streams:
        if not isinstance(stream, dict):
            raise MetadataError("ffprobe 返回了无效的视频流信息")
        if stream.get("codec_type") == "video" and not _disposition_flag(stream, "attached_pic"):
            video_streams.append(stream)
    if not video_streams:
        raise MetadataError("未找到有效视频流")
    stream = next(
        (candidate for candidate in video_streams if _disposition_flag(candidate, "default")),
        video_streams[0],
    )
    try:
        width = int(stream["width"])
        height = int(stream["height"])
    except (KeyError, TypeError, ValueError) as exc:
        raise MetadataError("视频流缺少有效宽高") from exc
    if width <= 0 or height <= 0:
        raise MetadataError("视频流宽高无效")

    ratio = _parse_ratio(stream.get("display_aspect_ratio"), width, height)
    rotation = _read_rotation(stream)
    if rotation in {90, 270}:
        ratio = 1 / ratio
    orientation = "横" if ratio > 1 else "竖"
    return ProbeResult(width=width, height=height, display_ratio=ratio, rotation=rotation, orientation=orientation)


class MetadataReader:
    def __init__(self, ffprobe: Path | None = None, timeout_seconds: int = 20) -> None:
        self.ffprobe = ffprobe or bundled_ffprobe_path()
        self.timeout_seconds = timeout_seconds

    def probe(self, path: Path) -> ProbeResult:
        if self.ffprobe is None:
            raise MetadataError("未找到 ffprobe.exe；请使用完整便携包或将 ffprobe 加入 PATH")
        command = [str(self.ffprobe), "-v", "error", "-show_streams", "-of", "json", str(path)]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_seconds,
                check=False,
                creationflags=creationflags,
            )
        except OSError as exc:
            raise MetadataError(f"无法启动 ffprobe：{exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise MetadataError("读取视频元数据超时") from exc
        if result.returncode != 0:
            message = result.stderr.strip() or "ffprobe 无法读取该文件"
            raise MetadataError(message)
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise MetadataError("ffprobe 返回了无效元数据") from exc
        return parse_probe_json(payload)

