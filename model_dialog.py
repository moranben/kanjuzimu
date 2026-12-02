# -*- coding: utf-8 -*-
"""本地模型管理：查看已装模型、浏览 Ollama 官方库并下载、删除占空间的模型。

网络请求与下载都放在子线程里，界面通过信号回主线程更新，避免下载几个 GB 时界面卡死。
"""

import threading

from PyQt6.QtCore import Qt, pyqtSignal, QSize
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QComboBox, QPushButton, QProgressBar, QMessageBox,
    QApplication, QWidget,
)

import config as cfg
import ollama_catalog
import ollama_launcher

DIALOG_QSS = """
QDialog { background: #1b1d21; }
QLabel { color: #cfd8e3; font-size: 12px; }
QLabel#title { color: #ffffff; font-size: 13px; }
QLabel#hint { color: #8b95a3; font-size: 11px; }
QLineEdit, QComboBox {
    background: #24272c; color: #e2e8f0; border: 1px solid #3a3f47;
    border-radius: 5px; padding: 4px 6px; font-size: 12px;
}
QListWidget {
    background: #24272c; color: #dfe7f0; border: 1px solid #3a3f47;
    border-radius: 6px; font-size: 12px; outline: none;
}
QListWidget::item { padding: 5px 8px; }
QListWidget::item:selected { background: #38414b; color: #ffffff; }
QPushButton {
    background: #2a2f36; color: #cfd8e3; border: 1px solid #3a3f47;
    border-radius: 5px; padding: 5px 12px; font-size: 12px;
}
QPushButton:hover { background: #38414b; }
QPushButton:disabled { color: #6b7480; background: #1f2226; }
QPushButton#primary { background: #2f6f4f; border-color: #3d8a63; color: #ffffff; }
QPushButton#primary:hover { background: #38855e; }
QPushButton#primary:disabled { background: #24352c; color: #6b7480; border-color: #2f4a3b; }
QProgressBar {
    background: #24272c; border: 1px solid #3a3f47; border-radius: 4px;
    height: 8px; text-align: center; color: #cfd8e3; font-size: 10px;
}
QProgressBar::chunk { background: #3d8a63; border-radius: 3px; }
"""


class ModelManagerDialog(QDialog):
    """浏览 / 下载 / 删除本机 Ollama 模型。"""

    library_ready = pyqtSignal(list, str)
    tags_ready = pyqtSignal(list, str)
    pull_progress = pyqtSignal(int, int, str)
    pull_finished = pyqtSignal(bool, str)
    delete_finished = pyqtSignal(bool, str)

    def __init__(self, current_model: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("本地模型管理")
        self.setMinimumSize(760, 540)
        self.setStyleSheet(DIALOG_QSS)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        self._current = current_model or cfg.OLLAMA_MODEL
        self._chosen = ""
        self._library = []
        self._tags = []
        self._busy = False

        self._build_ui()
        self._wire_signals()
        self._reload_installed()
        self._load_library()

    # ---------- 界面 ----------

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 12)
        outer.setSpacing(8)

        tip = QLabel(
            "右边是 Ollama 官方库里的全部模型，选中后可挑参数版本下载到本机；"
            "下载完成会自动切换并使用。模型存放在本程序自己的目录，不影响你原有的 Ollama。")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        outer.addWidget(tip)

        body = QHBoxLayout()
        body.setSpacing(12)

        # 左：已安装
        left = QVBoxLayout()
        left.setSpacing(6)
        left_title = QLabel("已安装（本机）")
        left_title.setObjectName("title")
        left.addWidget(left_title)
        self.installed_list = QListWidget()
        self.installed_list.setMinimumWidth(260)
        left.addWidget(self.installed_list, 1)
        left_row = QHBoxLayout()
        self.use_btn = QPushButton("使用此模型")
        self.use_btn.setObjectName("primary")
        self.use_btn.clicked.connect(self._on_use_selected)
        left_row.addWidget(self.use_btn)
        self.delete_btn = QPushButton("删除")
        self.delete_btn.clicked.connect(self._on_delete)
        left_row.addWidget(self.delete_btn)
        left_row.addStretch(1)
        left.addLayout(left_row)
        body.addLayout(left, 1)

        # 右：在线库
        right = QVBoxLayout()
        right.setSpacing(6)
        right_title = QLabel("Ollama 官方库（可下载）")
        right_title.setObjectName("title")
        right.addWidget(right_title)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索模型名，例如 qwen、llama、gemma")
        self.search_edit.textChanged.connect(self._apply_filter)
        right.addWidget(self.search_edit)
        self.library_list = QListWidget()
        right.addWidget(self.library_list, 1)

        ver_row = QHBoxLayout()
        ver_row.setSpacing(6)
        ver_row.addWidget(QLabel("版本"))
        self.tag_combo = QComboBox()
        self.tag_combo.setMinimumWidth(150)
        ver_row.addWidget(self.tag_combo, 1)
        self.download_btn = QPushButton("下载并使用")
        self.download_btn.setObjectName("primary")
        self.download_btn.setEnabled(False)
        self.download_btn.clicked.connect(self._on_download)
        ver_row.addWidget(self.download_btn)
        right.addLayout(ver_row)
        body.addLayout(right, 1)

        outer.addLayout(body, 1)

        self.desc_label = QLabel("")
        self.desc_label.setObjectName("hint")
        self.desc_label.setWordWrap(True)
        self.desc_label.setMinimumHeight(32)
        outer.addWidget(self.desc_label)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        outer.addWidget(self.progress)

        bottom = QHBoxLayout()
        self.status = QLabel("")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        bottom.addWidget(self.status, 1)
        self.close_btn = QPushButton("关闭")
        self.close_btn.clicked.connect(self.reject)
        bottom.addWidget(self.close_btn)
        outer.addLayout(bottom)

    def _wire_signals(self):
        self.library_ready.connect(self._on_library_ready)
        self.tags_ready.connect(self._on_tags_ready)
        self.pull_progress.connect(self._on_pull_progress)
        self.pull_finished.connect(self._on_pull_finished)
        self.delete_finished.connect(self._on_delete_finished)
        self.library_list.currentItemChanged.connect(self._on_library_selected)
        self.installed_list.currentItemChanged.connect(self._on_installed_selected)

    # ---------- 数据加载 ----------

    def _reload_installed(self):
        self.installed_list.clear()
        models = ollama_launcher.list_models()
        if not models:
            item = QListWidgetItem("（未检测到已安装模型）")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.installed_list.addItem(item)
            return
        for name in sorted(models):
            text = name + ("   ← 当前使用" if name == self._current else "")
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setSizeHint(QSize(0, 26))
            self.installed_list.addItem(item)

    def _load_library(self):
        self.status.setText("正在获取官方模型清单…")

        def work():
            names, note = ollama_catalog.fetch_library()
            self.library_ready.emit(names, note)

        threading.Thread(target=work, daemon=True).start()

    def _on_library_ready(self, names, note):
        self._library = names
        self._apply_filter()
        self.status.setText(note)

    def _apply_filter(self):
        keyword = self.search_edit.text().strip().lower()
        self.library_list.clear()
        for name in self._library:
            if keyword and keyword not in name.lower():
                continue
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setSizeHint(QSize(0, 26))
            self.library_list.addItem(item)

    def _on_library_selected(self, current, _previous):
        if current is None:
            return
        name = current.data(Qt.ItemDataRole.UserRole)
        if not name:
            return
        self.tag_combo.clear()
        self.tag_combo.addItem("加载中…")
        self.download_btn.setEnabled(False)
        self.desc_label.setText("正在获取 {} 的版本列表…".format(name))

        def work():
            tags, desc = ollama_catalog.fetch_model(name)
            self.tags_ready.emit(tags, desc)

        threading.Thread(target=work, daemon=True).start()

    def _on_tags_ready(self, tags, desc):
        self._tags = tags
        self.tag_combo.clear()
        for info in tags:
            label = info["tag"]
            if info["size"]:
                label += "　" + info["size"]
            self.tag_combo.addItem(label, info["tag"])
        self.desc_label.setText(("官方说明（英文）：" + desc) if desc else "官方未提供描述。")
        self.download_btn.setEnabled(not self._busy)

    def _on_installed_selected(self, current, _previous):
        name = current.data(Qt.ItemDataRole.UserRole) if current else None
        self.use_btn.setEnabled(bool(name) and not self._busy)
        self.delete_btn.setEnabled(bool(name) and not self._busy)

    # ---------- 动作 ----------

    def _on_use_selected(self):
        item = self.installed_list.currentItem()
        name = item.data(Qt.ItemDataRole.UserRole) if item else ""
        if not name:
            return
        self._chosen = name
        self.accept()

    def _on_download(self):
        item = self.library_list.currentItem()
        if item is None:
            QMessageBox.information(self, "请先选择", "请在右侧列表里选一个模型。")
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        tag = self.tag_combo.currentData()
        if not tag:
            return
        full = "{}:{}".format(name, tag)
        if not ollama_launcher.is_alive():
            QMessageBox.warning(
                self, "服务未就绪",
                "本地翻译服务没有在运行，无法下载模型。\n请重启本程序后再试。")
            return
        if self._is_installed(full):
            answer = QMessageBox.question(
                self, "已经装过了",
                "{} 已在本机，重新下载会覆盖现有文件。继续吗？".format(full))
            if answer != QMessageBox.StandardButton.Yes:
                return

        self._set_busy(True, "正在下载 {}…".format(full))
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)

        def work():
            def report(done, total, state):
                self.pull_progress.emit(done, total, state)

            ok, msg = ollama_launcher.pull_model(full, on_progress=report)
            self.pull_finished.emit(ok, "{}｜{}".format(full, msg))

        threading.Thread(target=work, daemon=True).start()

    def _on_pull_progress(self, done, total, state):
        if total:
            self.progress.setRange(0, 100)
            percent = int(done * 100 / total)
            self.progress.setValue(percent)
            self.status.setText("{} {:.1f} / {:.1f} GB（{}%）".format(
                state or "下载中", done / 1073741824.0, total / 1073741824.0, percent))
        else:
            self.progress.setRange(0, 0)
            self.status.setText(state or "下载中…")

    def _on_pull_finished(self, ok, message):
        full = message.split("｜")[0]
        note = message.split("｜", 1)[1] if "｜" in message else ""
        self._set_busy(False, "")
        if not ok:
            self.progress.setVisible(False)
            self.status.setText(note)
            QMessageBox.warning(self, "下载失败", note or "未知错误")
            return

        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.status.setText("下载完成，正在切换到 {}".format(full))
        self._reload_installed()
        self._chosen = full
        QApplication.processEvents()
        self.accept()

    def _on_delete(self):
        item = self.installed_list.currentItem()
        name = item.data(Qt.ItemDataRole.UserRole) if item else ""
        if not name:
            return
        if name == self._current:
            QMessageBox.warning(
                self, "不能删除",
                "{} 是当前正在使用的翻译模型，请先切换到别的模型再删除。".format(name))
            return
        answer = QMessageBox.question(
            self, "确认删除",
            "删除 {} 会释放磁盘空间，之后要用需要重新下载。确定吗？".format(name))
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._set_busy(True, "正在删除 {}…".format(name))

        def work():
            try:
                ollama_catalog.delete_model(name)
                self.delete_finished.emit(True, name)
            except Exception as exc:
                self.delete_finished.emit(False, "{}｜{}".format(name, exc))

        threading.Thread(target=work, daemon=True).start()

    def _on_delete_finished(self, ok, payload):
        self._set_busy(False, "")
        if ok:
            self.status.setText("已删除 {}".format(payload))
            self._reload_installed()
        else:
            name, _, err = payload.partition("｜")
            self.status.setText("删除失败：{}".format(err))
            QMessageBox.warning(self, "删除失败", str(err)[:300])

    # ---------- 状态 ----------

    def _set_busy(self, busy: bool, message: str):
        self._busy = busy
        for widget in (self.download_btn, self.delete_btn, self.use_btn,
                       self.library_list, self.installed_list, self.search_edit,
                       self.tag_combo):
            widget.setEnabled(not busy)
        self.close_btn.setEnabled(not busy)
        if busy:
            self.progress.setVisible(True)
            self.status.setText(message)
        else:
            has_installed = self.installed_list.currentItem() is not None
            self.use_btn.setEnabled(has_installed)
            self.delete_btn.setEnabled(has_installed)
            self.download_btn.setEnabled(self.library_list.currentItem() is not None)

    def _is_installed(self, full: str) -> bool:
        for i in range(self.installed_list.count()):
            item = self.installed_list.item(i)
            name = item.data(Qt.ItemDataRole.UserRole)
            if name and name == full:
                return True
        return False

    def chosen_model(self) -> str:
        """用户选定的模型名；取消或关闭时为空。"""
        return self._chosen
