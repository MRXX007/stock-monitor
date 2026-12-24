"""Qt 主题应用层：字体工具 + 全局 QSS 生成。

设计系统（design/tokens.css 的 Qt 镜像，令牌来自 app.core.theme）：
  - 表面层级：--bg → --surface-1 → --surface-2 → --surface-3；
  - 边框只用低透明度白色边框令牌，卡片靠表面色差 + 圆角 + 轻阴影；
  - 强调色统一低饱和 --accent，全局不使用高饱和原生蓝；
  - 浮层/弹窗/菜单：半透明深色玻璃 + 1px 半透明白边 + 顶部内高光 + 柔和阴影；
  - 表格内部保持清晰实底，去竖线、仅弱横线。
"""
from __future__ import annotations

from app.core.theme import FONT_MONO, FONT_SANS, RADIUS, SPACE, tokens
from app.qt_compat import QFont, QApplication

UI_FONT_STACK = FONT_SANS
MONO_STACK = FONT_MONO

# 字号令牌（QSS 像素）：与 FONT_SIZE(pt) 对应，避免散落的魔法数字
FS = {"xs": 10, "sm": 11, "base": 12, "md": 13, "lg": 15, "xl": 18}


def mono_font(size: int = 10, bold: bool = False) -> QFont:
    """等宽数字字体：保证价格/涨跌幅/成交量字符等宽，切换数据不抖动。"""
    f = QFont()
    try:
        f.setFamilies(["Consolas", "Courier New"])
    except Exception:
        f.setFamily("Consolas")
    f.setStyleHint(QFont.Monospace)
    f.setFixedPitch(True)
    f.setPointSize(max(7, int(size)))
    f.setBold(bool(bold))
    return f


def ui_font(size: int = 10, bold: bool = False) -> QFont:
    f = QFont()
    try:
        f.setFamilies(["MS Shell Dlg", "Microsoft YaHei UI", "Segoe UI"])
    except Exception:
        f.setFamily("MS Shell Dlg")
    f.setPointSize(max(7, int(size)))
    f.setBold(bool(bold))
    return f


def build_qss(t: dict) -> str:
    """根据令牌生成全局 QSS（表面层级 + 低饱和强调色 + 玻璃浮层）。"""
    s1, s2, s3, s4, s6, s8 = (SPACE["1"], SPACE["2"], SPACE["3"], SPACE["4"], SPACE["6"], SPACE["8"])
    r_sm, r_md, r_lg = RADIUS["sm"], RADIUS["md"], RADIUS["lg"]
    r_xl, r_2xl = RADIUS["xl"], RADIUS["2xl"]
    bd = t["border_rgba"]
    bd_s = t["border_rgba_strong"]
    dv = t["divider"]
    glass_bd = t["glass_border"]
    return f"""
    QWidget {{
        background: transparent;
        color: {t['foreground']};
        font-family: {FONT_SANS};
        font-size: {FS['sm']}px;
    }}
    QMainWindow, QDialog {{ background: {t['background']}; }}
    QDialog#libraModal {{
        background: transparent; border: none; border-radius: {r_2xl}px;
    }}
    QLabel {{ background: transparent; }}
    QToolTip {{
        background: {t['glass']}; color: {t['foreground']};
        border: 1px solid {glass_bd}; border-radius: {r_lg}px;
        padding: {s2}px {s3}px; font-size: {FS['xs']}px;
    }}

    /* ---- 主窗口外壳：背景 --bg，无硬边框 ---- */
    QWidget#central {{ background: {t['background']}; }}
    QFrame#shell {{ background: {t['background']}; border: none; border-radius: {r_lg}px; }}
    QFrame#titleBar {{
        background: {t['background']}; border: none; border-bottom: 1px solid {dv};
    }}
    QLabel#title {{ color: {t['foreground']}; font-size: {FS['md']}px; font-weight: 700; }}
    QLabel#brandTag {{ color: {t['muted_foreground']}; font-size: {FS['xs']}px; letter-spacing: 1px; }}
    QLabel#titleMeta {{ color: {t['muted_foreground']}; font-size: {FS['xs']}px; }}

    /* ---- 指数栏（单行横向滚动，隐藏滚动条，左右渐隐由自绘覆盖） ---- */
    QFrame#indexStrip {{ background: {t['surface_1']}; border: none; border-bottom: 1px solid {dv}; }}
    QScrollArea#indexScroll {{ background: {t['surface_1']}; border: none; }}
    QWidget#indexStripInner {{ background: {t['surface_1']}; }}
    QFrame#indexCell {{ background: transparent; border: none; }}
    QFrame#indexCell:hover {{ background: {t['card_hover']}; }}

    /* ---- 面板：表面色差 + 圆角 + 轻阴影，不堆线框 ---- */
    QFrame#watchPanel, QFrame#detailPanel, QFrame#sidePanel {{
        background: {t['surface_1']}; border: none; border-radius: {r_lg}px;
    }}
    QWidget#heatWrap {{ background: transparent; border: none; }}
    QFrame#panelHeader {{
        background: {t['surface_1']}; border: none; border-bottom: 1px solid {dv};
        border-top-left-radius: {r_lg}px; border-top-right-radius: {r_lg}px;
    }}
    /* ---- 自选分组切换栏：低饱和胶囊 + 中性数量徽标 ---- */
    QFrame#watchGroupBar {{
        background: {t['surface_1']}; border: none; border-bottom: 1px solid {dv};
        border-top-left-radius: {r_lg}px; border-top-right-radius: {r_lg}px;
    }}
    QScrollArea#watchGroupScroll {{ background: transparent; border: none; }}
    QWidget#watchGroupStrip {{ background: transparent; }}
    QFrame#watchGroupTab {{
        background: transparent; border: 1px solid transparent; border-radius: {r_lg}px;
    }}
    QFrame#watchGroupTab[active="true"] {{
        background: {t['accent_soft']}; border: 1px solid {t['primary']};
    }}
    QLabel#watchGroupName {{ color: {t['muted_foreground']}; font-size: {FS['sm']}px; }}
    QFrame#watchGroupTab[active="true"] QLabel#watchGroupName {{
        color: {t['foreground']}; font-weight: 600;
    }}
    QLabel#watchGroupBadge {{
        color: {t['muted_foreground']}; background: {t['surface_2']};
        border-radius: {r_md}px; padding: 0 5px; font-size: {FS['xs']}px;
    }}
    QPushButton#groupAddBtn {{
        background: transparent; color: {t['muted_foreground']}; border: none;
        border-radius: {r_md}px; font-size: {FS['base']}px; padding: 0;
    }}
    QPushButton#groupAddBtn:hover {{ background: {t['surface_2']}; color: {t['foreground']}; }}
    QFrame#watchFooter {{
        background: {t['surface_1']}; border: none; border-top: 1px solid {dv};
        border-bottom-left-radius: {r_lg}px; border-bottom-right-radius: {r_lg}px;
    }}
    QFrame#detailHeader {{
        background: {t['surface_1']}; border: none; border-bottom: 1px solid {dv};
        border-top-left-radius: {r_lg}px; border-top-right-radius: {r_lg}px;
    }}
    QFrame#statusBar {{ background: {t['background']}; border: none; border-top: 1px solid {dv}; }}
    QLabel#status {{ color: {t['muted_foreground']}; }}
    QFrame#vsep {{ background: {t['border_rgba_strong']}; max-width: 1px; min-width: 1px; }}
    QWidget#splitHandle {{ background: transparent; }}
    QLabel#placeholder {{ color: {t['muted_foreground']}; font-size: {FS['sm']}px; background: {t['surface_1']}; }}
    QFrame#emptyPanel {{ background: {t['surface_1']}; border: none; border-radius: {r_lg}px; }}
    QFrame#chartEmpty {{ background: transparent; border: none; }}

    /* ---- 按钮：primary / ghost 两档 + 兼容 secondary / mode / icon / danger ---- */
    QPushButton {{
        background: {t['surface_2']}; color: {t['foreground']};
        border: 1px solid transparent; border-radius: {r_md}px;
        padding: 0 {s4}px; font-size: {FS['sm']}px;
    }}
    QPushButton:hover {{ background: {t['surface_3']}; }}
    QPushButton:pressed {{ background: {t['surface_2']}; }}
    QPushButton:focus {{ border: 1px solid {t['primary']}; }}
    QPushButton:disabled {{ color: {t['muted']}; background: {t['surface_2']}; }}
    QPushButton#iconBtn {{
        background: transparent; color: {t['muted_foreground']}; border: 1px solid transparent;
        border-radius: {r_md}px; padding: 0; font-size: {FS['base']}px; min-height: 0;
    }}
    QPushButton#iconBtn:hover {{ color: {t['foreground']}; background: {t['surface_2']}; }}
    QPushButton#iconBtn:focus {{ border: 1px solid {t['primary']}; }}
    QPushButton#iconBtn:checked {{ color: {t['primary']}; background: {t['accent_soft']}; }}
    QPushButton#iconBtn[danger="true"]:hover {{ color: {t['up']}; background: {t['danger_hover']}; }}
    QPushButton#iconBtn[danger="true"]:checked {{ color: {t['up']}; }}
    QPushButton#modalClose {{
        background: transparent; color: {t['muted_foreground']};
        border: 1px solid transparent; border-radius: 15px;
        padding: 0; font-size: 20px; min-height: 0;
    }}
    QPushButton#modalClose:hover {{ color: {t['foreground']}; background: {t['surface_3']}; }}
    QPushButton#modalClose:pressed {{ background: {t['surface_2']}; }}
    QPushButton#ghostBtn {{
        background: transparent; color: {t['muted_foreground']};
        border: 1px solid transparent; border-radius: {r_md}px;
        padding: 0 {s4}px; font-size: {FS['sm']}px;
    }}
    QPushButton#ghostBtn:hover {{ color: {t['foreground']}; background: {t['surface_2']}; }}
    QPushButton#ghostBtn:focus {{ border: 1px solid {t['primary']}; }}
    QPushButton#primaryBtn {{
        background: {t['primary']}; color: {t['on_primary']};
        border: 1px solid transparent; border-radius: {r_md}px;
        padding: 0 {s4}px; font-weight: 600;
    }}
    QPushButton#primaryBtn:hover {{ background: {t['accent_hover']}; }}
    QPushButton#primaryBtn:focus {{ border: 1px solid {t['foreground']}; }}
    QPushButton#primaryBtn:disabled {{ background: {t['surface_3']}; color: {t['muted']}; }}
    QPushButton#dangerBtn {{
        background: transparent; color: {t['error']};
        border: 1px solid transparent; border-radius: {r_md}px; padding: 0 {s4}px;
    }}
    QPushButton#dangerBtn:hover {{ background: {t['danger_hover']}; }}
    QPushButton#modeBtn {{
        background: transparent; color: {t['muted_foreground']};
        border: none; border-radius: 999px;
        padding: 0; font-size: {FS['sm']}px; min-height: 0;
    }}
    QPushButton#modeBtn:hover {{ color: {t['foreground']}; background: transparent; }}
    QPushButton#modeBtn:checked {{ background: {t['primary']}; color: {t['on_primary']}; font-weight: 600; }}
    QPushButton#modeBtn:focus {{ border: 1px solid {t['foreground']}; }}
    QFrame#segCapsule {{ background: {t['surface_2']}; border: none; border-radius: 15px; }}
    /* 热力图 tab：中性胶囊高亮，不用亮蓝/蓝框 */
    QPushButton#heatTabBtn {{
        background: transparent; color: {t['muted_foreground']};
        border: none; border-radius: 12px;
        padding: 0 {s3}px; font-size: {FS['sm']}px; min-height: 0;
    }}
    QPushButton#heatTabBtn:hover {{ color: {t['foreground']}; background: {t['surface_2']}; }}
    QPushButton#heatTabBtn:checked {{
        color: {t['foreground']}; background: {t['surface_3']}; font-weight: 600;
    }}
    QPushButton#heatTabBtn:focus {{ border: 1px solid {t['border_rgba_strong']}; }}
    QPushButton#foldBtn {{
        background: transparent; color: {t['muted_foreground']};
        border: none; border-radius: {r_md}px; text-align: left;
        padding: {s1}px {s2}px; font-size: {FS['sm']}px; min-height: 26px;
    }}
    QPushButton#foldBtn:hover {{ color: {t['foreground']}; background: {t['surface_2']}; }}

    /* ---- 列表 / 自选表：去竖线，仅弱横线；行高亮由自绘承担 ---- */
    QListWidget {{ background: {t['surface_1']}; border: none; outline: 0; border-radius: {r_lg}px; }}
    QListWidget#quoteList {{ background: {t['surface_1']}; border: none; outline: 0; }}
    QListWidget#quoteList::item {{
        background: transparent; border: none; border-bottom: 1px solid {dv};
        padding: 0; margin: 0;
    }}
    QListWidget#quoteList::item:hover {{ background: transparent; }}
    QListWidget#quoteList::item:selected {{ background: transparent; color: {t['foreground']}; }}
    QListWidget#resultList {{
        background: {t['surface_1']}; border: none; border-radius: {r_md}px; outline: 0;
        padding: {s1}px;
    }}
    QListWidget#resultList::item {{
        background: transparent; border: none; border-bottom: 1px solid {dv};
        padding: {s2}px {s3}px; min-height: 24px; border-radius: {r_sm}px;
    }}
    QListWidget#resultList::item:hover {{ background: {t['surface_2']}; }}
    QListWidget#resultList::item:selected {{ background: {t['selected']}; color: {t['foreground']}; }}

    /* ---- 输入控件：高 36、圆角 8、内边距规范 ---- */
    QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
        background: {t['input']}; color: {t['foreground']};
        border: 1px solid {bd}; border-radius: {r_md}px;
        padding: 0 {s3}px; min-height: 34px;
        selection-background-color: {t['accent_soft']};
        selection-color: {t['foreground']};
        font-size: {FS['sm']}px;
    }}
    QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: {bd_s}; }}
    QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
        border: 1px solid {t['primary']};
    }}
    QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
        color: {t['muted']}; background: {t['surface_2']};
    }}
    QComboBox::drop-down {{ border: none; width: {s6}px; background: transparent; }}
    QComboBox::down-arrow {{ image: none; width: 0; height: 0; }}
    QComboBox QAbstractItemView {{
        background: {t['surface_2']}; color: {t['foreground']};
        border: 1px solid {glass_bd}; border-radius: {r_lg}px;
        selection-background-color: {t['selected']};
        outline: 0; padding: {s1}px;
    }}
    QSpinBox::up-button, QDoubleSpinBox::up-button {{
        subcontrol-origin: border; subcontrol-position: top right; width: 22px;
        border: none; background: transparent; margin: 2px 2px 0 0;
    }}
    QSpinBox::down-button, QDoubleSpinBox::down-button {{
        subcontrol-origin: border; subcontrol-position: bottom right; width: 22px;
        border: none; background: transparent; margin: 0 2px 2px 0;
    }}
    QSpinBox::up-button:hover, QSpinBox::down-button:hover,
    QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{ background: {t['surface_3']}; border-radius: {r_sm}px; }}
    QSpinBox::up-arrow, QSpinBox::down-arrow,
    QDoubleSpinBox::up-arrow, QDoubleSpinBox::down-arrow {{ image: none; width: 0; height: 0; }}
    QCheckBox {{ color: {t['muted_foreground']}; spacing: {s2}px; background: transparent; }}
    QCheckBox::indicator {{
        width: 16px; height: 16px; border: 1px solid {bd_s};
        border-radius: {r_sm}px; background: {t['input']};
    }}
    QCheckBox::indicator:checked {{ background: {t['primary']}; border-color: {t['primary']}; }}
    QSlider::groove:horizontal {{ height: 4px; background: {t['surface_3']}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {t['primary']}; border-radius: 2px; }}
    QSlider::handle:horizontal {{
        background: {t['foreground']}; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px;
    }}
    QSlider::handle:horizontal:hover {{ background: {t['primary']}; }}
    QSlider#opacitySlider {{ min-height: 16px; }}
    QSlider#opacitySlider::groove:horizontal {{ height: 4px; background: {t['surface_3']}; border-radius: 2px; }}
    QSlider#opacitySlider::sub-page:horizontal {{ background: {t['primary']}; border-radius: 2px; }}
    QSlider#opacitySlider::handle:horizontal {{ background: {t['foreground']}; width: 12px; margin: -4px 0; border-radius: 6px; }}
    QSlider#opacitySlider::handle:horizontal:hover {{ background: {t['primary']}; }}
    QFrame#ghostOpacity {{
        background: {t['surface_2']}; border: 1px solid {t['border_rgba_strong']};
        border-radius: {r_lg}px;
    }}
    QSlider#ghostOpacitySlider {{ min-height: 16px; background: transparent; }}
    QSlider#ghostOpacitySlider::groove:horizontal {{ height: 4px; background: {t['surface_3']}; border-radius: 2px; }}
    QSlider#ghostOpacitySlider::sub-page:horizontal {{ background: {t['primary']}; border-radius: 2px; }}
    QSlider#ghostOpacitySlider::handle:horizontal {{ background: {t['foreground']}; width: 12px; margin: -4px 0; border-radius: 6px; }}

    /* ---- 要闻条 / 行情条 / 热力图 ---- */
    QWidget#newsTicker {{ background: {t['surface_1']}; border-top: 1px solid {dv}; }}
    QWidget#tickerBar {{ background: {t['surface_1']}; }}
    QFrame#heatHeader {{ background: transparent; border: none; }}
    QScrollArea#heatScroll {{ background: {t['surface_1']}; border: none; }}
    QScrollArea#heatScroll > QWidget > QWidget {{ background: {t['surface_1']}; }}

    /* ---- 表格：去竖线、弱横线、固定表头、清晰实底 ---- */
    QTableWidget {{
        background: {t['surface_1']}; alternate-background-color: {t['row_alt']};
        color: {t['foreground']}; border: none; border-radius: {r_md}px;
        gridline-color: transparent; font-size: {FS['sm']}px; outline: 0;
        selection-background-color: {t['selected']}; selection-color: {t['foreground']};
    }}
    QTableWidget::item {{ padding: 0 {s2}px; border: none; border-bottom: 1px solid {dv}; }}
    QTableWidget::item:selected {{ background: {t['selected']}; color: {t['foreground']}; }}
    QHeaderView {{ background: transparent; border: none; }}
    QHeaderView::section {{
        background: {t['surface_2']}; color: {t['muted_foreground']};
        border: none; border-bottom: 1px solid {bd};
        border-right: none; padding: 0 {s2}px; font-size: {FS['xs']}px;
        font-weight: 600; min-height: 32px;
    }}
    QTableCornerButton::section {{ background: {t['surface_2']}; border: none; }}
    QLabel#tableEmpty {{
        color: {t['muted_foreground']}; font-size: {FS['sm']}px; background: transparent;
    }}
    QGroupBox {{
        background: {t['surface_2']}; border: none; border-radius: {r_lg}px;
        margin-top: {s3}px; padding: {s4}px {s3}px {s3}px {s3}px;
        color: {t['foreground']}; font-size: {FS['sm']}px;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin; left: {s3}px; padding: 0 {s1}px;
        color: {t['muted_foreground']}; font-size: {FS['xs']}px;
    }}

    /* ---- 菜单 / 玻璃浮层 ---- */
    QMenu {{
        background: {t['glass_strong']}; color: {t['foreground']};
        border: 1px solid {glass_bd}; border-radius: {r_lg}px; padding: {s1}px {s2}px;
    }}
    QMenu::item {{ padding: {s2}px {s4}px {s2}px {s3}px; border-radius: {r_md}px; }}
    QMenu::item:selected {{ background: {t['surface_3']}; }}
    QMenu::separator {{ height: 1px; background: {dv}; margin: {s1}px {s2}px; }}
    QMenu::indicator {{ width: 12px; height: 12px; }}
    QFrame#popoverCard, QFrame#sectorTip {{
        background: {t['surface_2']}; border: 1px solid {t['border_rgba_strong']};
        border-radius: {r_lg}px;
    }}

    /* ---- 细滚动条（中性 thumb，去掉原生粗灰条） ---- */
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
    QScrollBar::handle:vertical {{
        background: {t['scroll_thumb']}; min-height: 24px; border-radius: 4px; margin: 2px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {t['muted_foreground']}; }}
    QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0; }}
    QScrollBar::handle:horizontal {{
        background: {t['scroll_thumb']}; min-width: 24px; border-radius: 4px; margin: 2px;
    }}
    QScrollBar::handle:horizontal:hover {{ background: {t['muted_foreground']}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; background: transparent; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QAbstractScrollArea::corner {{ background: transparent; }}
    QScrollArea {{ background: transparent; border: none; }}
    QScrollArea#settingsScroll, QScrollArea#glassScroll {{ background: transparent; border: none; }}
    QScrollArea#settingsScroll > QWidget > QWidget,
    QScrollArea#glassScroll > QWidget > QWidget {{ background: transparent; }}

    /* ---- 对话框内部（Modal 玻璃表面 + 清晰控件） ---- */
    QLabel#dlgTitle {{ color: {t['foreground']}; font-size: {FS['lg']}px; font-weight: 700; }}
    QLabel#dlgSub {{ color: {t['muted_foreground']}; font-size: {FS['sm']}px; }}
    QLabel#secTitle {{ color: {t['muted_foreground']}; font-size: {FS['xs']}px; font-weight: 600; letter-spacing: 0.5px; }}
    QLabel#groupTitle {{ color: {t['foreground']}; font-size: {FS['base']}px; font-weight: 600; }}
    QLabel#subInfo {{ color: {t['muted_foreground']}; font-size: {FS['xs']}px; }}
    QLabel#rowLabel {{ color: {t['muted_foreground']}; font-size: {FS['sm']}px; }}
    QLabel#errText {{ color: {t['error']}; font-size: {FS['xs']}px; }}
    QLabel#okText {{ color: {t['down']}; font-size: {FS['xs']}px; }}
    QLabel#txtBody {{ color: {t['muted_foreground']}; font-size: {FS['sm']}px; line-height: 150%; }}
    QFrame#settingsGroup {{ background: {t['surface_2']}; border: none; border-radius: {r_lg}px; }}
    QFrame#settingsFooter {{ background: transparent; border: none; border-top: 1px solid {dv}; }}
    QFrame#statCard {{ background: {t['surface_2']}; border: none; border-radius: {r_lg}px; }}
    QFrame#statCard[tone="up"] {{ background: {t['up_soft']}; }}
    QFrame#statCard[tone="down"] {{ background: {t['down_soft']}; }}
    QLabel#statVal {{ color: {t['foreground']}; font-size: 22px; font-weight: 700; }}
    QLabel#statVal[tone="up"] {{ color: {t['up_light']}; }}
    QLabel#statVal[tone="down"] {{ color: {t['down_light']}; }}
    QLabel#statCap {{ color: {t['muted_foreground']}; font-size: {FS['xs']}px; }}
    QLabel#chipLabel {{
        background: {t['surface_3']}; color: {t['foreground']};
        border-radius: 13px; padding: 5px 10px; font-size: {FS['xs']}px;
    }}
    QLabel#pctChip {{ border-radius: 12px; }}
    QMessageBox {{ background: {t['surface_1']}; }}
    QMessageBox QLabel {{ color: {t['foreground']}; }}
    """


MINIMAL_QSS = """
QWidget {{ background: transparent; color: {fg}; font-family: {sans}; font-size: 11px; }}
QMainWindow, QDialog {{ background: {bg}; }}
QFrame#shell {{ background: {bg}; border: none; }}
"""


def apply_theme(app: QApplication | None = None, full: bool = True) -> dict:
    """把当前配色令牌应用到整个 QApplication（含对话框、菜单、提示）。

    full=False 时只设置最小骨架样式，供启动阶段使用：
    完整 16KB QSS 对整棵控件树抛光需数百 ms，放到首帧后再套用。
    """
    t = tokens()
    inst = app or QApplication.instance()
    if inst is not None:
        if full:
            inst.setStyleSheet(build_qss(t))
        else:
            inst.setStyleSheet(MINIMAL_QSS.format(
                fg=t["foreground"], bg=t["background"], sans=FONT_SANS))
    return t


# ---------- 全局透明度 ----------
# 主窗透明度不止作用于主窗：设置弹窗、应用内菜单、悬浮卡等顶层窗口同步跟随。
_GLOBAL_OPACITY = 0.94


def window_opacity() -> float:
    """当前全局透明度（供悬浮卡淡入动画作为目标值）。"""
    return max(0.0, min(1.0, float(_GLOBAL_OPACITY)))


def apply_global_opacity(value: float) -> float:
    """把透明度应用到所有顶层窗口；ghostOpacity 滑块与主窗自身除外。"""
    global _GLOBAL_OPACITY
    _GLOBAL_OPACITY = max(0.0, min(1.0, float(value)))
    inst = QApplication.instance()
    if inst is None:
        return _GLOBAL_OPACITY
    for w in inst.topLevelWidgets():
        try:
            if w.objectName() == "ghostOpacity":
                continue
            fn = getattr(w, "apply_global_opacity", None)
            if callable(fn):
                fn(_GLOBAL_OPACITY)
            else:
                w.setWindowOpacity(_GLOBAL_OPACITY)
        except Exception:
            pass
    return _GLOBAL_OPACITY
