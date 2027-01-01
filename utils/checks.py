import os
import discord
from discord.ext import commands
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


def has_guild_perm(member: discord.Member, perm_name: str) -> bool:
    """Проверяет конкретное право Discord на сервере (владелец всегда проходит)."""
    if member.id == member.guild.owner_id:
        return True
    return bool(getattr(member.guild_permissions, perm_name, False))


def get_mc_admin_ids(bot: commands.Bot | None = None) -> set[int]:
    """Возвращает множество ID администраторов MC-моста (из живого кога или .env)."""
    if bot is not None:
        cog = bot.get_cog("MCBridgeCog")
        if cog is not None and hasattr(cog, "admin_ids"):
            return set(getattr(cog, "admin_ids") or ())
    raw = os.getenv("MC_ADMIN_IDS", "")
    return {int(x.strip()) for x in raw.split(",") if x.strip().isdigit()}


async def is_super_owner(
    bot: commands.Bot,
    user: discord.abc.User,
    guild: discord.Guild | None,
) -> bool:
    """Доступ владельцу бота (Developer Portal / BOT_OWNERS) или владельцу сервера."""
    if user.id in BOT_OWNERS:
        return True
    if guild and user.id == guild.owner_id:
        return True
    try:
        return await bot.is_owner(user)
    except Exception:
        return False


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
