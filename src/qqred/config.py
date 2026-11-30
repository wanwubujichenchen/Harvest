"""配置加载与校验。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from qqred.domain.models import CardType
from qqred.domain.schedule import normalize_days, parse_range


class AppConfig(BaseModel):
    mode: Literal["observe", "assist", "automatic"] = "observe"
    start_paused: bool = False
    data_dir: Path = Path("./data")
    onboarded: bool = False


class PlatformConfig(BaseModel):
    adapter: str = "windows_uia"
    process_name: str = "QQ.exe"
    window_class: str = "Chrome_WidgetWin_1"
    qq_path: str = ""
    expected_launcher_version: str = ""
    expected_app_version: str = ""
    require_accessibility_flag: bool = True

    @field_validator("adapter")
    @classmethod
    def _known_adapter(cls, value: str) -> str:
        if value != "windows_uia":
            raise ValueError("首版只支持 windows_uia 适配器")
        return value


class SessionConfig(BaseModel):
    id: str = "test-group"
    window_title: str = "QQ"
    # independent_windows：自动识别用户拖出的群独立窗口，无需配置群号/群名；
    # independent/main：保留给旧配置与 CLI 的单窗口用法。
    window_mode: Literal["independent", "independent_windows", "main"] = "independent"
    target_chat: str | None = None
    account_scope: str = "primary"
    self_name: str | None = None

    @model_validator(mode="after")
    def _main_mode_requires_chat(self) -> "SessionConfig":
        if self.window_mode == "main" and not (self.target_chat or "").strip():
            raise ValueError("window_mode=main 时必须配置 target_chat")
        return self


class PolicyConfig(BaseModel):
    allowed_types: list[CardType] = Field(default_factory=lambda: [CardType.NORMAL])
    skip_self: bool = False
    cooldown_seconds: int = 3
    max_actions_per_hour: int = 0  # 0 表示不限制，仅保留冷却
    max_actions_per_day: int = 0   # 0 表示不限制
    quiet_hours: list[str] = Field(default_factory=list)
    candidate_ttl_seconds: int = 600
    min_confidence: float = 0.98
    allow_automatic: bool = False

    @field_validator("allowed_types")
    @classmethod
    def _supported_types(cls, value: list[CardType]) -> list[CardType]:
        unsupported = [
            item
            for item in value
            if item not in (CardType.NORMAL, CardType.LUCKY)
        ]
        if unsupported:
            names = ", ".join(item.value for item in unsupported)
            raise ValueError(f"只支持普通/拼手气红包，不支持: {names}")
        if not value:
            raise ValueError("allowed_types 不能为空")
        return value

    @field_validator("cooldown_seconds", "candidate_ttl_seconds")
    @classmethod
    def _positive_int(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("必须为正整数")
        return value

    @field_validator("max_actions_per_hour", "max_actions_per_day")
    @classmethod
    def _non_negative_int(cls, value: int) -> int:
        if value < 0:
            raise ValueError("上限不能为负；0 表示不限制")
        return value

    @field_validator("min_confidence")
    @classmethod
    def _confidence_range(cls, value: float) -> float:
        if not 0.9 <= value <= 1.0:
            raise ValueError("min_confidence 必须在 0.9 到 1.0 之间")
        return value

    @field_validator("quiet_hours")
    @classmethod
    def _quiet_hours_format(cls, value: list[str]) -> list[str]:
        pattern = re.compile(r"^\d{2}:\d{2}-\d{2}:\d{2}$")
        for item in value:
            if not pattern.match(item):
                raise ValueError(f"quiet_hours 格式应为 HH:MM-HH:MM: {item}")
        return value


class PerceptionConfig(BaseModel):
    poll_interval_ms: int = 100
    visible_only: bool = True
    focus_before_scan: bool = True
    focus_settle_ms: int = 1200
    pause_on_user_active: bool = True
    fresh_row_window: int = 3
    bottom_tolerance_px: int = 2

    @field_validator("poll_interval_ms")
    @classmethod
    def _poll_floor(cls, value: int) -> int:
        if value < 100:
            raise ValueError("poll_interval_ms 不得低于 100")
        return value

    @field_validator("focus_settle_ms")
    @classmethod
    def _settle_non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("focus_settle_ms 不能为负")
        return value

    @field_validator("fresh_row_window")
    @classmethod
    def _fresh_window_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("fresh_row_window 必须为正")
        return value

    @field_validator("bottom_tolerance_px")
    @classmethod
    def _bottom_tolerance_non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("bottom_tolerance_px 不能为负")
        return value


class ActionConfig(BaseModel):
    activate_timeout_ms: int = 1000
    dialog_timeout_ms: int = 1500
    result_ready_timeout_ms: int = 600
    max_attempts_per_candidate: int = 1
    respect_user_input_ms: int = 500
    scroll_to_bottom: bool = False
    scroll_notches: int = 5
    restore_foreground: bool = False
    focus_hold_seconds: int = 1
    auto_focus_idle_ms: int = 500

    @field_validator("focus_hold_seconds", "auto_focus_idle_ms")
    @classmethod
    def _focus_hold_non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("不能为负")
        return value

    @field_validator("scroll_notches")
    @classmethod
    def _scroll_notches_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("scroll_notches 必须为正")
        return value

    @field_validator(
        "activate_timeout_ms", "dialog_timeout_ms", "result_ready_timeout_ms"
    )
    @classmethod
    def _positive_timeout(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("超时必须为正")
        return value

    @field_validator("max_attempts_per_candidate")
    @classmethod
    def _one_attempt(cls, value: int) -> int:
        if value != 1:
            raise ValueError("首版同一候选只允许一次尝试")
        return value

    @field_validator("respect_user_input_ms")
    @classmethod
    def _non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("respect_user_input_ms 不能为负")
        return value


class PrivacyConfig(BaseModel):
    save_screenshots_on_failure: bool = False
    retention_days: int = 14
    store_message_text: bool = False

    @field_validator("retention_days")
    @classmethod
    def _positive_retention(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("retention_days 必须为正")
        return value


class UiConfig(BaseModel):
    exit_prompt_enabled: bool = True
    exit_default_action: Literal["tray", "quit"] = "quit"
    exit_close_qq: bool = False
    # QQ 未带辅助功能参数时，开始任务前是否先询问再重启 QQ；关闭后自动重启。
    qq_restart_prompt_enabled: bool = True
    # 是否创建桌面“QQ（收成者）”快捷方式，让 QQ 从快捷方式启动时自带辅助功能参数。
    qq_launch_shortcut: bool = False
    clear_log_on_run: bool = False
    repo_url: str = "https://github.com/wanwubujichenchen/Harvest"
    layout: Literal["standard", "plus"] = "standard"
    # 配置生效时机：immediate 立即应用到调度；next_run 当前任务结束后再采用新计划。
    config_apply_mode: Literal["immediate", "next_run"] = "immediate"
    pacman_mode: Literal["small", "large"] = "small"

    @field_validator("repo_url")
    @classmethod
    def _repo_url(cls, value: str) -> str:
        text = (value or "").strip()
        if text and not text.startswith(("http://", "https://")):
            raise ValueError("repo_url 必须以 http:// 或 https:// 开头")
        return text


class LoggingConfig(BaseModel):
    """运行日志目录；留空表示与数据目录相同。"""

    dir: str = ""


class ScheduleConfig(BaseModel):
    """定时计划：周 1-7 + 多个时间段；跨天区间按开始日归属。"""

    enabled: bool = False
    days: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5, 6, 7])
    ranges: list[str] = Field(default_factory=list)
    # 时间段结束后强制停止仍在运行的运行（包括手动启动的）。
    stop_manual: bool = False
    # 允许程序退出后由 Windows 任务计划在时间段开始时拉起。
    run_when_closed: bool = True

    @field_validator("days")
    @classmethod
    def _valid_days(cls, value: list[int]) -> list[int]:
        try:
            return normalize_days(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("ranges")
    @classmethod
    def _valid_ranges(cls, value: list[str]) -> list[str]:
        result = []
        for item in value:
            text = (item or "").strip()
            if not text:
                continue
            try:
                parse_range(text)
            except ValueError as exc:
                raise ValueError(str(exc)) from exc
            if text not in result:
                result.append(text)
        return result


class StartupConfig(BaseModel):
    """开机自启：写入 HKCU Run；可选同时拉起 QQ。"""

    enabled: bool = False
    launch_qq: bool = False


class Config(BaseModel):
    schema_version: int = 1
    app: AppConfig = Field(default_factory=AppConfig)
    platform: PlatformConfig = Field(default_factory=PlatformConfig)
    session: SessionConfig
    policy: PolicyConfig = Field(default_factory=PolicyConfig)
    perception: PerceptionConfig = Field(default_factory=PerceptionConfig)
    action: ActionConfig = Field(default_factory=ActionConfig)
    privacy: PrivacyConfig = Field(default_factory=PrivacyConfig)
    ui: UiConfig = Field(default_factory=UiConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)
    startup: StartupConfig = Field(default_factory=StartupConfig)

    @model_validator(mode="after")
    def _schema(self) -> "Config":
        if self.schema_version != 1:
            raise ValueError(f"不支持的 schema_version: {self.schema_version}")
        return self


def load_config(path: Path) -> Config:
    if not path.exists():
        raise FileNotFoundError(f"配置文件不存在: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return Config.model_validate(raw)


def save_config(config: Config, path: Path) -> None:
    """保存为 YAML；GUI 修改配置后调用，注释不会保留。"""
    payload = config.model_dump(mode="json")
    path.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
