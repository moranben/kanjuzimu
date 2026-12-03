# -*- coding: utf-8 -*-
"""翻译引擎设置对话框：在本地 Ollama 与云端 OpenAI 兼容服务之间切换。

密钥输入框不回显已保存的内容，只在占位文字里说明「已保存」。用户不输入新值
就保持原样，避免每次打开设置都要重新粘贴。
"""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel, QComboBox,
    QLineEdit, QPushButton, QCheckBox, QDialogButtonBox, QMessageBox,
    QApplication, QWidget, QPlainTextEdit,
)

import settings
import translator as tr
import ollama_launcher


DIALOG_QSS = """
QDialog { background: #1b1d21; }
QLabel { color: #cfd8e3; font-size: 12px; }
QLineEdit, QComboBox, QPlainTextEdit {
    background: #24272c; color: #e2e8f0; border: 1px solid #3a3f47;
    border-radius: 5px; padding: 4px 6px; font-size: 12px;
}
QLineEdit:disabled, QComboBox:disabled { color: #6b7480; background: #1f2226; }
QPlainTextEdit:focus { border-color: #5a6b80; }
QLineEdit:focus, QComboBox:focus { border-color: #5a6b80; }
QComboBox QAbstractItemView {
    background: #24272c; color: #e2e8f0; selection-background-color: #38414b;
}
QCheckBox { color: #cfd8e3; font-size: 12px; }
QPushButton {
    background: #2a2f36; color: #cfd8e3; border: 1px solid #3a3f47;
    border-radius: 5px; padding: 5px 14px; font-size: 12px;
}
QPushButton:hover { background: #38414b; }
QPushButton:disabled { color: #6b7480; }
QLabel#hint { color: #8b95a3; font-size: 11px; }
QLabel#status { font-size: 11px; }
"""


class TranslateSettingsDialog(QDialog):
    """选择翻译走本地还是云端，并保存云端服务商的连接参数。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("翻译引擎设置")
        self.setMinimumWidth(480)
        self.setStyleSheet(DIALOG_QSS)
        # 主窗口是无边框置顶悬浮窗，设置框不置顶就会被压在它下面，看不见也点不到
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self._saved = settings.load()
        self._saved_key = settings.decrypt_key(self._saved.get("api_key_enc", ""))
        # 记录上一次生效的服务商，用来区分「用户真的切换了」和「初始化时的刷新」
        self._provider_seen = None
        self._build_ui()
        self._load_values()

    # ---------- 界面 ----------

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.provider_combo = QComboBox()
        self.provider_combo.addItem("本地模型（离线，无需联网）", settings.LOCAL)
        for key, preset in settings.PRESETS.items():
            self.provider_combo.addItem("云端 · " + preset["name"], key)
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        form.addRow("翻译引擎", self.provider_combo)

        self.base_edit = QLineEdit()
        self.base_edit.setPlaceholderText("https://api.example.com/v1")
        form.addRow("服务地址", self.base_edit)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.model_combo.lineEdit().setPlaceholderText("模型名称，例如 deepseek-chat")
        model_row = QWidget()
        model_lay = QHBoxLayout(model_row)
        model_lay.setContentsMargins(0, 0, 0, 0)
        model_lay.setSpacing(6)
        model_lay.addWidget(self.model_combo, 1)
        self.refresh_btn = QPushButton("获取列表")
        self.refresh_btn.setToolTip(
            "向服务商查询当前可用的模型，填入下拉框\n"
            "需要正确的服务地址与 API 密钥")
        self.refresh_btn.clicked.connect(self._on_refresh_models)
        model_lay.addWidget(self.refresh_btn)
        form.addRow("模型名称", model_row)

        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("API 密钥", self.key_edit)

        # 本地模型：只负责切换已装模型
        self.local_combo = QComboBox()
        self.local_combo.setToolTip("本地翻译用的模型；云端模式下作为回落模型")
        form.addRow("本地模型", self.local_combo)

        outer.addLayout(form)

        # 下载入口不跟着引擎走：选云端时同样要能下回落模型，
        # 不能只在「本地模型（离线）」下才找得到
        manage_row = QHBoxLayout()
        manage_row.setSpacing(8)
        self.local_manage_btn = QPushButton("下载 / 管理本地模型")
        self.local_manage_btn.setToolTip("浏览 Ollama 官方库，下载或删除本地模型")
        self.local_manage_btn.clicked.connect(self._on_manage_models)
        manage_row.addWidget(self.local_manage_btn)
        self.manage_hint = QLabel("")
        self.manage_hint.setObjectName("hint")
        self.manage_hint.setWordWrap(True)
        manage_row.addWidget(self.manage_hint, 1)
        outer.addLayout(manage_row)

        self.key_hint = QLabel("")
        self.key_hint.setObjectName("hint")
        self.key_hint.setWordWrap(True)
        outer.addWidget(self.key_hint)

        # 术语表：人名、剧名等按固定译法输出，避免每个模型各翻各的
        terms_tip = QLabel("术语表（每行一条：原文 = 固定译法，例如 Sherlock = 福尔摩斯）")
        terms_tip.setObjectName("hint")
        outer.addWidget(terms_tip)
        self.terms_edit = QPlainTextEdit()
        self.terms_edit.setPlaceholderText("留空表示不启用；只对完全匹配的词生效")
        self.terms_edit.setFixedHeight(66)
        outer.addWidget(self.terms_edit)

        self.fallback_box = QCheckBox("云端不可用时自动改用本地模型翻译")
        self.fallback_box.setChecked(True)
        outer.addWidget(self.fallback_box)

        row = QHBoxLayout()
        self.test_btn = QPushButton("测试连接")
        self.test_btn.clicked.connect(self._on_test)
        row.addWidget(self.test_btn)
        row.addStretch(1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        outer.addLayout(row)

        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)

    def _load_values(self):
        provider = self._saved.get("provider", settings.LOCAL)
        idx = self.provider_combo.findData(provider)
        self.provider_combo.setCurrentIndex(max(0, idx))

        resolved = settings.resolved(self._saved)
        if not resolved["is_local"]:
            self.base_edit.setText(resolved["base_url"])
            self.model_combo.setCurrentText(resolved["model"])
        self.fallback_box.setChecked(bool(self._saved.get("fallback_local", True)))
        self._reload_local_models(resolved["local_model"])
        self._refresh_key_hint()
        terms = self._saved.get("terms")
        if isinstance(terms, dict):
            self.terms_edit.setPlainText("\n".join(
                "{} = {}".format(k, v) for k, v in terms.items() if k and v))
        self._on_provider_changed()

    def _refresh_key_hint(self):
        if self._saved_key:
            self.key_edit.setPlaceholderText("已保存，留空表示不修改")
            self.key_hint.setText(
                "密钥已用 Windows DPAPI 加密保存，与当前账户绑定，配置文件拷到"
                "别的电脑或别的账户都无法解密。")
        else:
            self.key_edit.setPlaceholderText("粘贴服务商提供的 API 密钥")
            self.key_hint.setText("密钥保存在本机并加密，不会随程序分发。")

    def _on_provider_changed(self, *_):
        key = self.provider_combo.currentData()
        is_local = key == settings.LOCAL
        switched = key != self._provider_seen
        self._provider_seen = key

        for widget in (self.base_edit, self.model_combo, self.refresh_btn,
                       self.key_edit, self.test_btn):
            widget.setEnabled(not is_local)

        # 下载按钮始终可点，说明文字随引擎变，讲清下载的模型用在哪
        self.manage_hint.setText(
            "下载的模型立即用于翻译。"
            if is_local else "下载的模型只在云端失败时接管，不影响云端效果。")

        if is_local:
            self.status.setText("本地模型完全离线，音频和文本都不离开这台电脑。")
            return

        # 主动换服务商时地址要跟着换，否则会拿着旧服务商的地址去请求新服务商；
        # 只是刷新界面时则保留用户手改过的地址
        preset = settings.PRESETS.get(key) or {}
        if switched:
            if preset.get("base_url"):
                self.base_edit.setText(preset["base_url"])
        elif preset.get("base_url") and not self.base_edit.text().strip():
            self.base_edit.setText(preset["base_url"])

        # 用户主动换了服务商就用它的默认模型；只是刷新界面时保留已填的值
        keep = "" if switched else self.model_combo.currentText().strip()
        self._fill_models(key, keep)
        self.status.setText("云端模式只把识别出的文字发出去，音频仍在本机处理。")

    def _fill_models(self, provider: str, keep: str = ""):
        """把预设模型填进下拉框，keep 非空时优先保留它。"""
        preset = settings.PRESETS.get(provider) or {}
        models = settings.model_options(provider)
        target = keep or preset.get("model", "")
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItems(models)
        if target:
            self.model_combo.setCurrentText(target)
        self.model_combo.blockSignals(False)

    # ---------- 行为 ----------

    def _reload_local_models(self, selected: str = ""):
        """列出本机已装模型；当前选中的模型即使没装也保留一项，避免显示成空。"""
        selected = (selected or self.local_combo.currentData()
                    or self._saved.get("local_model") or "").strip()
        models = sorted(ollama_launcher.list_models())
        self.local_combo.blockSignals(True)
        self.local_combo.clear()
        for name in models:
            self.local_combo.addItem(name, name)
        if selected and selected not in models:
            self.local_combo.addItem(selected + "（未下载）", selected)
        if not models and not selected:
            # 一个都没装时给条说明，别让下拉空着让人以为坏了
            self.local_combo.addItem("（尚未下载，点击下方按钮下载）", "")
        if selected:
            index = self.local_combo.findData(selected)
            if index >= 0:
                self.local_combo.setCurrentIndex(index)
        self.local_combo.blockSignals(False)

    def _on_manage_models(self):
        """打开模型管理窗，下载或切换到某个本地模型后立即生效。"""
        from model_dialog import ModelManagerDialog

        current = ((self.local_combo.currentData() or "").strip()
                   or self._saved.get("local_model", ""))
        dialog = ModelManagerDialog(current, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._reload_local_models(current)
            return
        chosen = dialog.chosen_model() or current
        self._reload_local_models(chosen)
        # 下载完就用起来：直接保存并关闭设置，由主流程重建翻译器
        self._on_save()

    def _collect(self) -> dict:
        key = self.provider_combo.currentData()
        data = dict(self._saved)
        data["provider"] = key
        data["base_url"] = self.base_edit.text().strip()
        data["model"] = self.model_combo.currentText().strip()
        data["fallback_local"] = self.fallback_box.isChecked()
        data["local_model"] = ((self.local_combo.currentData() or "").strip()
                               or self._saved.get("local_model", ""))
        typed = self.key_edit.text().strip()
        if typed:
            data["api_key_enc"] = settings.encrypt_key(typed)
        terms = {}
        for line in self.terms_edit.toPlainText().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            source, target = line.split("=", 1)
            source, target = source.strip(), target.strip()
            if source and target:
                terms[source] = target
        data["terms"] = terms
        return data

    def _on_refresh_models(self):
        """向服务商查询可用模型，填进下拉框。"""
        conf = settings.resolved(self._collect())
        if not conf["base_url"]:
            QMessageBox.warning(self, "无法获取", "请先填写服务地址。")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self.status.setText("正在向 {} 获取模型列表…".format(conf["base_url"]))
        self.refresh_btn.setEnabled(False)
        try:
            QApplication.processEvents()
            models = tr.list_models(conf["base_url"], conf["api_key"])
        except Exception as exc:
            self.status.setText("获取失败：{}".format(str(exc)[:160]))
            return
        finally:
            self.refresh_btn.setEnabled(True)
            QApplication.restoreOverrideCursor()

        if not models:
            self.status.setText("服务返回的模型列表为空，请手动填写。")
            return
        current = self.model_combo.currentText().strip()
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItems(models)
        if current in models:
            self.model_combo.setCurrentText(current)
        else:
            self.model_combo.setCurrentIndex(0)
        self.model_combo.blockSignals(False)
        self.status.setText("已获取 {} 个模型，可从下拉框选择".format(len(models)))

    def _on_test(self):
        data = self._collect()
        conf = settings.resolved(data)
        if not conf["is_local"] and not conf["base_url"]:
            QMessageBox.warning(self, "无法测试", "请先填写服务地址。")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self.status.setText("正在连接 {} ...".format(conf["base_url"]))
        try:
            QApplication.processEvents()
            engine = tr.OpenAIEngine(conf)
            reply = engine.translate("你好，请只回复四个字：连接成功。", "en")
            self.status.setText("连接成功，模型回复：{}".format(reply[:60]))
            QMessageBox.information(self, "连接成功", "服务可用。\n\n模型回复：{}".format(reply[:120]))
        except Exception as exc:
            self.status.setText("连接失败：{}".format(str(exc)[:160]))
            QMessageBox.warning(self, "连接失败", str(exc)[:400])
        finally:
            QApplication.restoreOverrideCursor()

    def _on_save(self):
        data = self._collect()
        key = data["provider"]
        if key != settings.LOCAL:
            if not data["base_url"]:
                QMessageBox.warning(self, "无法保存", "请填写服务地址。")
                return
            if not data["model"]:
                QMessageBox.warning(self, "无法保存", "请填写模型名称。")
                return
        try:
            settings.save(data)
        except OSError as exc:
            QMessageBox.critical(self, "保存失败", str(exc))
            return
        self.accept()

    def settings_changed(self) -> bool:
        """配置是否与打开对话框时不同。"""
        return settings.load() != self._saved
