from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional


class OperationMode(str, Enum):
    RENAME = "rename"
    COPY = "copy"


class MetadataState(str, Enum):
    PENDING = "pending"
    READY = "ready"
    ERROR = "error"


@dataclass(slots=True)
class NamingSettings:
    date_code: str
    author: str
    project: str
    theme: str
    creative_type: str
    originality: str
    requirement_name: str


@dataclass(slots=True)
class ProbeResult:
    width: int
    height: int
    display_ratio: float
    rotation: int
    orientation: str

    @property
    def resolution_label(self) -> str:
        return f"{self.width} × {self.height}"


@dataclass(slots=True)
class VideoItem:
    source: Path
    video_name: str
    selected: bool = True
    metadata_state: MetadataState = MetadataState.PENDING
    metadata_error: str = ""
    width: Optional[int] = None
    height: Optional[int] = None
    rotation: Optional[int] = None
    auto_orientation: Optional[str] = None
    orientation: Optional[str] = None
    orientation_is_manual: bool = False
    target: Optional[Path] = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def original_filename(self) -> str:
        return self.source.name

    @property
    def resolution_label(self) -> str:
        if self.width is None or self.height is None:
            return "—"
        return f"{self.width} × {self.height}"

    @property
    def rotation_label(self) -> str:
        return "—" if self.rotation is None else f"{self.rotation}°"

    @property
    def status_text(self) -> str:
        if self.metadata_state is MetadataState.PENDING:
            return "正在读取元数据"
        if self.errors:
            return "；".join(self.errors)
        if self.warnings:
            return "；".join(self.warnings)
        return "就绪"

    def apply_probe(self, probe: ProbeResult) -> None:
        self.metadata_state = MetadataState.READY
        self.metadata_error = ""
        self.width = probe.width
        self.height = probe.height
        self.rotation = probe.rotation
        self.auto_orientation = probe.orientation
        if not self.orientation_is_manual:
            self.orientation = probe.orientation

    def apply_metadata_error(self, message: str) -> None:
        self.metadata_state = MetadataState.ERROR
        self.metadata_error = message
        self.width = None
        self.height = None
        self.rotation = None
        self.auto_orientation = None
        if not self.orientation_is_manual:
            self.orientation = None

    def set_manual_orientation(self, orientation: Optional[str]) -> None:
        if orientation in {"横", "竖"}:
            self.orientation = orientation
            self.orientation_is_manual = True
        else:
            # 清除手动方向时回退到自动识别结果，而不是置空导致行失效。
            self.orientation = self.auto_orientation
            self.orientation_is_manual = False


@dataclass(slots=True, frozen=True)
class FileMapping:
    source: Path
    target: Path


@dataclass(slots=True)
class BatchPlan:
    mode: OperationMode
    settings: NamingSettings
    mappings: list[FileMapping]
    global_errors: list[str] = field(default_factory=list)

    @property
    def is_executable(self) -> bool:
        return bool(self.mappings) and not self.global_errors

