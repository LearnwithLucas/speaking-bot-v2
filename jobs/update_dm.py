from __future__ import annotations

# jobs/update_dm.py
#
# One-off "what's new" DM to recent speakers. One instance per server; the NL
# one is in Dutch and only names features that are on in the NL server.
# Recipients: members still in the server with voice time in the last 60 days,
# not bots, not joined in the last 7 days, not opted out of update DMs, and
# not already sent this campaign. Sent slowly in the background.

import asyncio
import logging
import random
import time
from typing import Any, Awaitable, Callable

import discord

log = logging.getLogger("jobs.update_dm")

CAMPAIGN = "update_2026_11"
LOOKBACK_DAYS = 60
NEW_MEMBER_DAYS = 7
GAP_SECONDS = (3.0, 5.0)
MAX_RATE_LIMITS_IN_A_ROW = 3

UPDATE_TEXT = """\
Hi {name}! We made some changes to the café:
- Café Hour: every day at 19:00 Amsterdam time in Open Conversation. Other learners will be there.
- /profile: see your speaking time, the people you talked with and your achievements.
- Speaking roles: you get a new role at 1, 3, 10, 20, 50 and 100 hours.
- The CAFE tag: show you're part of the café next to your name.
See you in voice!\
"""


CAMPAIGN_NL = "update_nl_2027_01"


def nl_update_text(server: Any) -> str:
    """Dutch update DM. Lists only what is on in the NL server."""
    lines = ["Hoi {name}, er is nieuws in het café:"]
    if server.cafe_hour_enabled and server.cafe_hour_time:
        lines.append(f"- Café-uur: elke dag om {server.cafe_hour_time} (Amsterdamse tijd) in Open Gesprek. Dan zijn er ook andere leerlingen.")
    lines.append("- /profile: zie je spreektijd, met wie je gepraat hebt en je prestaties.")
    if any(rid for _t, _n, rid in server.milestone_roles):
        lines.append("- Spreekrollen: je krijgt een nieuwe rol bij 1, 3, 10, 20, 50 en 100 uur.")
    if server.server_tag_enabled:
        lines.append("- De CAFE-tag: laat naast je naam zien dat je bij het café hoort.")
    lines.append("Tot in voice!")
    return "\n".join(lines)


async def _optout(interaction: discord.Interaction, button: discord.ui.Button, view: discord.ui.View, *, is_nl: bool) -> None:
    bot = interaction.client
    guild_id = getattr(bot, "dutch_guild_id" if is_nl else "guild_id", None)
    await bot.repo.dm_optout_set(guild_id, interaction.user.id, "updates", int(time.time()))
    log.info("UpdateDM: opt-out user=%s guild=%s", interaction.user.id, guild_id)
    button.disabled = True
    await interaction.response.edit_message(view=view)
    await interaction.followup.send(
        "Klaar. Je krijgt geen updateberichten meer van het café." if is_nl
        else "Done. You won't get update messages from the café anymore."
    )


class UpdateOptOutView(discord.ui.View):
    """Persistent button under update DMs. The member is interaction.user."""

    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Don't send me update messages", style=discord.ButtonStyle.secondary, custom_id="update_dm:optout:v1")
    async def optout(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await _optout(interaction, button, self, is_nl=False)


class UpdateOptOutViewNL(discord.ui.View):
    """Persistent button under Dutch update DMs."""

    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Stuur mij geen updateberichten", style=discord.ButtonStyle.secondary, custom_id="update_dm:optout:nl:v1")
    async def optout(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await _optout(interaction, button, self, is_nl=True)


class UpdateDM:
    def __init__(self, *, bot: discord.Client, repo: Any, server: Any) -> None:
        self.bot = bot
        self.repo = repo
        self.server = server
        self.is_nl = server.is_nl
        self.guild_id = server.guild_id
        self.campaign = CAMPAIGN_NL if server.is_nl else CAMPAIGN
        self.template = nl_update_text(server) if server.is_nl else UPDATE_TEXT
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def recipients(self) -> list[discord.Member]:
        guild = self.bot.get_guild(self.guild_id)
        if guild is None:
            return []
        now = time.time()
        since = int(now - LOOKBACK_DAYS * 86400)
        ids = await self.repo.broadcast_recipients(self.guild_id, self.campaign, since)
        result = []
        for uid in ids:
            member = guild.get_member(uid)
            if member is None or member.bot:
                continue
            if member.joined_at and now - member.joined_at.timestamp() < NEW_MEMBER_DAYS * 86400:
                continue  # they just got the welcome DM
            result.append(member)
        return result

    def text_for(self, member: discord.abc.User) -> str:
        return self.template.format(name=member.display_name)

    def start(self, members: list[discord.Member], report: Callable[[str], Awaitable[None]]) -> bool:
        if self.running:
            return False
        self._task = asyncio.create_task(self._send_all(members, report))
        return True

    async def _send_all(self, members: list[discord.Member], report: Callable[[str], Awaitable[None]]) -> None:
        sent = closed = skipped = 0
        rate_limited_in_a_row = 0
        stopped = False
        for member in members:
            # Re-check right before sending: opt-outs and earlier sends win.
            if member.id not in {m.id for m in await self.recipients()}:
                skipped += 1
                continue
            try:
                await member.send(self.text_for(member), view=UpdateOptOutViewNL() if self.is_nl else UpdateOptOutView())
                await self.repo.broadcast_mark(self.guild_id, member.id, self.campaign, "sent", int(time.time()))
                sent += 1
                rate_limited_in_a_row = 0
            except discord.Forbidden:
                await self.repo.broadcast_mark(self.guild_id, member.id, self.campaign, "closed", int(time.time()))
                closed += 1
                log.debug("UpdateDM: DMs closed user=%s", member.id)
            except discord.HTTPException as e:
                if e.status == 429:
                    rate_limited_in_a_row += 1
                    log.warning("UpdateDM: rate limited (%s in a row)", rate_limited_in_a_row)
                    if rate_limited_in_a_row > MAX_RATE_LIMITS_IN_A_ROW:
                        log.warning("UpdateDM: stopping after %s rate limits in a row", rate_limited_in_a_row)
                        stopped = True
                        break
                    await asyncio.sleep(30)
                else:
                    log.warning("UpdateDM: send failed user=%s (%s)", member.id, e)
            await asyncio.sleep(random.uniform(*GAP_SECONDS))

        optouts = await self.repo.dm_optout_count(self.guild_id, "updates")
        summary = (
            f"Update DM [{self.server.label}] ({self.campaign}){' **stopped early** (rate limits)' if stopped else ''}: "
            f"sent **{sent}**, closed DMs **{closed}**, skipped **{skipped}**, "
            f"opted out (all time) **{optouts}**, total in this run **{len(members)}**."
        )
        log.info(summary)
        try:
            await report(summary)
        except Exception:
            log.exception("UpdateDM: could not post the summary")
