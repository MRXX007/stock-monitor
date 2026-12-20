"""
Qt 兼容层：优先 PySide6，其次 PyQt5，最后 PyQt6（当前环境已装 PyQt6）。
同一套代码可在三种绑定上运行。PyQt6 的枚举改为作用域枚举，
通过 _patch_pyqt6_enums() 批量补别名，避免改动全部 UI 业务代码。
"""
from __future__ import annotations

import importlib as _importlib

# 按优先级探测可用绑定：PySide6 > PyQt5 > PyQt6
_BINDING = None
for _candidate in ("PySide6", "PyQt5", "PyQt6"):
    try:
        _importlib.import_module(_candidate + ".QtCore")
        _importlib.import_module(_candidate + ".QtWidgets")
        _BINDING = _candidate
        break
    except Exception:
        continue

if _BINDING == "PySide6":
    from PySide6.QtCore import (
        Qt, QObject, QThread, Signal, Slot, QTimer, QTime, QDate, QDateTime,
        QPoint, QPointF, QRect, QRectF, QSize, QSizeF, QUrl, QFile, QIODevice,
        QSettings, QEvent, QMetaObject, Property, QPropertyAnimation,
    )
    from PySide6.QtGui import (
        QAction, QIcon, QPixmap, QPainter, QPen, QBrush, QColor, QFont,
        QFontMetrics, QFontMetricsF, QCursor, QMouseEvent, QWheelEvent, QKeyEvent, QPalette,
        QLinearGradient, QPolygonF, QPainterPath, QRegion, QTextOption,
        QDesktopServices, QShortcut, QKeySequence,
    )
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QSystemTrayIcon, QMenu, QFrame,
        QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout, QStackedWidget,
        QListWidget, QListWidgetItem, QTableWidget, QTableWidgetItem, QAbstractItemView,
        QDialog, QFormLayout, QLineEdit, QDoubleSpinBox, QSpinBox, QCheckBox,
        QComboBox, QSlider, QMenuBar, QToolBar, QStatusBar, QMessageBox, QInputDialog,
        QSizePolicy, QAbstractScrollArea, QScrollArea, QToolTip, QGraphicsDropShadowEffect, QGraphicsOpacityEffect, QGroupBox, QHeaderView, QSizeGrip,
    )
    QT_BINDING = "PySide6"
elif _BINDING == "PyQt5":  # PyQt5 回退
    from PyQt5.QtCore import (
        Qt, QObject, QThread, pyqtSignal as Signal, pyqtSlot as Slot, QTimer, QTime, QDate,
        QDateTime, QPoint, QPointF, QRect, QRectF, QSize, QSizeF, QUrl, QFile, QIODevice,
        QSettings, QEvent, QMetaObject, Property, QPropertyAnimation,
    )
    from PyQt5.QtGui import (
        QIcon, QPixmap, QPainter, QPen, QBrush, QColor, QFont, QFontMetrics, QFontMetricsF, QCursor,
        QMouseEvent, QWheelEvent, QKeyEvent, QPalette, QLinearGradient, QPolygonF,
        QPainterPath, QRegion, QTextOption, QDesktopServices,
    )
    from PyQt5.QtWidgets import (
        QAction, QApplication, QMainWindow, QWidget, QSystemTrayIcon, QMenu, QFrame,
        QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout, QStackedWidget,
        QListWidget, QListWidgetItem, QTableWidget, QTableWidgetItem, QAbstractItemView,
        QDialog, QFormLayout, QLineEdit, QDoubleSpinBox, QSpinBox, QCheckBox,
        QComboBox, QSlider, QMenuBar, QToolBar, QStatusBar, QMessageBox, QInputDialog,
        QSizePolicy, QAbstractScrollArea, QScrollArea, QToolTip, QGraphicsDropShadowEffect, QGraphicsOpacityEffect, QGroupBox, QHeaderView, QSizeGrip, QShortcut, QKeySequence,
    )
    QT_BINDING = "PyQt5"
else:  # PyQt6（当前环境）—— 需要枚举别名补丁
    from PyQt6.QtCore import (
        Qt, QObject, QThread, pyqtSignal as Signal, pyqtSlot as Slot, QTimer, QTime, QDate,
        QDateTime, QPoint, QPointF, QRect, QRectF, QSize, QSizeF, QUrl, QFile, QIODevice,
        QSettings, QEvent, QMetaObject, pyqtProperty as Property, QPropertyAnimation,
    )
    from PyQt6.QtGui import (
        QAction, QIcon, QPixmap, QPainter, QPen, QBrush, QColor, QFont, QFontMetrics,
        QFontMetricsF, QCursor, QMouseEvent, QWheelEvent, QKeyEvent, QPalette,
        QLinearGradient, QPolygonF, QPainterPath, QRegion, QTextOption,
        QDesktopServices, QShortcut, QKeySequence,
    )
    from PyQt6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QSystemTrayIcon, QMenu, QFrame,
        QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout, QStackedWidget,
        QListWidget, QListWidgetItem, QTableWidget, QTableWidgetItem, QAbstractItemView,
        QDialog, QFormLayout, QLineEdit, QDoubleSpinBox, QSpinBox, QCheckBox,
        QComboBox, QSlider, QMenuBar, QToolBar, QStatusBar, QMessageBox, QInputDialog,
        QSizePolicy, QAbstractScrollArea, QScrollArea, QToolTip, QGraphicsDropShadowEffect,
        QGraphicsOpacityEffect, QGroupBox, QHeaderView, QSizeGrip,
    )

    def _patch_pyqt6_enums() -> None:
        """PyQt6 作用域枚举 → 补平铺别名，兼容旧代码引用。

        只补确实缺失的属性，不覆盖已有；补丁失败的属性忽略，
        由具体 UI 代码在运行验收时暴露。
        """
        aliases = {
            Qt: {
                "LeftButton": ("MouseButton", "LeftButton"),
                "RightButton": ("MouseButton", "RightButton"),
                "NoFocus": ("FocusPolicy", "NoFocus"),
                "StrongFocus": ("FocusPolicy", "StrongFocus"),
                "NoPen": ("PenStyle", "NoPen"),
                "NoBrush": ("BrushStyle", "NoBrush"),
                "RoundCap": ("PenCapStyle", "RoundCap"),
                "RoundJoin": ("PenJoinStyle", "RoundJoin"),
                "DashLine": ("PenStyle", "DashLine"),
                "DotLine": ("PenStyle", "DotLine"),
                "PlainText": ("TextFormat", "PlainText"),
                "AlignLeft": ("AlignmentFlag", "AlignLeft"),
                "AlignRight": ("AlignmentFlag", "AlignRight"),
                "AlignHCenter": ("AlignmentFlag", "AlignHCenter"),
                "AlignVCenter": ("AlignmentFlag", "AlignVCenter"),
                "AlignCenter": ("AlignmentFlag", "AlignCenter"),
                "AlignTop": ("AlignmentFlag", "AlignTop"),
                "AlignBottom": ("AlignmentFlag", "AlignBottom"),
                "Horizontal": ("Orientation", "Horizontal"),
                "Vertical": ("Orientation", "Vertical"),
                "MiddleButton": ("MouseButton", "MiddleButton"),
                "ClosedHandCursor": ("CursorShape", "ClosedHandCursor"),
                "SplitHCursor": ("CursorShape", "SplitHCursor"),
                "ScrollBarAlwaysOn": ("ScrollBarPolicy", "ScrollBarAlwaysOn"),
                "PreciseTimer": ("TimerType", "PreciseTimer"),
                "WA_OpaquePaintEvent": ("WidgetAttribute", "WA_OpaquePaintEvent"),
                "WA_SetCursor": ("WidgetAttribute", "WA_SetCursor"),
                "ScrollBarAlwaysOff": ("ScrollBarPolicy", "ScrollBarAlwaysOff"),
                "ScrollBarAsNeeded": ("ScrollBarPolicy", "ScrollBarAsNeeded"),
                "FramelessWindowHint": ("WindowType", "FramelessWindowHint"),
                "WindowStaysOnTopHint": ("WindowType", "WindowStaysOnTopHint"),
                "Tool": ("WindowType", "Tool"),
                "ToolTip": ("WindowType", "ToolTip"),
                "Dialog": ("WindowType", "Dialog"),
                "CustomContextMenu": ("ContextMenuPolicy", "CustomContextMenu"),
                "PreventContextMenu": ("ContextMenuPolicy", "PreventContextMenu"),
                "WA_TransparentForMouseEvents": ("WidgetAttribute", "WA_TransparentForMouseEvents"),
                "WA_TranslucentBackground": ("WidgetAttribute", "WA_TranslucentBackground"),
                "WA_StyledBackground": ("WidgetAttribute", "WA_StyledBackground"),
                "WA_ShowWithoutActivating": ("WidgetAttribute", "WA_ShowWithoutActivating"),
                "WA_NoSystemBackground": ("WidgetAttribute", "WA_NoSystemBackground"),
                "PointingHandCursor": ("CursorShape", "PointingHandCursor"),
                "ArrowCursor": ("CursorShape", "ArrowCursor"),
                "SizeFDiagCursor": ("CursorShape", "SizeFDiagCursor"),
                "SizeBDiagCursor": ("CursorShape", "SizeBDiagCursor"),
                "SizeVerCursor": ("CursorShape", "SizeVerCursor"),
                "SizeHorCursor": ("CursorShape", "SizeHorCursor"),
                "UserRole": ("ItemDataRole", "UserRole"),
                "Key_Escape": ("Key", "Key_Escape"),
                "ElideRight": ("TextElideMode", "ElideRight"),
                "transparent": ("GlobalColor", "transparent"),
            },
            QFrame: {"NoFrame": ("Shape", "NoFrame")},
            QAbstractItemView: {
                "NoSelection": ("SelectionMode", "NoSelection"),
                "SingleSelection": ("SelectionMode", "SingleSelection"),
                "SelectRows": ("SelectionBehavior", "SelectRows"),
                "NoEditTriggers": ("EditTrigger", "NoEditTriggers"),
                "ScrollPerPixel": ("ScrollMode", "ScrollPerPixel"),
            },
            QHeaderView: {
                "ResizeToContents": ("ResizeMode", "ResizeToContents"),
                "Stretch": ("ResizeMode", "Stretch"),
            },
            QSizePolicy: {
                "Expanding": ("Policy", "Expanding"),
                "Fixed": ("Policy", "Fixed"),
                "Preferred": ("Policy", "Preferred"),
                "Ignored": ("Policy", "Ignored"),
            },
            QEvent: {
                "Enter": ("Type", "Enter"), "Leave": ("Type", "Leave"),
                "KeyPress": ("Type", "KeyPress"), "MouseMove": ("Type", "MouseMove"),
                "Wheel": ("Type", "Wheel"),
                "MouseButtonPress": ("Type", "MouseButtonPress"),
                "MouseButtonRelease": ("Type", "MouseButtonRelease"),
                "Resize": ("Type", "Resize"),
                "WindowDeactivate": ("Type", "WindowDeactivate"),
                "WindowStateChange": ("Type", "WindowStateChange"),
            },
            QIcon: {
                "Normal": ("Mode", "Normal"), "Active": ("Mode", "Active"),
                "Selected": ("Mode", "Selected"),
                "Off": ("State", "Off"), "On": ("State", "On"),
            },
            QFont: {"Monospace": ("StyleHint", "Monospace")},
            QPainter: {"Antialiasing": ("RenderHint", "Antialiasing")},
            QMessageBox: {
                "Ok": ("StandardButton", "Ok"),
                "Information": ("Icon", "Information"),
                "Warning": ("Icon", "Warning"),
                "Critical": ("Icon", "Critical"),
            },
            QSystemTrayIcon: {
                "Trigger": ("ActivationReason", "Trigger"),
                "DoubleClick": ("ActivationReason", "DoubleClick"),
                "Information": ("MessageIcon", "Information"),
            },
            QPropertyAnimation: {"Running": ("State", "Running")},
            QDialog: {"Accepted": ("DialogCode", "Accepted")},
        }
        for cls, mapping in aliases.items():
            for flat, (scope, name) in mapping.items():
                if hasattr(cls, flat):
                    continue
                try:
                    setattr(cls, flat, getattr(getattr(cls, scope), name))
                except Exception:
                    pass

    _patch_pyqt6_enums()
    QT_BINDING = "PyQt6"

# 配色统一由 app.core.theme 令牌提供（design/tokens.css 的 Qt 镜像）
