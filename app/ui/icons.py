"""矢量图标集（QPainter 自绘，无外部资源）：按语义绘制，脱离文字也能看出作用。

统一 16px 视觉尺寸、1.5px 线宽；颜色只取设计令牌：
  Normal  --muted-foreground
  Active  --foreground（hover）
  On      --primary（选中/激活，如置顶）
"""
from __future__ import annotations

from app.core.theme import tokens
from app.qt_compat import (
    QIcon, QPixmap, QPainter, QPen, QBrush, QColor, Qt, QRectF, QPointF,
)

ICON_NAMES = (
    "heatmap", "stats", "settings", "pin", "tray", "close",
    "maximize", "restore",
    "add", "search", "chart", "alert", "info",
)


def _draw(p: QPainter, name: str, color: str) -> None:
    """在 16×16 逻辑坐标内绘制（painter 已放大 2 倍）。"""
    c = QColor(color)
    pen = QPen(c, 1.5)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    if name == "close":
        p.drawLine(QPointF(4, 4), QPointF(12, 12))
        p.drawLine(QPointF(12, 4), QPointF(4, 12))
    elif name == "maximize":
        # 最大化：单层方框
        p.drawRoundedRect(QRectF(3.2, 3.2, 9.6, 9.6), 1.4, 1.4)
    elif name == "restore":
        # 还原：前后叠放的两个方框
        p.drawRoundedRect(QRectF(5.4, 3.0, 7.6, 7.6), 1.2, 1.2)
        p.drawPolyline([QPointF(3.0, 5.6), QPointF(3.0, 13.0),
                        QPointF(10.4, 13.0), QPointF(10.4, 10.6)])
    elif name == "add":
        p.drawLine(QPointF(8, 3), QPointF(8, 13))
        p.drawLine(QPointF(3, 8), QPointF(13, 8))
    elif name == "search":
        p.drawEllipse(QRectF(2.5, 2.5, 8, 8))
        p.drawLine(QPointF(9, 9), QPointF(13.5, 13.5))
    elif name == "settings":
        # 齿轮：中心圆 + 8 个齿
        p.drawEllipse(QRectF(5.0, 5.0, 6.0, 6.0))
        import math
        for i in range(8):
            a = math.pi * 2 * i / 8
            x0 = 8 + 3.4 * math.cos(a)
            y0 = 8 + 3.4 * math.sin(a)
            x1 = 8 + 5.2 * math.cos(a)
            y1 = 8 + 5.2 * math.sin(a)
            p.drawLine(QPointF(x0, y0), QPointF(x1, y1))
    elif name == "stats":
        # 柱状图 + 上行趋势：算法提醒与成功率统计
        p.drawLine(QPointF(2.5, 13), QPointF(13.5, 13))
        p.drawLine(QPointF(4, 13), QPointF(4, 9))
        p.drawLine(QPointF(8, 13), QPointF(8, 6.5))
        p.drawLine(QPointF(12, 13), QPointF(12, 4.5))
        pen2 = QPen(c, 1.2)
        pen2.setCapStyle(Qt.RoundCap)
        p.setPen(pen2)
        p.drawPolyline([QPointF(2.5, 7.5), QPointF(6, 5), QPointF(8.5, 6.5), QPointF(13, 2.5)])
    elif name == "heatmap":
        # 2×2 热力网格：不同面积的方块
        p.drawRoundedRect(QRectF(2.5, 2.5, 5, 6.5), 1, 1)
        p.setBrush(QBrush(c))
        p.drawRoundedRect(QRectF(9.0, 2.5, 4.5, 3.5), 1, 1)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(9.0, 7.5, 4.5, 6.0), 1, 1)
        p.drawRoundedRect(QRectF(2.5, 10.5, 5, 3.0), 1, 1)
    elif name == "pin":
        # 图钉：钉帽 + 钉身 + 针尖（置顶/固定）
        p.drawRoundedRect(QRectF(4.5, 2.5, 7, 2.5), 1, 1)
        p.drawLine(QPointF(5.8, 5.0), QPointF(7.0, 9.0))
        p.drawLine(QPointF(10.2, 5.0), QPointF(9.0, 9.0))
        p.drawLine(QPointF(7.0, 9.0), QPointF(9.0, 9.0))
        p.drawLine(QPointF(8.0, 9.0), QPointF(8.0, 13.5))
    elif name == "tray":
        # 隐藏到托盘：向下箭头进入托盘
        p.drawLine(QPointF(8, 2.5), QPointF(8, 9))
        p.drawLine(QPointF(5.2, 6.4), QPointF(8, 9.2))
        p.drawLine(QPointF(10.8, 6.4), QPointF(8, 9.2))
        p.drawPolyline([QPointF(2.5, 9.5), QPointF(2.5, 13.0),
                        QPointF(13.5, 13.0), QPointF(13.5, 9.5)])
    elif name == "chart":
        # 分时走势：折线 + 坐标轴
        p.drawLine(QPointF(2.5, 2.5), QPointF(2.5, 13))
        p.drawLine(QPointF(2.5, 13), QPointF(13.5, 13))
        p.drawPolyline([QPointF(3.5, 10.0), QPointF(6.2, 6.5),
                        QPointF(8.5, 8.5), QPointF(11.0, 4.5), QPointF(13.0, 6.0)])
    elif name == "info":
        # 关于：圆环 + 信息 i
        p.drawEllipse(QRectF(2.5, 2.5, 11, 11))
        p.drawLine(QPointF(8, 7.2), QPointF(8, 11.2))
        p.setBrush(QBrush(c))
        p.drawEllipse(QRectF(7.2, 4.4, 1.6, 1.6))
        p.setBrush(Qt.NoBrush)
    elif name == "alert":
        # 铃铛：预警提醒
        p.drawRoundedRect(QRectF(4, 3.5, 8, 6.5), 3, 3)
        p.drawLine(QPointF(2.5, 11.0), QPointF(13.5, 11.0))
        p.drawLine(QPointF(8, 11.0), QPointF(8, 13.0))
    else:
        p.drawEllipse(QRectF(4, 4, 8, 8))


def _pixmap(name: str, color: str, size: int = 16) -> QPixmap:
    # 2x 逻辑像素渲染；按 size/16 缩放，保证任意尺寸图标都填满画布（不再只占左上角）
    side = max(8, int(size)) * 2
    pm = QPixmap(side, side)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(side / 16.0, side / 16.0)
    _draw(p, name, color)
    p.end()
    return pm


def make_icon(name: str, color: str | None = None, size: int = 16,
              active_color: str | None = None, on_color: str | None = None) -> QIcon:
    """生成带 Normal/Active/On 三态的 QIcon（默认读取令牌）。"""
    t = tokens()
    normal = color or t["muted_foreground"]
    active = active_color or t["foreground"]
    on = on_color or t["primary"]
    icon = QIcon()
    icon.addPixmap(_pixmap(name, normal, size), QIcon.Normal, QIcon.Off)
    icon.addPixmap(_pixmap(name, active, size), QIcon.Active, QIcon.Off)
    icon.addPixmap(_pixmap(name, normal, size), QIcon.Active, QIcon.On)
    icon.addPixmap(_pixmap(name, on, size), QIcon.Normal, QIcon.On)
    icon.addPixmap(_pixmap(name, on, size), QIcon.Selected, QIcon.On)
    return icon
