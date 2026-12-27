from __future__ import annotations

# jobs/afk_mover.py
#
# Moves idle members out of the Speak Now voice tables into the AFK channel
# (EN server only). Checked once a minute. A member is moved when one of these
# has lasted without a break:
#   - deafened (they cannot hear anyone):      AFK_DEAF_MINUTES   (default 10)
#   - alone in the table:                      AFK_ALONE_MINUTES  (default 30)
#   - muted while others are there:            AFK_MUTED_MINUTES  (default 60)
#
# Quiet by design: no DM and no message in the channel. The reason goes to the
# audit log only. Admins (Manage Server) are never moved.
# Off unless AFK_MOVE_ENABLED=true (README: features default to OFF).

import logging
import os
import time
from typing import Callable

import discord
from discord.ext import tasks

log = logging.getLogger("jobs.afk_mover")

DEFAULT_AFK_CHANNEL_ID = 1456557885285994506


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


AFK_MOVE_ENABLED: bool = os.getenv("AFK_MOVE_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
AFK_MOVE_CHANNEL_ID: int = _env_int("AFK_MOVE_CHANNEL_ID", DEFAULT_AFK_CHANNEL_ID)
AFK_DEAF_MINUTES: int = _env_int("AFK_DEAF_MINUTES", 10)
AFK_ALONE_MINUTES: int = _env_int("AFK_ALONE_MINUTES", 30)
AFK_MUTED_MINUTES: int = _env_int("AFK_MUTED_MINUTES", 60)


def idle_conditions(member: discord.Member, channel: discord.VoiceChannel) -> set[str]:
    """Which idle conditions are true for this member right now."""
    voice = member.voice
    if voice is None:
        return set()
    found: set[str] = set()
    if voice.self_deaf or voice.deaf:
        found.add("deaf")
    others = [m for m in channel.members if not m.bot and m.id != member.id]
    if not others:
        found.add("alone")
    elif voice.self_mute or voice.mute:
        found.add("muted")
    return found


def limits_seconds() -> dict[str, int]:
    return {
        "deaf": AFK_DEAF_MINUTES * 60,
        "alone": AFK_ALONE_MINUTES * 60,
        "muted": AFK_MUTED_MINUTES * 60,
    }


REASON_TEXT = {
    "deaf": "deafened",
    "alone": "alone in the channel",
    "muted": "muted",
}


class AfkMover:
    def __init__(
        self,
        *,
        bot: discord.Client,
        guild_id: int,
        is_table: Callable[[discord.Guild, object], bool],
    ) -> None:
        self.bot = bot
        self.guild_id = guild_id
        self.is_table = is_table
        # (user_id, condition) -> (channel_id, since_epoch)
        self._since: dict[tuple[int, str], tuple[int, float]] = {}
        if AFK_MOVE_ENABLED:
            self._tick.start()
            log.info(
                "AfkMover started: deaf=%sm alone=%sm muted=%sm -> channel %s",
                AFK_DEAF_MINUTES, AFK_ALONE_MINUTES, AFK_MUTED_MINUTES, AFK_MOVE_CHANNEL_ID,
            )
        else:
            log.info("AfkMover off (set AFK_MOVE_ENABLED=true to turn it on).")

    @tasks.loop(minutes=1)
    async def _tick(self) -> None:
        try:
            await self.scan(now=time.time())
        except Exception:
            log.exception("AfkMover: scan failed")

    async def scan(self, *, now: float) -> list[tuple[int, str]]:
        guild = self.bot.get_guild(self.guild_id)
        if guild is None:
            return []
        afk_channel = guild.get_channel(AFK_MOVE_CHANNEL_ID)
        if not isinstance(afk_channel, discord.VoiceChannel):
            log.warning("AfkMover: AFK channel %s not found", AFK_MOVE_CHANNEL_ID)
            return []

        limits = limits_seconds()
        seen: set[tuple[int, str]] = set()
        moved: list[tuple[int, str]] = []

        for channel in guild.voice_channels:
            if channel.id == afk_channel.id or not self.is_table(guild, channel):
                continue
            for member in list(channel.members):
                if member.bot or member.guild_permissions.manage_guild:
                    continue
                conditions = idle_conditions(member, channel)
                reason = None
                for cond in conditions:
                    key = (member.id, cond)
                    seen.add(key)
                    prev = self._since.get(key)
                    if prev is None or prev[0] != channel.id:
                        self._since[key] = (channel.id, now)
                        continue
                    if now - prev[1] >= limits[cond] and reason is None:
                        reason = cond
                if reason is None:
                    continue
                minutes = limits[reason] // 60
                try:
                    await member.move_to(
                        afk_channel,
                        reason=f"AFK: {REASON_TEXT[reason]} for {minutes} minutes",
                    )
                    moved.append((member.id, reason))
                    log.info("AfkMover: moved user=%s from %s (%s)", member.id, channel.id, reason)
                except (discord.Forbidden, discord.HTTPException):
                    log.exception("AfkMover: could not move user=%s", member.id)
                for cond in conditions:
                    self._since.pop((member.id, cond), None)
                    seen.discard((member.id, cond))

        # Forget timers for anyone who is no longer idle or left.
        for key in [k for k in self._since if k not in seen]:
            self._since.pop(key, None)
        return moved
