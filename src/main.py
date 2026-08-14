from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from video_batch_renamer.ui import MainWindow


def _save_icon(name: str, draw: Callable[[QtGui.QPainter], None], size: int = 16) -> str:
    """Render a small monochrome icon to a PNG and return a QSS-friendly (forward-slash) path."""
    directory = Path(tempfile.gettempdir()) / "vbr_ui_icons"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.png"
    pixmap = QtGui.QPixmap(size, size)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    draw(painter)
    painter.end()
    pixmap.save(str(path))
    return path.as_posix()


def _draw_chevron(painter: QtGui.QPainter) -> None:
    pen = QtGui.QPen(QtGui.QColor("#6e6e73"), 2.0)
    pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawPolyline([QtCore.QPointF(4.0, 5.5), QtCore.QPointF(8.0, 9.5), QtCore.QPointF(12.0, 5.5)])


def _draw_checkmark(painter: QtGui.QPainter) -> None:
    pen = QtGui.QPen(QtGui.QColor("#ffffff"), 2.2)
    pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawPolyline([QtCore.QPointF(4.0, 8.2), QtCore.QPointF(7.0, 11.0), QtCore.QPointF(12.2, 4.6)])


def _build_stylesheet(icons: dict[str, str]) -> str:
    # 占位符避免 f-string 与 QSS 花括号冲突；图标路径在运行时生成。
    stylesheet = """
    QWidget { font-family: 'SF Pro Display', 'PingFang SC', 'Microsoft YaHei UI', sans-serif; font-size: 13px; color: #1d1d1f; }
    QMainWindow { background: #f5f5f7; }
    QToolTip { background: #1d1d1f; color: #ffffff; border: none; border-radius: 6px; padding: 6px 10px; }

    QGroupBox { font-weight: 600; border: 1px solid #d2d2d7; border-radius: 14px; margin-top: 10px; padding: 14px; background: #ffffff; }
    QGroupBox::title { subcontrol-origin: margin; left: 14px; padding: 0 6px; color: #6e6e73; }

    QLineEdit { min-height: 30px; border: 1px solid #d2d2d7; border-radius: 9px; padding: 0 9px; background: #ffffff; selection-background-color: #cce4ff; }
    QLineEdit:hover { border-color: #b9b9c1; }
    QLineEdit:focus { border: 1px solid #007aff; background: #fbfdff; }
    QLineEdit:disabled { background: #f2f2f7; color: #9a9aa0; }

    QComboBox { min-height: 30px; border: 1px solid #d2d2d7; border-radius: 9px; padding: 0 9px; background: #ffffff; }
    QComboBox:hover { border-color: #b9b9c1; }
    QComboBox:focus, QComboBox:on { border: 1px solid #007aff; background: #fbfdff; }
    QComboBox:disabled { background: #f2f2f7; color: #9a9aa0; }
    QComboBox::drop-down { border: none; width: 26px; }
    QComboBox::down-arrow { image: url("__CHEVRON__"); width: 12px; height: 12px; subcontrol-origin: padding; subcontrol-position: center right; right: 7px; }
    QComboBox QAbstractItemView { border: 1px solid #d2d2d7; border-radius: 8px; background: #ffffff; padding: 4px; outline: none; }
    QComboBox QAbstractItemView::item { min-height: 26px; border-radius: 6px; padding: 2px 8px; }
    QComboBox QAbstractItemView::item:hover { background: #f2f2f7; }
    QComboBox QAbstractItemView::item:selected { background: #e8f0fe; color: #007aff; }

    QDateEdit { min-height: 30px; border: 1px solid #d2d2d7; border-radius: 9px; padding: 0 9px; background: #ffffff; selection-background-color: #cce4ff; }
    QDateEdit:hover { border-color: #b9b9c1; }
    QDateEdit:focus { border: 1px solid #007aff; background: #fbfdff; }
    QDateEdit QCalendarWidget QWidget#qt_calendar_navigationbar { background: #f5f5f7; border: none; }
    QDateEdit QCalendarWidget QToolButton { background: transparent; border: none; border-radius: 6px; padding: 4px; color: #1d1d1f; }
    QDateEdit QCalendarWidget QToolButton:hover { background: #e8e8ed; }
    QDateEdit QCalendarWidget QAbstractItemView { background: #ffffff; selection-background-color: #e8f0fe; selection-color: #007aff; }

    QRadioButton { spacing: 7px; padding: 4px 1px; }
    QRadioButton::indicator { width: 17px; height: 17px; border-radius: 9px; border: 1.5px solid #b0b0b8; background: #ffffff; }
    QRadioButton::indicator:hover { border-color: #ff3b30; }
    QRadioButton::indicator:checked { border: 4.5px solid #ff3b30; background: #ffffff; }
    QRadioButton::indicator:disabled { border-color: #d2d2d7; background: #f2f2f7; }

    QPushButton { min-height: 31px; padding: 0 13px; border: 1px solid #d2d2d7; border-radius: 9px; background: #ffffff; }
    QPushButton:hover { background: #f2f2f7; border-color: #c7c7cc; }
    QPushButton:pressed { background: #e8e8ed; }
    QPushButton:disabled { color: #9a9aa0; background: #f2f2f7; border-color: #e5e5ea; }
    QPushButton#primaryButton { color: white; background: #007aff; border-color: #007aff; font-weight: 600; }
    QPushButton#primaryButton:hover { background: #006ee6; border-color: #006ee6; }
    QPushButton#primaryButton:pressed { background: #005fd0; }
    QPushButton#primaryButton:disabled { color: #ffffff; background: #a8c8f5; border-color: #a8c8f5; }

    QTableWidget { background: #ffffff; border: 1px solid #d2d2d7; border-radius: 12px; gridline-color: #e5e5ea; alternate-background-color: #fafafa; }
    QTableWidget::item:selected { background: #e8f0fe; color: #1d1d1f; }
    QTableWidget::indicator { width: 16px; height: 16px; border: 1px solid #c7c7cc; border-radius: 4px; background: #ffffff; }
    QTableWidget::indicator:hover { border-color: #007aff; }
    QTableWidget::indicator:checked { image: url("__CHECK__"); background: #007aff; border-color: #007aff; }
    QHeaderView::section { background: #f5f5f7; border: none; border-bottom: 1px solid #d2d2d7; padding: 8px; font-weight: 600; color: #6e6e73; }
    QProgressBar { min-height: 8px; max-height: 8px; border: none; border-radius: 4px; background: #e5e5ea; text-align: center; }
    QProgressBar::chunk { border-radius: 4px; background: #34c759; }
    """
    return (
        stylesheet.replace("__CHEVRON__", icons["chevron"])
        .replace("__CHECK__", icons["check"])
    )


def main() -> int:
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName("批量视频命名工具")
    app.setStyle("Fusion")
    icons = {
        "chevron": _save_icon("chevron", _draw_chevron),
        "check": _save_icon("check", _draw_checkmark),
    }
    app.setStyleSheet(_build_stylesheet(icons))
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
