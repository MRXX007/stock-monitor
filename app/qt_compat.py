"""
Qt 兼容层：优先使用 PySide6，缺失时回退 PyQt5。
这样同一套代码可在两种绑定上运行，降低部署门槛。
"""
from __future__ import annotations

try:  # PySide6 (LGPL, 推荐)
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
except ImportError:  # PyQt5 回退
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

# 配色统一由 app.core.theme 令牌提供（design/tokens.css 的 Qt 镜像）
