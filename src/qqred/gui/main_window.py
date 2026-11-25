"""v2 主窗口：运行状态、日志、配置与托盘协作。"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pydantic import ValidationError
from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from qqred import __version__
from qqred.adapters.uia_perception import UiaPerception
from qqred.config import Config, save_config
from qqred.domain.models import Candidate
from qqred.gui.paths import resolve_data_dir
from qqred.gui.worker import ApprovalRequest, RunnerWorker

MODE_LABELS = {
    "observe": "只观察",
    "assist": "人工确认",
    "automatic": "自动领取",
}


class MainWindow(QMainWindow):
    notification = Signal(str, str)

    def __init__(
        self,
        config: Config,
        config_path: Path,
        *,
        tray_available: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.config_path = Path(config_path)
        self.tray_available = tray_available
        self._worker: RunnerWorker | None = None
        self._force_close = False
        self._tray_hint_shown = False
        self._stats_count = 0
        self._stats_amount = Decimal("0")
        self.setWindowTitle("Money_cliker 红包助手")
        self._build_ui()
        self._apply_initial_geometry()
        self._load_config_into_form()
        self._apply_config_to_status()

    def _apply_initial_geometry(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            self.resize(820, 680)
            return
        available = screen.availableGeometry()
        width = min(820, max(520, available.width() - 40))
        height = min(680, max(420, available.height() - 60))
        self.resize(width, height)
        frame = self.frameGeometry()
        frame.moveCenter(available.center())
        self.move(frame.topLeft())

    # ---------- UI ----------

    def _build_ui(self) -> None:
        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("Money_cliker 红包助手")
        title.setStyleSheet("font-size: 19px; font-weight: 600;")
        version = QLabel(f"v{__version__}")
        version.setStyleSheet("color: #777;")
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(version)
        layout.addLayout(header)

        status_frame = QFrame()
        status_frame.setFrameShape(QFrame.Shape.StyledPanel)
        status_frame.setStyleSheet(
            "QFrame { background: #fafafa; border: 1px solid #e3e3e3; "
            "border-radius: 6px; }"
            "QLabel { border: none; background: transparent; }"
        )
        status_layout = QVBoxLayout(status_frame)
        status_layout.setContentsMargins(12, 10, 12, 10)
        status_layout.setSpacing(4)
        self.state_label = QLabel("未运行")
        self.state_label.setStyleSheet("font-size: 16px; font-weight: 600; color: #666;")
        status_layout.addWidget(self.state_label)
        self.target_status_label = QLabel("目标群：-")
        self.scan_label = QLabel("最近扫描：-")
        self.stats_label = QLabel("本次成功：0 次 / 0.00 元")
        for label in (self.target_status_label, self.scan_label, self.stats_label):
            label.setStyleSheet("color: #555;")
            status_layout.addWidget(label)
        layout.addWidget(status_frame)

        controls = QHBoxLayout()
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("自动领取", "automatic")
        self.mode_combo.addItem("只观察", "observe")
        self.mode_combo.addItem("人工确认", "assist")
        self.mode_combo.setToolTip(
            "只观察不会自动切换群；自动领取和人工确认会切换到目标群。"
        )
        self.start_button = QPushButton("开始")
        self.start_button.setDefault(True)
        self.stop_button = QPushButton("停止")
        self.stop_button.setEnabled(False)
        controls.addWidget(QLabel("模式"))
        controls.addWidget(self.mode_combo, 1)
        controls.addWidget(self.start_button)
        controls.addWidget(self.stop_button)
        layout.addLayout(controls)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_run_tab(), "运行日志")
        self.config_tab = self._build_config_tab()
        self.config_tab_index = self.tabs.addTab(self.config_tab, "配置")
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        self.start_button.clicked.connect(self.start_run)
        self.stop_button.clicked.connect(self.stop_run)

    def _build_run_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(4, 8, 4, 4)
        toolbar = QHBoxLayout()
        clear_button = QPushButton("清空日志")
        open_button = QPushButton("打开数据目录")
        clear_button.clicked.connect(self.log_view_clear)
        open_button.clicked.connect(self.open_data_dir)
        toolbar.addWidget(clear_button)
        toolbar.addWidget(open_button)
        toolbar.addStretch(1)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(3000)
        self.log_view.setFont(QFont("Consolas", 9))
        layout.addLayout(toolbar)
        layout.addWidget(self.log_view, 1)
        return tab

    def _build_config_tab(self) -> QWidget:
        tab = QWidget()
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(0, 8, 0, 4)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        form_layout = QVBoxLayout(inner)
        form_layout.setContentsMargins(4, 4, 8, 4)
        form_layout.setSpacing(10)

        session_box = QGroupBox("会话")
        session_form = QFormLayout(session_box)
        self.window_mode_combo = QComboBox()
        self.window_mode_combo.addItem("主窗口（推荐）", "main")
        self.window_mode_combo.addItem("独立群窗口", "independent")
        self.window_title_edit = QLineEdit()
        self.window_title_edit.setPlaceholderText("主窗口填 QQ；独立窗口填群窗口标题")
        self.target_chat_combo = QComboBox()
        self.target_chat_combo.setEditable(True)
        self.target_chat_combo.setPlaceholderText("选择或输入群名")
        self.refresh_chats_button = QPushButton("读取群列表")
        target_row = QWidget()
        target_layout = QHBoxLayout(target_row)
        target_layout.setContentsMargins(0, 0, 0, 0)
        target_layout.addWidget(self.target_chat_combo, 1)
        target_layout.addWidget(self.refresh_chats_button)
        self.self_name_edit = QLineEdit()
        self.self_name_edit.setPlaceholderText("当前 QQ 昵称，用于跳过自己发的红包")
        session_form.addRow("窗口模式", self.window_mode_combo)
        session_form.addRow("窗口标题", self.window_title_edit)
        session_form.addRow("目标群", target_row)
        session_form.addRow("我的昵称", self.self_name_edit)
        form_layout.addWidget(session_box)

        policy_box = QGroupBox("策略")
        policy_form = QFormLayout(policy_box)
        types_row = QWidget()
        types_layout = QHBoxLayout(types_row)
        types_layout.setContentsMargins(0, 0, 0, 0)
        self.normal_check = QCheckBox("普通红包")
        self.lucky_check = QCheckBox("拼手气红包")
        types_layout.addWidget(self.normal_check)
        types_layout.addWidget(self.lucky_check)
        types_layout.addWidget(QLabel("语音/专属/口令始终过滤"))
        types_layout.addStretch(1)
        self.skip_self_check = QCheckBox("跳过自己发的红包")
        self.cooldown_spin = QSpinBox()
        self.cooldown_spin.setRange(1, 3600)
        self.cooldown_spin.setSuffix(" 秒")
        self.max_hour_spin = QSpinBox()
        self.max_hour_spin.setRange(0, 10000)
        self.max_hour_spin.setSpecialValueText("不限")
        self.max_day_spin = QSpinBox()
        self.max_day_spin.setRange(0, 10000)
        self.max_day_spin.setSpecialValueText("不限")
        self.quiet_hours_edit = QLineEdit()
        self.quiet_hours_edit.setPlaceholderText("例如 23:30-07:30；多个用逗号分隔；留空表示不启用")
        self.allow_automatic_check = QCheckBox("允许自动领取（automatic 总开关）")
        policy_form.addRow("红包类型", types_row)
        policy_form.addRow("", self.skip_self_check)
        policy_form.addRow("领取冷却", self.cooldown_spin)
        policy_form.addRow("每小时上限", self.max_hour_spin)
        policy_form.addRow("每日上限", self.max_day_spin)
        policy_form.addRow("静默时段", self.quiet_hours_edit)
        policy_form.addRow("", self.allow_automatic_check)
        form_layout.addWidget(policy_box)

        action_box = QGroupBox("感知与动作")
        action_form = QFormLayout(action_box)
        self.fresh_rows_spin = QSpinBox()
        self.fresh_rows_spin.setRange(1, 50)
        self.fresh_rows_spin.setSuffix(" 行")
        self.scroll_bottom_check = QCheckBox("列表离开底部时向下滚回末尾")
        self.restore_foreground_check = QCheckBox("领取后归还原前台窗口")
        self.data_dir_label = QLabel("-")
        self.data_dir_label.setWordWrap(True)
        action_form.addRow("只处理最后", self.fresh_rows_spin)
        action_form.addRow("", self.scroll_bottom_check)
        action_form.addRow("", self.restore_foreground_check)
        action_form.addRow("数据目录", self.data_dir_label)
        form_layout.addWidget(action_box)
        form_layout.addStretch(1)

        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)
        save_button = QPushButton("保存配置")
        save_button.clicked.connect(self.save_form_config)
        outer.addWidget(save_button)

        self.window_mode_combo.currentIndexChanged.connect(self._sync_window_mode)
        self.refresh_chats_button.clicked.connect(self.refresh_chats)
        return tab

    # ---------- 配置 ----------

    def _load_config_into_form(self) -> None:
        config = self.config
        mode_index = self.mode_combo.findData(config.app.mode)
        if mode_index >= 0:
            self.mode_combo.setCurrentIndex(mode_index)
        mode_index = self.window_mode_combo.findData(config.session.window_mode)
        if mode_index >= 0:
            self.window_mode_combo.setCurrentIndex(mode_index)
        self.window_title_edit.setText(config.session.window_title)
        self.target_chat_combo.setCurrentText(config.session.target_chat or "")
        self.self_name_edit.setText(config.session.self_name or "")
        self.normal_check.setChecked("normal" in [item.value for item in config.policy.allowed_types])
        self.lucky_check.setChecked("lucky" in [item.value for item in config.policy.allowed_types])
        self.skip_self_check.setChecked(config.policy.skip_self)
        self.cooldown_spin.setValue(config.policy.cooldown_seconds)
        self.max_hour_spin.setValue(config.policy.max_actions_per_hour)
        self.max_day_spin.setValue(config.policy.max_actions_per_day)
        self.quiet_hours_edit.setText(", ".join(config.policy.quiet_hours))
        self.allow_automatic_check.setChecked(config.policy.allow_automatic)
        self.fresh_rows_spin.setValue(config.perception.fresh_row_window)
        self.scroll_bottom_check.setChecked(config.action.scroll_to_bottom)
        self.restore_foreground_check.setChecked(config.action.restore_foreground)
        self._sync_window_mode()

    def _collect_config(self) -> Config:
        payload = self.config.model_dump(mode="json")
        payload["app"]["mode"] = self.mode_combo.currentData()
        payload["session"]["window_mode"] = self.window_mode_combo.currentData()
        payload["session"]["window_title"] = self.window_title_edit.text().strip() or "QQ"
        payload["session"]["target_chat"] = self.target_chat_combo.currentText().strip() or None
        payload["session"]["self_name"] = self.self_name_edit.text().strip() or None
        types = []
        if self.normal_check.isChecked():
            types.append("normal")
        if self.lucky_check.isChecked():
            types.append("lucky")
        payload["policy"]["allowed_types"] = types
        payload["policy"]["skip_self"] = self.skip_self_check.isChecked()
        payload["policy"]["cooldown_seconds"] = self.cooldown_spin.value()
        payload["policy"]["max_actions_per_hour"] = self.max_hour_spin.value()
        payload["policy"]["max_actions_per_day"] = self.max_day_spin.value()
        payload["policy"]["quiet_hours"] = [
            item
            for item in re.split(r"[,，;；\s]+", self.quiet_hours_edit.text().strip())
            if item
        ]
        payload["policy"]["allow_automatic"] = self.allow_automatic_check.isChecked()
        payload["perception"]["fresh_row_window"] = self.fresh_rows_spin.value()
        payload["action"]["scroll_to_bottom"] = self.scroll_bottom_check.isChecked()
        payload["action"]["restore_foreground"] = self.restore_foreground_check.isChecked()
        return Config.model_validate(payload)

    @staticmethod
    def _validation_text(exc: ValidationError) -> str:
        lines = []
        for error in exc.errors():
            location = ".".join(str(part) for part in error["loc"])
            lines.append(f"{location}: {error['msg']}")
        return "\n".join(lines)

    def save_form_config(self) -> None:
        try:
            config = self._collect_config()
        except ValidationError as exc:
            QMessageBox.warning(self, "配置无效", self._validation_text(exc))
            return
        try:
            save_config(config, self.config_path)
        except OSError as exc:
            QMessageBox.critical(self, "保存失败", str(exc))
            return
        self.config = config
        self._apply_config_to_status()
        self.statusBar().showMessage("配置已保存", 4000)

    def _apply_config_to_status(self) -> None:
        target = self.config.session.target_chat or self.config.session.window_title
        self.target_status_label.setText(f"目标群：{target}")
        data_dir = resolve_data_dir(self.config, self.config_path)
        self.data_dir_label.setText(str(data_dir))

    def _sync_window_mode(self) -> None:
        main_mode = self.window_mode_combo.currentData() == "main"
        if main_mode and not self.window_title_edit.text().strip():
            self.window_title_edit.setText("QQ")
        self.target_chat_combo.setEnabled(main_mode)
        self.refresh_chats_button.setEnabled(main_mode)

    def refresh_chats(self) -> None:
        if self._worker is not None:
            return
        config = self.config.model_copy(deep=True)
        config.session.window_mode = "main"
        config.session.window_title = self.window_title_edit.text().strip() or "QQ"
        if not config.session.target_chat:
            config.session.target_chat = "__unused__"
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            names = UiaPerception(config).list_chats()
        except Exception as exc:
            QMessageBox.warning(self, "读取失败", f"未能读取 QQ 会话列表：{exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        current = self.target_chat_combo.currentText().strip()
        self.target_chat_combo.clear()
        self.target_chat_combo.addItems(names)
        if current:
            self.target_chat_combo.setCurrentText(current)
        if names:
            self.statusBar().showMessage(f"已读取 {len(names)} 个会话", 4000)
        else:
            QMessageBox.information(
                self,
                "没有会话",
                "未读到会话列表。请确认 QQ 已使用 --force-renderer-accessibility 启动。",
            )

    # ---------- 运行 ----------

    def start_run(self) -> None:
        if self._worker is not None:
            return
        try:
            config = self._collect_config()
        except ValidationError as exc:
            QMessageBox.warning(self, "配置无效", self._validation_text(exc))
            return
        if config.app.mode == "automatic" and not config.policy.allow_automatic:
            QMessageBox.warning(
                self,
                "无法启动",
                "自动模式需要先勾选“允许自动领取（automatic 总开关）”。",
            )
            return
        try:
            save_config(config, self.config_path)
        except OSError as exc:
            QMessageBox.critical(self, "保存配置失败", str(exc))
            return
        self.config = config
        self._apply_config_to_status()
        self._stats_count = 0
        self._stats_amount = Decimal("0")
        self._update_stats()
        self.log_view.appendPlainText("")
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"===== {stamp} 启动 {MODE_LABELS.get(config.app.mode, config.app.mode)} =====")
        worker = RunnerWorker(config, self.config_path, self)
        self._worker = worker
        worker.line.connect(self._append_log)
        worker.event.connect(self._on_event)
        worker.approval_requested.connect(self._on_approval_requested)
        worker.finished_with.connect(self._on_worker_finished)
        self._set_running(True)
        worker.start()
    def stop_run(self) -> None:
        worker = self._worker
        if worker is None:
            return
        worker.stop()
        self.state_label.setText("正在停止…")
        self.state_label.setStyleSheet("font-size: 16px; font-weight: 600; color: #b26a00;")
        self.stop_button.setEnabled(False)

    def _set_running(self, running: bool) -> None:
        if running:
            mode = self.mode_combo.currentText()
            self.state_label.setText(f"● 运行中（{mode}）")
            self.state_label.setStyleSheet("font-size: 16px; font-weight: 600; color: #1b7f3a;")
        else:
            self.state_label.setText("未运行")
            self.state_label.setStyleSheet("font-size: 16px; font-weight: 600; color: #666;")
        self.start_button.setEnabled(not running)
        self.stop_button.setEnabled(running)
        self.mode_combo.setEnabled(not running)
        self.tabs.setTabEnabled(self.config_tab_index, not running)

    def _append_log(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    def _update_stats(self) -> None:
        amount = self._stats_amount.quantize(Decimal("0.01"))
        self.stats_label.setText(f"本次成功：{self._stats_count} 次 / {amount} 元")

    def _on_event(self, record: dict) -> None:
        event = record.get("event")
        if event == "scan_summary":
            self.scan_label.setText(
                "最近扫描：{rows} 行 / 可见 {visible} / 候选 {candidates} / {elapsed}ms".format(
                    rows=record.get("rows"),
                    visible=record.get("visible_rows"),
                    candidates=record.get("candidates"),
                    elapsed=record.get("elapsed_ms"),
                )
            )
        elif event == "chat_selected":
            chat = record.get("chat") or "-"
            self.target_status_label.setText(f"目标群：{chat}")
        elif event == "grab_finished" and record.get("status") == "success":
            self._stats_count += 1
            raw_amount = record.get("amount")
            if raw_amount is not None:
                try:
                    self._stats_amount += Decimal(str(raw_amount))
                except (InvalidOperation, ValueError):
                    pass
            self._update_stats()
            self.notification.emit("领取成功", f"金额 {raw_amount} 元")
        elif event == "run_failed":
            self.state_label.setText("启动失败")
            self.state_label.setStyleSheet("font-size: 16px; font-weight: 600; color: #b00020;")

    def _on_approval_requested(self, request: ApprovalRequest) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        candidate: Candidate = request.candidate
        text = (
            f"类型：{candidate.card_type.value}\n"
            f"标题：{candidate.title or '无'}\n"
            f"发送者：{candidate.sender or '未知'}\n"
            f"状态：{candidate.state.value}\n\n是否领取这个红包？"
        )
        answer = QMessageBox.question(
            self,
            "发现红包",
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        request.result = answer == QMessageBox.StandardButton.Yes
        request.done.set()

    def _on_worker_finished(self, code: int) -> None:
        worker = self._worker
        if worker is not None:
            worker.wait(2000)
            worker.deleteLater()
        self._worker = None
        self._set_running(False)
        if code == 0:
            self.state_label.setText("已停止")
            self.state_label.setStyleSheet("font-size: 16px; font-weight: 600; color: #666;")
        else:
            self.state_label.setText(f"异常退出（代码 {code}）")
            self.state_label.setStyleSheet("font-size: 16px; font-weight: 600; color: #b00020;")
            self.notification.emit("运行结束", f"程序以代码 {code} 退出，请查看日志。")
        self.log_view.appendPlainText(f"===== 运行结束（代码 {code}） =====")

    # ---------- 其他 ----------

    def log_view_clear(self) -> None:
        self.log_view.clear()

    def open_data_dir(self) -> None:
        data_dir = resolve_data_dir(self.config, self.config_path)
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "无法创建目录", str(exc))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_dir)))

    def prepare_quit(self) -> None:
        self._force_close = True
        worker = self._worker
        if worker is not None:
            worker.stop()
            worker.wait(5000)

    def closeEvent(self, event) -> None:
        if self._force_close or not self.tray_available:
            self.prepare_quit()
            event.accept()
            return
        event.ignore()
        self.hide()
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self.notification.emit(
                "Money_cliker",
                "程序仍在托盘运行；右键托盘图标可退出。",
            )
