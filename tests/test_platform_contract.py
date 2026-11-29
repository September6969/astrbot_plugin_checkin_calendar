"""平台标识和公开配置的兼容约束。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrbot_plugin_checkin_calendar.adapters.common import actor_key, event_identity, message_key
from astrbot_plugin_checkin_calendar.config import PluginSettings


def test_schema_defaults_match_runtime():
    path = Path(__file__).resolve().parents[1] / "_conf_schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    settings = PluginSettings.from_mapping(None)
    values = {key: getattr(settings, key) for key in schema}
    values["timezone"] = values["timezone"].key
    assert values == {key: value["default"] for key, value in schema.items()}


def test_configuration_clamps_values_and_rejects_bad_timezone():
    settings = PluginSettings.from_mapping({
        "cooldown": "-2", "blast_cooldown_minutes": 300_000,
        "blast_max_percent": False, "cooldown_reset_admin_qq": " 123456 ",
        "gacha_gif_buffer_seconds": "8.5", "gacha_result_format": " JPEG ",
        "roulette_delay_seconds": "bad",
    })
    assert (settings.cooldown, settings.blast_cooldown_minutes, settings.blast_max_percent) == (0, 10_080, 80)
    assert settings.cooldown_reset_admin_qq == "123456"
    assert settings.gacha_gif_buffer_seconds == 5.0
    assert settings.gacha_result_format == "jpeg"
    assert settings.roulette_delay_seconds == 4.5
    with pytest.raises(KeyError):
        PluginSettings.from_mapping({"timezone": "Invalid/Zone"})


def test_identity_and_message_keys_preserve_serialization_and_missing_id_rules():
    event = SimpleNamespace(
        get_platform_id=lambda: "平台",
        get_self_id=lambda: 123,
        get_sender_id=lambda: "甲",
        message_obj=SimpleNamespace(message_id=27),
        unified_msg_origin="群",
    )
    assert actor_key(*event_identity(event)) == '["平台", "123", "甲"]'
    assert message_key(event) == r'["\u7fa4", "27"]'
    assert message_key(event, prefix="mold") == r'["mold", "\u7fa4", "27"]'
    event.message_obj.message_id = None
    assert message_key(event) != message_key(event)
    assert message_key(event, prefix="reset_cooldown", generate=False) is None
