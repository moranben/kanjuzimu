# -*- coding: utf-8 -*-
"""置顶双语字幕悬浮窗：英文在上，中文在下，可拖动、可关闭。"""

from PyQt6.QtCore import Qt, pyqtSignal, QObject, QPointF, QEvent, QRectF, QTimer, QPoint
from PyQt6.QtGui import (
    QFont, QPainter, QColor, QPen, QBrush, QPainterPath, QTextLayout, QTextOption,
    QAction, QActionGroup,
)
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QPushButton, QHBoxLayout, QLayout, QSlider,
    QMessageBox, QSpinBox, QAbstractSpinBox, QDialog, QApplication,
    QMenu, QWidgetAction,
)
import webbrowser

import config as cfg
import settings


class OutlineLabel(QLabel):
    """带黑色描边的文字标签。

    底色可以拉到接近全透明，白字直接压在明亮画面上会糊成一片，加一圈黑色
    描边后无论底下是雪景还是夜景都能读。

    实现要点：先按 QLabel 相同的换行规则算出每行文字轮廓，用加粗黑笔描一遍，
    再交给 QLabel 自己把白字画上去覆盖住内部。这样既不动 QLabel 的排版逻辑
    （wordWrap、垂直居中、sizeHint 全部照旧），又只多出外圈那一层黑边。
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setWordWrap(True)
        # 笔宽 2×外扩量：画路径时描边是沿轮廓向两侧各扩一半
        self.outline_width = 3.0
        self.outline_color = QColor(0, 0, 0, 235)

    def _text_path(self) -> QPainterPath:
        """按当前宽度换行，返回整段文字的轮廓路径。"""
        path = QPainterPath()
        text = self.text()
        if not text:
            return path

        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout = QTextLayout(text, self.font())
        layout.setTextOption(option)

        width = self.contentsRect().width()
        layout.beginLayout()
        y = 0.0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            line.setPosition(QPointF(0, y))
            y += line.height()
        layout.endLayout()

        # QLabel 默认垂直居中，描边必须跟着偏移，否则会整体偏上
        offset_y = (self.contentsRect().height() - y) / 2.0

        for i in range(layout.lineCount()):
            line = layout.lineAt(i)
            start = line.textStart()
            seg = text[start:start + line.textLength()].replace("\n", "")
            if not seg.strip():
                continue
            base = line.position() + QPointF(0, offset_y + line.ascent())
            path.addText(base, self.font(), seg)
        return path

    def paintEvent(self, event):
        if self.text().strip():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(self.outline_color, self.outline_width)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(self._text_path())
            painter.end()
        super().paintEvent(event)


class HistoryView(QWidget):
    """可滚动的字幕列表：最新一条贴底，向上滚轮查看更早的内容。

    没有用 QLabel 堆布局，而是自己用 QPainter 画。原因是每条字幕的高度随换行
    变化，用布局很难算准视口高度；自绘还能做像素级滚动和右侧的位置条，让"现在
    看到的是哪一段"一目了然。
    """

    ENTRY_GAP = 3          # 同一条里英文与中文的间距
    ENTRY_SPACING = 12     # 两条字幕之间的间距

    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []          # [(原文, 译文), ...]
        self.scroll = 0            # 距底部的像素偏移，0 表示贴在最新一条
        self._items = []           # 排版缓存
        self._width = cfg.WINDOW_WIDTH - 28
        self._en_font = QFont("Microsoft YaHei", cfg.EN_FONT_SIZE)
        self._zh_font = QFont("Microsoft YaHei", cfg.ZH_FONT_SIZE)
        self._en_color = QColor("#dfe7f0")
        self._zh_color = QColor("#ffffff")
        self._outline_color = QColor(0, 0, 0, 235)

    # ---------- 对外接口 ----------

    def set_available_width(self, width: int):
        """文字可用宽度变化时重排。"""
        width = max(120, int(width))
        if width != self._width:
            self._width = width
            self._rebuild()

    def set_entries(self, entries):
        """整体替换内容。

        停在最新时自动贴底；正在回看时把偏移一起推上去，让视口停在原来那段
        文字上——否则新字幕顶进来，正在读的那句会往下滑走。
        """
        before = self._content_height()
        self.entries = list(entries)
        self._rebuild()
        if self.scroll > 0:
            self.scroll += max(0.0, self._content_height() - before)
        self.scroll = max(0, min(self.scroll, self.max_scroll()))
        self.update()

    def max_scroll(self) -> int:
        """最多能往上滚多少像素。"""
        return max(0, self._content_height() - self._viewport_height())

    def following(self) -> bool:
        """是否停在最新一条。"""
        return self.scroll <= 0

    def desired_height(self) -> int:
        """窗口应当给这块区域多高。"""
        if not self._items:
            return int(self._en_font.pointSize() * 2.4)
        return min(self._content_height(), self._cap_height())

    def scroll_by(self, delta: int):
        """按滚轮增量滚动，返回是否真的动了。"""
        limit = self.max_scroll()
        if limit <= 0:
            return False
        before = self.scroll
        self.scroll = max(0, min(self.scroll + delta, limit))
        if self.scroll != before:
            self.update()
        return self.scroll != before

    # ---------- 排版 ----------

    @staticmethod
    def _layout_text(text: str, font: QFont, width: int):
        """按宽度折行，返回 (layout, 总高)。"""
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout = QTextLayout(text, font)
        layout.setTextOption(option)
        layout.beginLayout()
        y = 0.0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            line.setPosition(QPointF(0, y))
            y += line.height()
        layout.endLayout()
        return layout, y

    def _rebuild(self):
        self._items = []
        for english, chinese in self.entries:
            en_lay, en_h = self._layout_text(english, self._en_font, self._width)
            zh_lay, zh_h = (self._layout_text(chinese, self._zh_font, self._width)
                            if chinese else (None, 0.0))
            self._items.append((english, en_lay, en_h, chinese, zh_lay, zh_h))

    def _entry_height(self, item) -> float:
        return item[2] + (self.ENTRY_GAP + item[5] if item[4] else 0)

    def _content_height(self) -> float:
        if not self._items:
            return 0.0
        total = sum(self._entry_height(i) for i in self._items)
        return total + self.ENTRY_SPACING * (len(self._items) - 1)

    def _cap_height(self) -> float:
        """最多显示 HISTORY_VISIBLE 条时的高度。"""
        count = min(len(self._items), cfg.HISTORY_VISIBLE)
        picked = self._items[-count:]
        total = sum(self._entry_height(i) for i in picked)
        return total + self.ENTRY_SPACING * (count - 1)

    def _viewport_height(self) -> float:
        return min(self._content_height(), self._cap_height())

    # ---------- 绘制 ----------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if not self._items:
            painter.setFont(self._en_font)
            painter.setPen(QColor("#8b95a3"))
            painter.drawText(
                QRectF(0, 0, self._width, self.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                "等待音频...")
            painter.end()
            return

        # scroll 是"距内容底部的距离"：为 0 时内容底部贴住视口底部，
        # 往上滚则整块内容下移，所以这里要加而不是减
        bottom = self.height() + self.scroll
        for item in reversed(self._items):
            english, en_lay, en_h, chinese, zh_lay, zh_h = item
            top = bottom - self._entry_height(item)
            if top < self.height():
                self._paint_text(painter, english, en_lay, 0, top,
                                 self._en_font, self._en_color, 3.0)
                if zh_lay is not None:
                    self._paint_text(painter, chinese, zh_lay, 0,
                                     top + en_h + self.ENTRY_GAP,
                                     self._zh_font, self._zh_color, 3.5)
            bottom = top - self.ENTRY_SPACING
            if bottom < 0:
                break

        self._paint_position_bar(painter)
        painter.end()

    def _paint_text(self, painter, text, layout, x, y, font, color, outline_width):
        """先描黑边再画正文，和 OutlineLabel 保持同样的观感。"""
        painter.save()
        painter.translate(x, y)
        path = QPainterPath()
        for i in range(layout.lineCount()):
            line = layout.lineAt(i)
            start = line.textStart()
            seg = text[start:start + line.textLength()].replace("\n", "")
            if seg.strip():
                path.addText(line.position() + QPointF(0, line.ascent()), font, seg)
        if not path.isEmpty():
            pen = QPen(self._outline_color, outline_width)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        painter.setPen(color)
        layout.draw(painter, QPointF(0, 0))
        painter.restore()

    def _paint_position_bar(self, painter):
        """右侧细条：长度表示可见范围，位置表示当前在哪一段。

        先铺一层深色轨道再画白色滑块，否则在浅色画面上只剩一条白线看不见。
        """
        content = self._content_height()
        view = self._viewport_height()
        if content <= view + 1 or self.height() <= 0:
            return
        bar_x = self.width() - 4
        bar_h = max(18.0, self.height() * view / content)
        ratio = self.scroll / max(1.0, content - view)
        bar_y = (self.height() - bar_h) * (1.0 - ratio)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 90))
        painter.drawRoundedRect(QRectF(bar_x, 0, 3, self.height()), 1.5, 1.5)
        painter.setBrush(QColor(255, 255, 255, 200))
        painter.drawRoundedRect(QRectF(bar_x, bar_y, 3, bar_h), 1.5, 1.5)


class SubtitleBridge(QObject):
    """跨线程信号：工作线程发射，主线程更新界面。"""
    subtitle = pyqtSignal(str, str, object)
    status = pyqtSignal(str)
    lang_changed = pyqtSignal(str)
    device_changed = pyqtSignal(str)
    busy = pyqtSignal(bool)
    lang_label = pyqtSignal(str)
    device_label = pyqtSignal(str)
    ask_engine = pyqtSignal(str)
    engine_changed = pyqtSignal()
    engine_label = pyqtSignal(str)
    # 检查更新在后台线程完成，用 object 直接传发布信息字典
    update_ready = pyqtSignal(object)
    # 用户主动点「更新」按钮：请求检查 / 拿回结果（含失败原因）
    update_requested = pyqtSignal()
    update_checked = pyqtSignal(object)
    # 声音来源（扬声器/耳机等环回设备）切换
    audio_device_changed = pyqtSignal(str)
    audio_device_ready = pyqtSignal(str)

LANG_LABELS = {"en": "英", "ja": "日"}
# 计算设备的显示名（内部代码仍是 cpu / cuda，只影响界面文字）
_DEVICE_LABELS = {"cpu": "处理器", "cuda": "显卡"}


class SubtitleWindow(QWidget):
    """无边框、半透明、始终置顶的字幕窗口。"""

    def __init__(self):
        super().__init__()
        self.bridge = SubtitleBridge()
        self.bridge.subtitle.connect(self._set_text)
        self.bridge.status.connect(self._set_status)
        self.bridge.busy.connect(self.set_busy)
        self.bridge.lang_label.connect(self.set_language)
        self.bridge.device_label.connect(self.set_device)
        self.bridge.ask_engine.connect(self._on_ask_engine)
        self.bridge.engine_label.connect(self.set_engine_label)
        self.bridge.update_ready.connect(self.set_update_info)
        self.bridge.update_checked.connect(self._on_update_checked)
        self.bridge.audio_device_ready.connect(self.set_audio_device)
        self._drag_pos = None
        # 上次关掉前调过的界面参数（透明度/句长/语言/设备），没有记录则用 config 默认值
        self._ui = settings.ui_state()
        # 光恢复界面显示不够，必须写回全局配置，否则采集/识别仍用 config 默认值
        cfg.MAX_SPEECH_MS = self._ui["max_speech_sec"] * 1000
        cfg.MIN_SEGMENT_MS = self._ui["min_segment_sec"] * 1000
        self._lang = self._ui["lang"]
        self._device = self._ui["device"] or cfg.WHISPER_DEVICE
        self._audio_device = self._ui["audio_device"]
        self._available_devices = [("cpu", "处理器")]
        self._gpu_info = ""
        # 字幕历史：[(原文, 译文), ...]，_pending 记录回看期间又来了几条新字幕
        self._history = []
        # 与 _history 一一对应的条目标识；流式译文靠它替换同一条的草稿
        self._keys = []
        self._pending = 0
        # 状态行原文：发现新版本时要在它后面追加提示，不能把原状态丢了
        self._status_text = "就绪，等待音频..."
        # 待提示的新版本信息；为空表示没有更新
        self._update_info = None
        # 界面参数改动很密（拖滑块会连发几十次），攒一下再写盘
        self._ui_dirty = {}
        self._ui_timer = QTimer(self)
        self._ui_timer.setSingleShot(True)
        self._ui_timer.timeout.connect(self._flush_ui)
        self._init_ui()

    def _init_ui(self):
        self.setWindowTitle("美剧双语字幕")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._bg_alpha = self._alpha_for(self._ui["opacity"])
        self.setFixedWidth(cfg.WINDOW_WIDTH)
        self.setMinimumHeight(cfg.WINDOW_HEIGHT)
        self.setMaximumHeight(cfg.WINDOW_MAX_HEIGHT)
        self.resize(cfg.WINDOW_WIDTH, cfg.WINDOW_HEIGHT)

        # 底色与圆角边框由 paintEvent 绘制，这里必须保持 root 透明，
        # 否则会盖住自绘的底色，滑块就失去作用
        self.setStyleSheet(
            "QWidget#root { background: transparent; border: none; }"
            "QLabel#status { color: #cbd5e1; font-size: 11px; }"
            "QPushButton#close { color: #aaaaaa; background: transparent; border: none; font-size: 14px; }"
            "QPushButton#close:hover { color: #ffffff; }"
            # 12px 是为了中文按钮（本地/云端、处理器/显卡、英/日）不挤在一起，
            # 11px 时三个汉字的按钮会显得粘连
            "QPushButton#lang { color: #cfd8e3; background: #2a2f36; border: 1px solid #3a3a3a; "
            "border-radius: 5px; font-size: 12px; padding: 1px 8px; }"
            "QPushButton#lang:hover { background: #38414b; }"
            "QPushButton#device { color: #cfd8e3; background: #2a2f36; border: 1px solid #3a3a3a; "
            "border-radius: 5px; font-size: 12px; padding: 1px 9px; }"
            "QPushButton#device:hover { background: #38414b; }"
            "QPushButton#engine { color: #cfd8e3; background: #2a2f36; border: 1px solid #3a3a3a; "
            "border-radius: 5px; font-size: 12px; padding: 1px 9px; }"
            "QPushButton#engine:hover { background: #38414b; }"
            "QPushButton#settings { color: #cfd8e3; background: #2a2f36; border: 1px solid #3a3a3a; "
            "border-radius: 5px; font-size: 12px; padding: 1px 9px; }"
            "QPushButton#settings:hover { background: #38414b; }"
            "QMenu { background: #24272c; color: #e2e8f0; border: 1px solid #3a3f47; "
            "border-radius: 6px; padding: 4px; }"
            "QMenu::item { padding: 6px 12px; border-radius: 4px; }"
            "QMenu::item:selected { background: #38414b; }"
            "QMenu::separator { height: 1px; background: #3a3f47; margin: 4px 2px; }"
            "QWidget#opacityBox { background: rgba(0, 0, 0, 135); border-radius: 9px; }"
            "QWidget#lengthBox { background: rgba(0, 0, 0, 135); border-radius: 9px; }"
            "QSpinBox#length { color: #e2e8f0; background: transparent; border: none; "
            "font-size: 12px; font-family: 'Microsoft YaHei'; }"
            "QSpinBox#length:focus { color: #ffffff; }"
            "QWidget#histBox { background: rgba(0, 0, 0, 135); border-radius: 9px; }"
            "QLabel#hist { color: #f0c674; font-size: 12px; "
            "font-family: 'Microsoft YaHei'; }"
            "QLabel#opacity { color: #e2e8f0; font-size: 12px; font-family: 'Microsoft YaHei'; }"
            "QSlider::groove:horizontal { height: 4px; background: rgba(255, 255, 255, 70); "
            "border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: rgba(255, 255, 255, 200); border-radius: 2px; }"
            "QSlider::handle:horizontal { width: 10px; margin: -4px 0; "
            "border-radius: 5px; background: #ffffff; }"
            "QSlider::handle:horizontal:hover { background: #ffffff; }"
        )

        root = QWidget(self)
        root.setObjectName("root")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(16, 8, 12, 10)
        layout.setSpacing(4)
        # 让窗口高度由内容决定，长句换行时自动增高
        layout.setSizeConstraint(QLayout.SizeConstraint.SetDefaultConstraint)
        self._root_layout = layout

        top = QHBoxLayout()
        top.setSpacing(6)
        # 底色滑块：只调背景透明度，文字与控件保持实色，拖动即时生效
        # 整组控件垫一层深色胶囊，否则白画面下浅色标签和滑块会彻底消失
        init_op = self._ui["opacity"]
        self.opacity_box = QWidget()
        self.opacity_box.setObjectName("opacityBox")
        self.opacity_box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        box_lay = QHBoxLayout(self.opacity_box)
        box_lay.setContentsMargins(8, 2, 8, 2)
        box_lay.setSpacing(6)
        self.opacity_caption = QLabel("底色")
        self.opacity_caption.setObjectName("opacity")
        # 不给固定宽度会被横排压缩，两个字挤成一团
        self.opacity_caption.setFixedWidth(28)
        box_lay.addWidget(self.opacity_caption)
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(int(cfg.WINDOW_OPACITY_MIN * 100), 100)
        self.opacity_slider.setValue(init_op)
        self.opacity_slider.setFixedWidth(64)
        self.opacity_slider.setToolTip("拖动调整字幕底色透明度，不影响文字")
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        box_lay.addWidget(self.opacity_slider)
        self.opacity_value = QLabel("{}%".format(init_op))
        self.opacity_value.setObjectName("opacity")
        self.opacity_value.setFixedWidth(30)
        box_lay.addWidget(self.opacity_value)
        top.addWidget(self.opacity_box)

        # 句长：一段音频最长多少秒，超时强制切句。改大能减少切断在词中间，
        # 代价是这句字幕出现得更晚，所以放在界面上让用户自己权衡
        self.length_box = QWidget()
        self.length_box.setObjectName("lengthBox")
        self.length_box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        len_lay = QHBoxLayout(self.length_box)
        len_lay.setContentsMargins(8, 2, 8, 2)
        len_lay.setSpacing(4)
        self.length_caption = QLabel("句长")
        self.length_caption.setObjectName("opacity")
        self.length_caption.setFixedWidth(28)
        len_lay.addWidget(self.length_caption)
        self.length_spin = QSpinBox()
        self.length_spin.setObjectName("length")
        self.length_spin.setRange(cfg.MAX_SPEECH_SEC_MIN, cfg.MAX_SPEECH_SEC_MAX)
        init_sec = self._ui["max_speech_sec"]
        self.length_spin.setValue(init_sec)
        self.length_spin.setSuffix(" 秒")
        # 隐藏上下箭头，样式在深色胶囊里更好控；用键盘或滚轮调整
        self.length_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.length_spin.setFixedWidth(56)
        self.length_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.length_spin.setToolTip(
            "一段音频最长多少秒，超过就强制切句\n"
            "调小：字幕出得更快，但长句会被切碎\n"
            "调大：句子更完整，但字幕出现更晚")
        self.length_spin.valueChanged.connect(self._on_length_changed)
        len_lay.addWidget(self.length_spin)
        # 句长不再常驻顶栏，收进「设置」菜单（控件本身复用，回调不变）

        # 最短段时长：静音判句也要凑够这么长才切，让 Whisper 看到更多上下文
        self.min_segment_box = QWidget()
        self.min_segment_box.setObjectName("lengthBox")
        self.min_segment_box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        min_lay = QHBoxLayout(self.min_segment_box)
        min_lay.setContentsMargins(8, 2, 8, 2)
        min_lay.setSpacing(4)
        self.min_segment_caption = QLabel("最短段")
        self.min_segment_caption.setObjectName("opacity")
        self.min_segment_caption.setFixedWidth(42)
        min_lay.addWidget(self.min_segment_caption)
        self.min_segment_spin = QSpinBox()
        self.min_segment_spin.setObjectName("length")
        self.min_segment_spin.setRange(cfg.MIN_SEGMENT_SEC_MIN, cfg.MIN_SEGMENT_SEC_MAX)
        self.min_segment_spin.setValue(self._ui["min_segment_sec"])
        self.min_segment_spin.setSuffix(" 秒")
        self.min_segment_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.min_segment_spin.setFixedWidth(56)
        self.min_segment_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.min_segment_spin.setToolTip(
            "静音判句也要凑够这么长才切句\n"
            "调大：句子更完整、专名更准，但字幕出得更晚\n"
            "超过「句长」时仍以句长为准")
        self.min_segment_spin.valueChanged.connect(self._on_min_segment_changed)
        min_lay.addWidget(self.min_segment_spin)

        # 翻看历史时才出现，显示当前位置和期间进来的新字幕条数。
        # 外层容器负责半透明底，标签只画文字——标签自己带背景时文字会发糊
        self.hist_box = QWidget()
        self.hist_box.setObjectName("histBox")
        self.hist_box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        hist_lay = QHBoxLayout(self.hist_box)
        hist_lay.setContentsMargins(8, 1, 8, 1)
        hist_lay.setSpacing(0)
        self.hist_label = QLabel("")
        self.hist_label.setObjectName("hist")
        hist_lay.addWidget(self.hist_label)
        self.hist_box.setVisible(False)
        top.addWidget(self.hist_box)
        top.addStretch(1)
        self.engine_btn = QPushButton("本地")
        self.engine_btn.setObjectName("engine")
        self.engine_btn.setToolTip("配置翻译引擎：本地模型 / 云端服务商")
        self.engine_btn.clicked.connect(self._open_translate_settings)
        # 模型选择同样收进设置菜单，顶栏不再常驻
        self.device_btn = QPushButton("处理器")
        self.device_btn.setObjectName("device")
        self.device_btn.setToolTip("点击切换计算设备：处理器 / 显卡")
        self.device_btn.setEnabled(False)
        self.device_btn.clicked.connect(self._toggle_device)
        top.addWidget(self.device_btn)
        self.lang_btn = QPushButton(LANG_LABELS.get(self._lang, "英"))
        self.lang_btn.setObjectName("lang")
        self.lang_btn.setToolTip("点击切换 英译中 / 日译中")
        self.lang_btn.clicked.connect(self._toggle_language)
        top.addWidget(self.lang_btn)
        self.update_btn = QPushButton("更新")
        self.update_btn.setObjectName("update")
        self.update_btn.setToolTip("检查 GitHub 上是否有新版本")
        self.update_btn.clicked.connect(self._on_update_clicked)
        # 检查更新收进设置菜单

        # 三项设置共用一个入口；菜单里放句长控件、模型设置与检查更新
        self.settings_menu = QMenu(self)
        self.settings_menu.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.engine_menu_label = QAction("模型：本地")
        self.engine_menu_label.setEnabled(False)
        self.settings_menu.addAction(self.engine_menu_label)
        self.settings_menu.addSeparator()
        # 声音来源：每次展开时重新枚举，耳机插拔后不用重启程序就能看到
        self.audio_menu = self.settings_menu.addMenu("声音来源")
        self.audio_menu.aboutToShow.connect(self._refresh_audio_menu)
        self.length_action = QWidgetAction(self.settings_menu)
        self.length_action.setDefaultWidget(self.length_box)
        self.settings_menu.addAction(self.length_action)
        self.min_segment_action = QWidgetAction(self.settings_menu)
        self.min_segment_action.setDefaultWidget(self.min_segment_box)
        self.settings_menu.addAction(self.min_segment_action)
        self.model_action = QAction("模型设置…")
        self.model_action.triggered.connect(self._open_translate_settings)
        self.settings_menu.addAction(self.model_action)
        self.update_action = QAction("检查更新")
        self.update_action.triggered.connect(self._on_update_clicked)
        self.settings_menu.addAction(self.update_action)
        self.settings_btn = QPushButton("设置")
        self.settings_btn.setObjectName("settings")
        self.settings_btn.setToolTip("句长 / 模型选择 / 检查更新")
        self.settings_btn.clicked.connect(self._open_settings_menu)
        top.addWidget(self.settings_btn)

        self.close_btn = QPushButton("×")
        self.close_btn.setObjectName("close")
        self.close_btn.setFixedSize(20, 20)
        self.close_btn.clicked.connect(self.close)
        top.addWidget(self.close_btn)
        layout.addLayout(top)

        self.history_view = HistoryView()
        layout.addWidget(self.history_view)

        self.status_label = OutlineLabel("就绪，等待音频...")
        self.status_label.setObjectName("status")
        self.status_label.setFont(QFont("Microsoft YaHei", 9))
        self.status_label.outline_width = 2.0
        layout.addWidget(self.status_label)
        # 底部占位吸收富余高度，避免多余空间被均分到状态行
        layout.addStretch(1)

        # 滚轮事件不会从子控件自动冒泡到窗口，这里显式转发，
        # 否则鼠标停在字幕文字上就翻不了历史（滑块与输入框保留自己的滚轮行为）
        for target in (root, self.history_view, self.status_label,
                       self.hist_box, self.hist_label):
            target.installEventFilter(self)

    def closeEvent(self, event):
        """关闭字幕窗即退出整个程序。

        主窗口是 Tool 类型，不带 WA_QuitOnClose，所以不能依赖「关掉最后一个窗口
        自动退出」那套默认逻辑（它会误判对话框为最后一个窗口）。程序里已关闭该
        自动行为，这里显式退出，保证点 × 后进程真正结束、资源得到清理。
        """
        super().closeEvent(event)
        QApplication.quit()

    def show_subtitle(self, english: str, chinese: str, key=None):
        """供工作线程调用，线程安全地更新字幕。

        key 相同的多次调用会替换同一条字幕，用于流式译文逐字成稿。
        """
        self.bridge.subtitle.emit(english, chinese, key)

    def show_status(self, text: str):
        """供工作线程调用，更新当前处理状态。"""
        self.bridge.status.emit(text)

    def prompt_engine_install(self, reason: str):
        """供工作线程调用：翻译引擎缺失时弹窗引导安装。"""
        self.bridge.ask_engine.emit(reason)

    def _on_ask_engine(self, reason: str):
        """主线程弹窗，询问是否打开引擎下载页。"""
        box = QMessageBox(self)
        box.setWindowTitle("缺少翻译引擎")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("未检测到本地翻译引擎（Ollama）")
        box.setInformativeText(
            "{}\n\n现在去官网下载安装吗？装完重启本软件即可自动识别。\n"
            "不安装也能用：字幕照常显示原文，只是没有中文译文。".format(reason))
        box.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.Yes)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        box.raise_()
        if box.exec() == QMessageBox.StandardButton.Yes:
            webbrowser.open("https://ollama.com/download/windows")

    def _toggle_language(self):
        """点击语言按钮：在英译中与日译中之间切换。"""
        new_lang = "ja" if self._lang == "en" else "en"
        self.set_language(new_lang)
        self.bridge.lang_changed.emit(new_lang)
        self._queue_ui(lang=new_lang)

    def _open_translate_settings(self):
        """打开翻译引擎设置；配置有变化就通知工作线程重建翻译器。"""
        from settings_dialog import TranslateSettingsDialog
        dialog = TranslateSettingsDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.settings_changed():
            self.bridge.engine_changed.emit()

    def set_engine_label(self, text: str):
        """更新菜单里的引擎标识，让人一眼看到当前用的是本地还是云端。"""
        label = text or "本地"
        self.engine_btn.setText(label)
        self.engine_menu_label.setText("模型：" + label)

    def set_language(self, lang: str):
        """更新按钮显示的语言标记。"""
        self._lang = lang
        self.lang_btn.setText(LANG_LABELS.get(lang, "英"))

    def set_busy(self, busy: bool):
        """切换模型期间置灰按钮，避免重复点击。"""
        self.lang_btn.setEnabled(not busy)
        self.device_btn.setEnabled(not busy and len(self._available_devices) > 1)
        if busy:
            self.lang_btn.setText("...")

    def set_devices(self, devices, info: str):
        """由启动流程注入可用设备列表与检测说明。"""
        self._available_devices = devices
        self._gpu_info = info
        self.device_btn.setEnabled(len(devices) > 1)
        code = self._device if self._device in [d[0] for d in devices] else devices[0][0]
        self._device = code
        label = dict(devices).get(code, _DEVICE_LABELS.get(code, code))
        self.device_btn.setText(label)
        self.status_label.setToolTip(info)

    def _toggle_device(self):
        """点击设备按钮：在可用计算设备间循环。"""
        codes = [d[0] for d in self._available_devices]
        if len(codes) < 2:
            return
        idx = codes.index(self._device)
        new_device = codes[(idx + 1) % len(codes)]
        self._queue_ui(device=new_device)
        self.bridge.device_changed.emit(new_device)

    def set_device(self, device: str):
        """工作线程回写设备标签。"""
        self._device = device
        label = dict(self._available_devices).get(device, _DEVICE_LABELS.get(device, device))
        self.device_btn.setText(label)

    def _on_opacity_changed(self, value: int):
        """拖动滑块只改底色透明度，文字与控件始终实色。"""
        self._bg_alpha = self._alpha_for(value)
        self.opacity_value.setText("{}%".format(value))
        self.update()
        self._queue_ui(opacity=value)

    def _on_length_changed(self, seconds: int):
        """把句长上限写回配置。

        采集线程每处理一个音频块都会读一次 cfg.MAX_SPEECH_MS，所以这里改完
        立刻对下一句生效，不用重启。当前已累积的那一段若已超过新上限，
        下一轮判断就会直接切出去。
        """
        cfg.MAX_SPEECH_MS = seconds * 1000
        self._queue_ui(max_speech_sec=seconds)

    def _on_min_segment_changed(self, seconds: int):
        """最短段时长写回全局配置，采集线程下一句就按新值切句。"""
        cfg.MIN_SEGMENT_MS = seconds * 1000
        self._queue_ui(min_segment_sec=seconds)

    def _queue_ui(self, **kwargs):
        """攒一批界面参数改动，600ms 没有新改动再落盘。"""
        self._ui_dirty.update(kwargs)
        self._ui_timer.start(600)

    def _flush_ui(self):
        """把攒下来的界面参数写进配置文件。"""
        if not self._ui_dirty:
            return
        pending, self._ui_dirty = self._ui_dirty, {}
        settings.save_ui(**pending)

    @staticmethod
    def _alpha_for(value: int) -> int:
        """滑块档位换算成底色 alpha。

        Windows 的分层窗口按像素 alpha 做鼠标命中测试：alpha 为 0 的像素会让
        鼠标直接穿透到下层窗口，整个窗口就拖不动了。因此最低保留 1（1/255，
        肉眼完全看不出），保证字形之外的地方仍能接收鼠标拖动。
        """
        return max(1, int(round(value / 100.0 * 255)))

    def paintEvent(self, event):
        """自绘半透明底色与圆角边框，文字图层不受影响。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(0, 0, -1, -1)

        bg = QColor(cfg.WINDOW_BG_COLOR)
        bg.setAlpha(self._bg_alpha)
        # 底色接近全透明时边框一并淡出，否则会留下一圈孤立的框
        border = QColor(cfg.WINDOW_BORDER_COLOR)
        border.setAlpha(min(self._bg_alpha, 140))

        painter.setBrush(QBrush(bg))
        painter.setPen(QPen(border, 1))
        painter.drawRoundedRect(rect, 8, 8)
        painter.end()

    def _set_text(self, english: str, chinese: str, key=None):
        """收到新字幕：追加一条；key 相同则替换同一条的译文。

        流式译文会每 50ms 来一次，替换时不能当成新字幕——否则回看期间会
        疯狂累加"有 N 条新"，视图也跟着跳。
        """
        idx = -1
        if key is not None:
            for i, saved_key in enumerate(self._keys):
                if saved_key == key:
                    idx = i
                    break
        is_new = idx < 0

        if is_new:
            self._history.append((english, chinese))
            self._keys.append(key)
        else:
            self._history[idx] = (english, chinese)
        if len(self._history) > cfg.HISTORY_LIMIT:
            self._history = self._history[-cfg.HISTORY_LIMIT:]
            self._keys = self._keys[-cfg.HISTORY_LIMIT:]

        following = self.history_view.following()
        self.setFixedWidth(cfg.WINDOW_WIDTH)
        self.history_view.set_entries(self._history)
        if is_new and not following:
            self._pending += 1
        elif following:
            self._pending = 0
        self._fit_height()
        self.update()
        self._update_hist_label()

    def _update_hist_label(self):
        """回看历史时显示提示，回到最新就隐藏。"""
        if self.history_view.following():
            self.hist_box.setVisible(False)
            return
        text = "回看中"
        if self._pending:
            text += " · 有 {} 条新".format(self._pending)
        self.hist_label.setText(text)
        self.hist_box.setVisible(True)

    def eventFilter(self, obj, event):
        """把子控件的滚轮事件转给窗口处理。"""
        if event.type() == QEvent.Type.Wheel:
            self.wheelEvent(event)
            return True
        # 有新版本时，状态行当链接用：点一下看更新说明
        if (obj is self.status_label and self._update_info
                and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton):
            self._show_update_dialog()
            return True
        return super().eventFilter(obj, event)

    def wheelEvent(self, event):
        """滚轮上下滚动字幕：向上看更早的，向下回到最新。"""
        delta = event.angleDelta().y()
        if delta == 0:
            return
        step = int(delta / 120.0 * cfg.HISTORY_SCROLL_STEP)
        if step == 0:
            step = 1 if delta > 0 else -1
        self.history_view.scroll_by(step)
        if self.history_view.following():
            self._pending = 0
        self._update_hist_label()
        event.accept()

    def _fit_height(self):
        """按内容真实高度算窗口高度。

        adjustSize() 在这种「固定宽度 + 自动换行」的组合下会给偏大的值，
        窗口底部就空出一条底色带。这里直接按目标宽度自己算。
        """
        lay = self._root_layout
        m = lay.contentsMargins()
        avail = cfg.WINDOW_WIDTH - m.left() - m.right()

        # 滚动列表按可用宽度重排，再把它的高度钉死，交给布局按需分配
        self.history_view.set_available_width(avail)
        view_h = int(round(self.history_view.desired_height()))
        self.history_view.setFixedHeight(view_h)

        status_h = self.status_label.heightForWidth(avail)
        if status_h <= 0:
            status_h = self.status_label.sizeHint().height()

        parts = [
            max(self.opacity_box.sizeHint().height(),
                self.settings_btn.sizeHint().height(),
                self.hist_box.sizeHint().height()),
            view_h,
            status_h,
        ]
        total = (m.top() + m.bottom() + sum(parts)
                 + lay.spacing() * (len(parts) - 1))
        total = max(cfg.WINDOW_HEIGHT, min(total, cfg.WINDOW_MAX_HEIGHT))
        self.setFixedHeight(total)
        # 改完窗口高度立刻重排一次，否则子控件的几何要等下一轮事件循环才更新，
        # 这一帧就会把文字画在旧位置上（表现为状态行被窗口下边缘裁掉）
        lay.activate()

    def _set_status(self, text: str):
        """状态行更新；发现新版本时在末尾追加一句可点击的提示。

        更新提示不单独占一行，是因为状态行会被识别进度反复改写，
        这里每次重写都重新追加，提示才不会一闪而过。
        """
        self._status_text = text
        line = text
        if self._update_info:
            line = "{}　·　发现新版本 {}，点此查看".format(
                text, self._update_info.get("tag", ""))
        self.status_label.setText(line)
        self.update()

    def set_update_info(self, info):
        """后台线程查到新版本后回主线程：记下来并刷新状态行。"""
        if not info:
            return
        self._update_info = info
        self.status_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.status_label.setToolTip(
            "发现新版本 {}，点击查看更新内容\n{}".format(
                info.get("tag", ""), info.get("url", "")))
        self._set_status(self._status_text)
        print("[更新] 发现新版本 {}（当前 {}）".format(
            info.get("tag"), cfg.APP_VERSION))

    def _show_update_dialog(self):
        """点状态行弹出更新说明，可直接打开 GitHub 发布页。"""
        info = self._update_info
        if not info:
            return
        box = QMessageBox(self)
        box.setWindowTitle("发现新版本")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText("{} 已发布（当前 {}）".format(info.get("tag"), cfg.APP_VERSION))
        box.setInformativeText("{}\n\n发布页：{}".format(
            info.get("name") or "点「去下载」打开发布页",
            info.get("url") or cfg.UPDATE_PAGE))
        notes = (info.get("notes") or "").strip()
        if notes:
            box.setDetailedText(notes[:2000])
        go = box.addButton("去下载", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("稍后", QMessageBox.ButtonRole.RejectRole)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        box.raise_()
        box.exec()
        if box.clickedButton() is go:
            webbrowser.open(info.get("url") or cfg.UPDATE_PAGE)

    def _open_settings_menu(self):
        """在设置按钮下方弹出菜单；置顶窗口需要菜单也置顶才不会被盖住。"""
        pos = self.settings_btn.mapToGlobal(QPoint(0, self.settings_btn.height()))
        self.settings_menu.exec(pos)

    def _refresh_audio_menu(self):
        """展开子菜单时重新枚举环回设备，耳机插拔后也能看到。"""
        from audio_capture import AudioCapture

        self.audio_menu.clear()
        group = QActionGroup(self.audio_menu)
        group.setExclusive(True)
        try:
            devices = AudioCapture.list_loopback_devices()
        except Exception as exc:
            devices = []
            print("[声音来源] 枚举设备失败: {}".format(exc))
        if not devices:
            item = QAction("（未检测到环回设备）", self.audio_menu)
            item.setEnabled(False)
            self.audio_menu.addAction(item)
            return

        # 第一项对应空设备名：始终跟随系统当前默认输出设备
        default_item = QAction("跟随系统默认", self.audio_menu)
        default_item.setCheckable(True)
        default_item.setChecked(not self._audio_device)
        default_item.triggered.connect(
            lambda _checked=False: self._on_audio_device_picked(""))
        group.addAction(default_item)
        self.audio_menu.addAction(default_item)
        self.audio_menu.addSeparator()

        for info in devices:
            name = info["name"]
            item = QAction(name, self.audio_menu)
            item.setCheckable(True)
            item.setChecked(name == self._audio_device)
            item.triggered.connect(
                lambda _checked=False, dev=name: self._on_audio_device_picked(dev))
            group.addAction(item)
            self.audio_menu.addAction(item)

    def _on_audio_device_picked(self, name: str):
        """选中输出设备：记住选择，交给工作线程重开音频流。"""
        if name == self._audio_device:
            return
        self._audio_device = name
        self._queue_ui(audio_device=name)
        self.show_status("正在切换声音来源：{}…".format(name or "系统默认输出设备"))
        self.bridge.audio_device_changed.emit(name)

    def set_audio_device(self, name: str):
        """切换完成后回写实际打开的设备名（名字不匹配时会是默认设备）。"""
        if not name:
            return
        self._audio_device = name
        self.show_status("声音来源：" + name)
        print("[声音来源] 已切换为 {}".format(name))

    def _on_update_clicked(self):
        """主动检查更新：菜单项与按钮同时置灰，结果回来后恢复。"""
        self.update_btn.setEnabled(False)
        self.update_btn.setText("检查中")
        self.update_action.setEnabled(False)
        self.update_action.setText("检查中…")
        self.bridge.update_requested.emit()

    def _on_update_checked(self, payload):
        """手动检查的结果：有更新弹详情，没更新说明，失败说明原因。"""
        self.update_btn.setEnabled(True)
        self.update_btn.setText("更新")
        self.update_action.setEnabled(True)
        self.update_action.setText("检查更新")
        info = payload.get("info")
        error = payload.get("error", "")
        if info:
            self.set_update_info(info)
            self._show_update_dialog()
        elif error:
            QMessageBox.warning(self, "检查更新失败",
                                "无法连接 GitHub：{}".format(str(error)[:200]))
        else:
            QMessageBox.information(
                self, "检查更新", "当前已是最新版本 {}".format(cfg.APP_VERSION))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        event.accept()
