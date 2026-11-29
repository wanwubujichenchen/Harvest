from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import ValidationError

from qqred.app.coordinator import CandidateRegistry
from qqred.config import Config, SessionConfig, load_config, save_config
from qqred.domain.models import Candidate, CardState, CardType
from qqred.domain.policy import (
    candidate_confidence,
    is_recent_row,
    make_message_key,
    parse_card_name,
    rect_visible,
    should_skip_self,
)


def make_candidate(**overrides) -> Candidate:
    now = datetime.now()
    values = dict(
        session_id="test-group",
        account_scope="primary",
        message_key="key",
        message_row_id="row-1",
        row_index=0,
        row_count=1,
        sender="sender",
        time_text=None,
        card_text="普通红包,恭喜发财",
        title="恭喜发财",
        state=CardState.UNOPENED,
        card_type=CardType.NORMAL,
        confidence=1.0,
        identity_stable=True,
        bbox=(0, 0, 10, 10),
        first_seen=now,
        last_seen=now,
        adapter="windows_uia",
        adapter_version="2.0.29",
    )
    values.update(overrides)
    return Candidate(**values)


class ParseCardNameTest(unittest.TestCase):
    def test_normal_unopened(self) -> None:
        info = parse_card_name("普通红包,恭喜发财")
        self.assertEqual(info.card_type, CardType.NORMAL)
        self.assertEqual(info.state, CardState.UNOPENED)
        self.assertEqual(info.title, "恭喜发财")

    def test_normal_opened(self) -> None:
        info = parse_card_name("普通红包,恭喜发财,已领取")
        self.assertEqual(info.card_type, CardType.NORMAL)
        self.assertEqual(info.state, CardState.OPENED)
        self.assertEqual(info.title, "恭喜发财")

    def test_normal_already_finished(self) -> None:
        info = parse_card_name("普通红包,恭喜发财,已被领完")
        self.assertEqual(info.card_type, CardType.NORMAL)
        self.assertEqual(info.state, CardState.FINISHED)
        self.assertEqual(info.title, "恭喜发财")

    def test_normal_finished(self) -> None:
        info = parse_card_name("普通红包,恭喜发财,已领完")
        self.assertEqual(info.state, CardState.FINISHED)
        self.assertEqual(info.title, "恭喜发财")

    def test_five_types(self) -> None:
        cases = {
            "普通红包,恭喜发财": CardType.NORMAL,
            "拼手气红包,恭喜发财": CardType.LUCKY,
            "专属红包,恭喜发财": CardType.EXCLUSIVE,
            "语音红包,恭喜发财": CardType.VOICE,
            "口令红包,恭喜发财": CardType.PASSWORD,
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(parse_card_name(name).card_type, expected)

    def test_unknown_type(self) -> None:
        info = parse_card_name("神秘红包,恭喜发财")
        self.assertEqual(info.card_type, CardType.UNKNOWN)

    def test_full_width_comma(self) -> None:
        info = parse_card_name("普通红包，恭喜发财，已领取")
        self.assertEqual(info.card_type, CardType.NORMAL)
        self.assertEqual(info.state, CardState.OPENED)
        self.assertEqual(info.title, "恭喜发财")


class PolicyTest(unittest.TestCase):
    def test_message_key_prefers_row_id(self) -> None:
        first = make_message_key(
            account_scope="primary",
            session_id="test-group",
            row_id="7711741492299229538",
            sender="a",
            card_text="普通红包,恭喜发财",
            ordinal=0,
        )
        second = make_message_key(
            account_scope="primary",
            session_id="test-group",
            row_id="7711741492299229538",
            sender="b",
            card_text="changed",
            ordinal=9,
        )
        self.assertEqual(first, second)

    def test_message_key_fallback_changes_with_ordinal(self) -> None:
        first = make_message_key(
            account_scope="primary",
            session_id="test-group",
            row_id=None,
            sender="a",
            card_text="普通红包,恭喜发财",
            ordinal=0,
        )
        second = make_message_key(
            account_scope="primary",
            session_id="test-group",
            row_id=None,
            sender="a",
            card_text="普通红包,恭喜发财",
            ordinal=1,
        )
        self.assertNotEqual(first, second)

    def test_rect_visible(self) -> None:
        viewport = (313, 268, 978, 690)
        self.assertTrue(rect_visible((388, 466, 523, 670), viewport))
        self.assertFalse(rect_visible((388, -100, 523, -10), viewport))
        self.assertFalse(rect_visible(None, viewport))

    def test_is_recent_row(self) -> None:
        self.assertTrue(is_recent_row(9, 10, 3))
        self.assertTrue(is_recent_row(7, 10, 3))
        self.assertFalse(is_recent_row(6, 10, 3))
        self.assertFalse(is_recent_row(None, 10, 3))

    def test_confidence(self) -> None:
        self.assertEqual(
            candidate_confidence(row_id="r", type_known=True, state_known=True), 1.0
        )
        self.assertEqual(
            candidate_confidence(row_id="r", type_known=True, state_known=False), 0.9
        )
        self.assertEqual(
            candidate_confidence(row_id=None, type_known=True, state_known=True), 0.6
        )

    def test_skip_self(self) -> None:
        self.assertTrue(should_skip_self("me", "me", True))
        self.assertFalse(should_skip_self("me", "me", False))
        self.assertFalse(should_skip_self("other", "me", True))


class RegistryTest(unittest.TestCase):
    def test_discovered_then_state_changed(self) -> None:
        registry = CandidateRegistry(ttl_seconds=60)
        candidate = make_candidate()
        event, record = registry.observe(candidate)
        self.assertEqual(event, "candidate_discovered")
        self.assertEqual(record.last_state, CardState.UNOPENED)

        event, _ = registry.observe(candidate)
        self.assertIsNone(event)

        opened = make_candidate(state=CardState.OPENED)
        event, record = registry.observe(opened)
        self.assertEqual(event, "candidate_state_changed")
        self.assertEqual(record.last_state, CardState.OPENED)

    def test_prune(self) -> None:
        registry = CandidateRegistry(ttl_seconds=1)
        candidate = make_candidate()
        registry.observe(candidate)
        removed = registry.prune(datetime.now() + timedelta(seconds=2))
        self.assertEqual(removed, 1)
        self.assertEqual(registry.records, {})


class ConfigTest(unittest.TestCase):
    def test_current_config(self) -> None:
        config = load_config(Path(__file__).parents[1] / "config.yaml")
        self.assertEqual(config.app.mode, "automatic")
        self.assertEqual(config.session.window_title, "QQ")
        self.assertEqual(config.session.window_mode, "independent_windows")
        self.assertIsNone(config.session.target_chat)
        self.assertEqual(config.policy.allowed_types, [CardType.NORMAL, CardType.LUCKY])
        self.assertTrue(config.ui.exit_prompt_enabled)
        self.assertEqual(config.ui.exit_default_action, "quit")

    def test_packaging_default_config_is_neutral(self) -> None:
        path = Path(__file__).parents[1] / "packaging" / "config.yaml"
        config = load_config(path)
        self.assertNotEqual(config.session.id, "test-group")
        self.assertEqual(config.platform.qq_path, "")
        self.assertEqual(config.platform.expected_app_version, "")
        self.assertEqual(config.ui.layout, "standard")
        self.assertEqual(config.ui.pacman_mode, "small")
        self.assertEqual(config.perception.fresh_row_window, 3)
        self.assertFalse(config.schedule.enabled)

    def test_main_mode_requires_target_chat(self) -> None:
        with self.assertRaises(ValidationError):
            SessionConfig(id="x", window_title="QQ", window_mode="main")

    def test_independent_mode_without_target_chat(self) -> None:
        session = SessionConfig(id="x", window_title="测试群")
        self.assertEqual(session.window_mode, "independent")
        auto = SessionConfig(id="x", window_mode="independent_windows")
        self.assertEqual(auto.window_mode, "independent_windows")
        self.assertIsNone(auto.target_chat)

    def test_ui_defaults(self) -> None:
        config = Config(session=SessionConfig(window_title="测试群"))
        self.assertTrue(config.ui.exit_prompt_enabled)
        self.assertEqual(config.ui.exit_default_action, "quit")
        self.assertFalse(config.ui.exit_close_qq)
        self.assertFalse(config.ui.clear_log_on_run)
        self.assertEqual(config.ui.config_apply_mode, "immediate")
        self.assertEqual(config.ui.pacman_mode, "small")
        self.assertFalse(config.policy.skip_self)
        self.assertFalse(config.schedule.stop_manual)
        self.assertTrue(config.schedule.run_when_closed)

    def test_only_normal_and_lucky_are_allowed(self) -> None:
        for type_name in ("exclusive", "voice", "password"):
            with self.assertRaises(ValidationError):
                Config.model_validate(
                    {
                        "session": {"window_title": "x"},
                        "policy": {"allowed_types": [type_name]},
                    }
                )
        config = Config.model_validate(
            {
                "session": {"window_title": "x"},
                "policy": {"allowed_types": ["normal", "lucky"]},
            }
        )
        self.assertEqual(
            config.policy.allowed_types, [CardType.NORMAL, CardType.LUCKY]
        )

    def test_save_config_roundtrip(self) -> None:
        config = Config(
            session=SessionConfig(
                window_title="QQ",
                window_mode="main",
                target_chat="示例群",
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            save_config(config, path)
            loaded = load_config(path)
        self.assertEqual(loaded.session.target_chat, "示例群")
        self.assertEqual(loaded.session.window_mode, "main")
        self.assertEqual(loaded.policy.allowed_types, [CardType.NORMAL])

    def test_low_poll_interval_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            Config.model_validate(
                {
                    "session": {"window_title": "x"},
                    "perception": {"poll_interval_ms": 50},
                }
            )

    def test_schema_version_is_checked(self) -> None:
        with self.assertRaises(ValidationError):
            Config.model_validate(
                {"schema_version": 2, "session": {"window_title": "x"}}
            )


class GroupWindowHelperTest(unittest.TestCase):
    def test_truncated_title_matches_header(self) -> None:
        from qqred.adapters.uia_windows import title_matches_header

        self.assertTrue(
            title_matches_header("示例群二…", "示例群二")
        )
        self.assertTrue(title_matches_header("示例群", "示例群"))
        self.assertTrue(title_matches_header("示例群(3)", "示例群"))
        self.assertFalse(title_matches_header("QQ", "123456789示例名称"))

    def test_duplicate_group_names_get_hwnd_suffix(self) -> None:
        from qqred.adapters.uia_windows import GroupWindow, _finalize

        def group(hwnd: int) -> GroupWindow:
            return GroupWindow(
                pid=1,
                hwnd=hwnd,
                title="测试群",
                class_name="Chrome_WidgetWin_1",
                rect=(0, 0, 100, 100),
                control=None,
                group_name="测试群",
            )

        unique = _finalize([group(0x11)])
        self.assertEqual(unique[0].display_name, "测试群")
        self.assertEqual(unique[0].group_key, "测试群")

        duplicated = _finalize([group(0x11), group(0x22)])
        self.assertTrue(all("0x" in item.display_name for item in duplicated))
        self.assertEqual(len({item.group_key for item in duplicated}), 2)


if __name__ == "__main__":
    unittest.main()
