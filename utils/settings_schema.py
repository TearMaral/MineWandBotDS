from dataclasses import dataclass
from typing import Literal

import config

SettingKind = Literal["text_channel", "voice_channel", "category", "role", "bool"]


@dataclass(frozen=True)
class SettingDef:
    key: str
    section: str
    label: str
    kind: SettingKind
    default_key: str | None = None
    default_value: object = None
    description: str = ""


def _channel_label(key: str, keywords: tuple[str, ...]) -> str:
    if keywords:
        return keywords[0].replace("-", " ").capitalize()
    return key.removeprefix("CH_").removeprefix("CAT_").replace("_", " ").capitalize()


def _channel_setting(key: str, definition: tuple[str, tuple[str, ...], tuple[str, ...]]) -> SettingDef:
    kind, keywords, _ = definition
    if kind == "category":
        section = "Категории"
        setting_kind: SettingKind = "category"
    elif kind == "voice":
        section = "Каналы"
        setting_kind = "voice_channel"
    else:
        section = "Каналы"
        setting_kind = "text_channel"
    return SettingDef(
        key=key,
        section=section,
        label=_channel_label(key, keywords),
        kind=setting_kind,
        description=f"Исходное назначение определяется конфигурацией `{key}`.",
    )


SETTINGS: list[SettingDef] = [
    *[
        _channel_setting(key, definition)
        for key, definition in config.CHANNEL_DEFINITIONS.items()
    ],
    *[
        SettingDef(
            key=key,
            section="Роли",
            label=role_name,
            kind="role",
            description=f"Исходная роль определяется конфигурацией `{key}`.",
        )
        for key, role_name in config.ROLE_DEFINITIONS.items()
    ],
    *[
        SettingDef(
            key=f"FORM_ENABLED:{form_key}",
            section="Параметры",
            label=f"Набор: {form_name}",
            kind="bool",
            default_key=form_key,
            default_value=config.ENABLED_FORMS.get(form_key, True),
            description="Определяет, можно ли подать заявку на эту должность.",
        )
        for form_key, form_name in (
            ("moderator", "Модератор"),
            ("builder", "Билдер"),
            ("tester", "Тестер"),
            ("coder", "Разработчик"),
            ("techadmin", "Технический администратор"),
        )
    ],
]

SETTINGS_BY_KEY: dict[str, SettingDef] = {setting.key: setting for setting in SETTINGS}
SECTIONS: list[str] = list(dict.fromkeys(setting.section for setting in SETTINGS))
