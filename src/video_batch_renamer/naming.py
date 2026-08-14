from __future__ import annotations

import re
from pathlib import Path

from .models import NamingSettings


INVALID_FILENAME_CHARS = frozenset('\\/:*?"<>|')
RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }
)
ORIGINALITY_OPTIONS = frozenset({"原创", "迭代"})
ORIENTATION_OPTIONS = frozenset({"横", "竖"})
DATE_PATTERN = re.compile(r"^\d{6}$")


def validate_component(label: str, value: str) -> list[str]:
    """Validate one logical filename segment without altering user input."""
    errors: list[str] = []
    if not value or not value.strip():
        return [f"{label}不能为空"]
    if value != value.strip():
        errors.append(f"{label}不能以空格开头或结尾")
    if "-" in value:
        errors.append(f"{label}不能包含半角横杠 -")
    illegal = sorted({char for char in value if char in INVALID_FILENAME_CHARS or ord(char) < 32})
    if illegal:
        errors.append(f"{label}包含 Windows 禁用字符：{''.join(illegal)}")
    if value.endswith((".", " ")):
        errors.append(f"{label}不能以句点或空格结尾")
    if value.split(".", 1)[0].upper() in RESERVED_NAMES:
        errors.append(f"{label}不能使用 Windows 保留名称")
    return errors


def validate_settings(settings: NamingSettings) -> list[str]:
    errors: list[str] = []
    if not DATE_PATTERN.fullmatch(settings.date_code):
        errors.append("日期必须为 YYMMDD 六位数字")
    errors.extend(validate_component("作者", settings.author))
    errors.extend(validate_component("项目", settings.project))
    errors.extend(validate_component("主题", settings.theme))
    errors.extend(validate_component("创意类型", settings.creative_type))
    if settings.originality not in ORIGINALITY_OPTIONS:
        errors.append("请选择原创或迭代")
    errors.extend(validate_component("需求库名称", settings.requirement_name))
    return errors


def parse_preformatted_name(stem: str) -> list[str] | None:
    """Return nine strict segments when a name already follows the app format."""
    parts = stem.split("-")
    if len(parts) != 9 or any(not part for part in parts):
        return None
    if not DATE_PATTERN.fullmatch(parts[0]):
        return None
    if parts[5] not in ORIGINALITY_OPTIONS or parts[8] not in ORIENTATION_OPTIONS:
        return None
    return parts


def extract_video_name(path: Path) -> str:
    """Use segment 8 of an existing valid name, otherwise trim after first underscore."""
    existing = parse_preformatted_name(path.stem)
    if existing:
        return existing[7]
    # 文件名格式用 - 作分隔符，非预格式化名称中的 - 会永远校验失败；
    # 导入时统一替换为 _，避免每一行都要求手工修改。
    return path.stem.split("_", 1)[0].replace("-", "_")


def compose_filename(settings: NamingSettings, video_name: str, orientation: str, suffix: str) -> str:
    parts = [
        settings.date_code,
        settings.author,
        settings.project,
        settings.theme,
        settings.creative_type,
        settings.originality,
        settings.requirement_name,
        video_name,
        orientation,
    ]
    return "-".join(parts) + suffix


def source_to_item_name(path: Path) -> str:
    """Small named wrapper kept for a readable import boundary in the UI."""
    return extract_video_name(path)
