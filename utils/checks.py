import os
import discord
import config
from utils.settings import settings


def _load_bot_owners() -> set[int]:
    owners: set[int] = set()
    raw = os.getenv("BOT_OWNERS", "")
    for part in raw.replace(";", ",").split(","):
        token = part.strip()
        if token.isdigit():
            owners.add(int(token))
    return owners


# ID владельцев берутся из переменной BOT_OWNERS в .env (через запятую)
BOT_OWNERS: set[int] = _load_bot_owners()

def _has_role_key(member: discord.Member, role_keys: tuple[str, ...]) -> bool:
    member_role_ids = {role.id for role in member.roles}
    for key in role_keys:
        role = settings.resolve_role(member.guild, key)
        if role and role.id in member_role_ids:
            return True
        if not settings.has_override(member.guild.id, key):
            default_name = config.ROLE_DEFINITIONS.get(key)
            if default_name and any(role.name == default_name for role in member.roles):
                return True
    return False


def is_boss(member: discord.abc.User | discord.Member) -> bool:
    """Проверяет, относится ли участник к руководству или администрации."""
    if not isinstance(member, discord.Member) or not member.guild:
        return member.id in BOT_OWNERS
    if member.id in BOT_OWNERS:
        return True
    if member.id == member.guild.owner_id:
        return True
    if member.guild_permissions.administrator:
        return True
    return _has_role_key(member, config.BOSS_ROLE_KEYS)


def is_moderator(member: discord.abc.User | discord.Member) -> bool:
    """Проверяет право на модерацию (без Builder/Tester/Trainee/Ticket Support)."""
    if not isinstance(member, discord.Member) or not member.guild:
        return False
    if is_boss(member):
        return True
    return _has_role_key(member, config.MOD_ROLE_KEYS)


def is_staff(member: discord.abc.User | discord.Member) -> bool:
    """Проверяет, относится ли участник к персоналу проекта."""
    if not isinstance(member, discord.Member) or not member.guild:
        return False
    if is_boss(member):
        return True
    return _has_role_key(member, config.STAFF_ROLE_KEYS)
