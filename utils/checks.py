import discord
import config

# Впиши сюда свой личный Discord ID (чтобы права работали на любом сервере без привязки к ролям)
BOT_OWNERS = {
    123456789012345678,  # <-- ЗАМЕНИ НА СВОЙ DISCORD ID
}

BOSS_ROLE_NAMES = {
    "👑 Owner",
    "Project Lead Admin",
    "Discord Lead Admin",
    "Lead Tech Admin",
    "Curator",
    "Discord Admin",
    "Tech Admin",
    "Staff Manager",
}

STAFF_ROLE_NAMES = BOSS_ROLE_NAMES | {
    "Sr. Moderator",
    "Moderator",
    "Jr. Moderator",
    "Trainee",
    "Ticket Support",
    "Builder",
    "Tester",
}


def is_boss(member: discord.Member) -> bool:
    """Проверяет, относится ли участник к руководству или администрации."""
    if member.id in BOT_OWNERS:
        return True
    if member.id == member.guild.owner_id:
        return True
    if member.guild_permissions.administrator:
        return True
    boss_ids = set(getattr(config, "BOSS_ROLES", []))
    return any(role.id in boss_ids or role.name in BOSS_ROLE_NAMES for role in member.roles)


def is_staff(member: discord.Member) -> bool:
    """Проверяет, относится ли участник к персоналу проекта."""
    if is_boss(member):
        return True
    staff_ids = set(getattr(config, "STAFF_ROLES", []))
    return any(role.id in staff_ids or role.name in STAFF_ROLE_NAMES for role in member.roles)