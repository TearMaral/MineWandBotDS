import os
import discord
import config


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

BOSS_ROLE_NAMES = {
    "👑 Owner",
    "Project Lead Admin",
    "Discord Lead Admin",
    "Lead Tech. Admin",
    "Curator",
    "Discord Admin",
    "Tech Admin",
    "Staff Manager",
}

MOD_ROLE_NAMES = BOSS_ROLE_NAMES | {
    "Sr. Moderator",
    "Moderator",
    "Jr. Moderator",
}

STAFF_ROLE_NAMES = MOD_ROLE_NAMES | {
    "Trainee",
    "Ticket Support",
    "Builder",
    "Tester",
}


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
    boss_ids = set(getattr(config, "BOSS_ROLES", []))
    return any(role.id in boss_ids or role.name in BOSS_ROLE_NAMES for role in member.roles)


def is_moderator(member: discord.abc.User | discord.Member) -> bool:
    """Проверяет право на модерацию (без Builder/Tester/Trainee/Ticket Support)."""
    if not isinstance(member, discord.Member) or not member.guild:
        return False
    if is_boss(member):
        return True
    mod_ids = set(getattr(config, "MOD_ROLES", []))
    return any(role.id in mod_ids or role.name in MOD_ROLE_NAMES for role in member.roles)


def is_staff(member: discord.abc.User | discord.Member) -> bool:
    """Проверяет, относится ли участник к персоналу проекта."""
    if not isinstance(member, discord.Member) or not member.guild:
        return False
    if is_boss(member):
        return True
    staff_ids = set(getattr(config, "STAFF_ROLES", []))
    return any(role.id in staff_ids or role.name in STAFF_ROLE_NAMES for role in member.roles)
