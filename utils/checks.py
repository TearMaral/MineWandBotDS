import discord
import config

# Впиши сюда свой личный Discord ID (и при необходимости ID второго владельца)
BOT_OWNERS = {
    1039880910960603210,  # <-- ЗАМЕНИ НА СВОЙ DISCORD ID
}


def is_boss(member: discord.Member) -> bool:
    """Проверяет, является ли участник разработчиком бота, Owner, Administrator DS или Куратором."""
    if member.id in BOT_OWNERS:
        return True
    if member.id == member.guild.owner_id:
        return True
    if member.guild_permissions.administrator:
        return True
    return any(role.id in config.BOSS_ROLES for role in member.roles)


def is_staff(member: discord.Member) -> bool:
    """Проверяет, относится ли участник к персоналу проекта."""
    if is_boss(member):
        return True
    all_staff = set(config.STAFF_ROLES + [config.ROLE_TESTER])
    return any(role.id in all_staff for role in member.roles)
