from __future__ import annotations

# jobs/hosts.py
#
# Conversation Host invites (EN, and NL once NL_HOSTS_ENABLED=true).
#
# At 20 hours of voice time, a member who joined the server 30+ days ago and
# was never invited gets one DM: what a host does, with "Yes, I'd like to host"
# and "Not now". A yes posts a card in #admin-suggestions for Lucas to approve
# or decline. Approve gives the Conversation Host role and sends a short guide.
# Every outcome is stored, and nobody gets a second invite.

import datetime as dt
import logging
import re
import time
from typing import Any

import discord

from config import Server

log = logging.getLogger("jobs.hosts")

HOST_INVITE_HOURS = 20
HOST_MIN_MEMBER_DAYS = 30
ADMIN_SUGGESTIONS_CHANNEL_ID = 1530193017053642805

INVITE_DM = """\
Thank you. You've now spent 20 hours speaking in voice here, and that helps everyone around you.

Would you like to be a Conversation Host? A host:
- opens a table and waits for people to join
- welcomes newcomers and helps them say their first sentence
- keeps the table calm and friendly

It's about 1 hour a week, when it suits you. You don't need to teach anything.\
"""

HOST_GUIDE_DM = """\
You're now a Conversation Host. Thank you.

How to host:
1. Once a week, open a Table for 2 or a Table for 4 and stay for about an hour.
2. When someone new joins, say hi and ask an easy question.
3. Stuck for a topic? Type /topics and pick a card.
4. Keep it friendly. If something goes wrong, send Lucas a message.

You don't need to correct people. Your job is to help them keep talking.\
"""

INVITE_DM_NL = """\
Dankjewel. Je hebt hier nu 20 uur in voice gesproken. Daar heeft iedereen om je heen iets aan.

Wil je Gesprekshost worden? Een host:
- opent een tafel en wacht tot er mensen komen
- heet nieuwe leden welkom en helpt ze hun eerste zin te zeggen
- houdt de tafel rustig en vriendelijk

Het is ongeveer 1 uur per week, wanneer het jou uitkomt. Je hoeft geen les te geven.\
"""

HOST_GUIDE_DM_NL = """\
Je bent nu Gesprekshost. Dankjewel.

Zo host je:
1. Open een keer per week een tafel en blijf ongeveer een uur.
2. Komt er iemand nieuw binnen? Zeg hoi en stel een makkelijke vraag.
3. Weet je geen onderwerp? Typ /topics en kies een kaart.
4. Houd het vriendelijk. Gaat er iets mis? Stuur Lucas een bericht.

Je hoeft mensen niet te verbeteren. Jouw taak is ze te helpen blijven praten.\
"""

TEXTS = {
    False: {
        "invite": INVITE_DM,
        "guide": HOST_GUIDE_DM,
        "answered": "You already answered this one. Thank you.",
        "not_now": "\n\nNo problem. Thank you for practising with us.",
        "yes": "\n\nThank you. Lucas will get back to you soon.",
    },
    True: {
        "invite": INVITE_DM_NL,
        "guide": HOST_GUIDE_DM_NL,
        "answered": "Je hebt hier al op gereageerd. Dankjewel.",
        "not_now": "\n\nGeen probleem. Bedankt dat je met ons oefent.",
        "yes": "\n\nDankjewel. Lucas laat snel van zich horen.",
    },
}


def _hours(seconds: int) -> str:
    return f"{seconds / 3600:.1f}h"


class HostInviteView(discord.ui.View):
    """Persistent buttons under the invite DM. The member is interaction.user."""

    def __init__(self, hosts: "HostInvites | None" = None) -> None:
        super().__init__(timeout=None)
        self.hosts = hosts

    @discord.ui.button(label="Yes, I'd like to host", style=discord.ButtonStyle.success, custom_id="host_invite:yes:v1")
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await _hosts(interaction).answer(interaction, "yes", is_nl=False)

    @discord.ui.button(label="Not now", style=discord.ButtonStyle.secondary, custom_id="host_invite:not_now:v1")
    async def not_now(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await _hosts(interaction).answer(interaction, "not_now", is_nl=False)


class HostInviteViewNL(discord.ui.View):
    """Persistent buttons under the Dutch invite DM."""

    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Ja, ik wil graag hosten", style=discord.ButtonStyle.success, custom_id="host_invite:yes:nl:v1")
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await _hosts(interaction).answer(interaction, "yes", is_nl=True)

    @discord.ui.button(label="Nu niet", style=discord.ButtonStyle.secondary, custom_id="host_invite:not_now:nl:v1")
    async def not_now(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await _hosts(interaction).answer(interaction, "not_now", is_nl=True)


class HostReviewButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"host_review:(?P<action>approve|decline):(?P<uid>\d+)(?::(?P<gid>\d+))?",
):
    """Approve / Decline on the admin card. Survives restarts (user and server ID are in the custom_id).
    Old EN cards have no server ID and mean the EN server."""

    def __init__(self, action: str, user_id: int, guild_id: int | None = None) -> None:
        suffix = f":{guild_id}" if guild_id else ""
        super().__init__(
            discord.ui.Button(
                label="Approve" if action == "approve" else "Decline",
                style=discord.ButtonStyle.success if action == "approve" else discord.ButtonStyle.danger,
                custom_id=f"host_review:{action}:{user_id}{suffix}",
            )
        )
        self.action = action
        self.user_id = user_id
        self.guild_id = guild_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(match["action"], int(match["uid"]), int(match["gid"]) if match["gid"] else None)

    async def callback(self, interaction: discord.Interaction) -> None:
        await _hosts(interaction).decide(interaction, self.action, self.user_id, self.guild_id)


def _hosts(interaction: discord.Interaction) -> "HostInvites":
    return getattr(interaction.client, "host_invites")


class HostInvites:
    def __init__(self, *, bot: discord.Client, repo: Any, servers: dict[int, Server]) -> None:
        self.bot = bot
        self.repo = repo
        # Only servers where host invites are on.
        self.servers = {gid: srv for gid, srv in servers.items() if srv.hosts_enabled}
        self.en_guild_id = next((gid for gid, srv in servers.items() if not srv.is_nl), 0)
        for srv in self.servers.values():
            if not srv.host_role_id:
                log.warning("Hosts [%s]: no host role ID set; approvals can't give the role", srv.label)

    def _server_for_dm(self, is_nl: bool) -> Server | None:
        return next((srv for srv in self.servers.values() if srv.is_nl == is_nl), None)

    async def maybe_invite(self, member: discord.Member, seconds: int) -> None:
        server = self.servers.get(member.guild.id)
        if server is None or member.bot:
            return
        if seconds < HOST_INVITE_HOURS * 3600:
            return
        if member.joined_at is None:
            return
        joined_days = (discord.utils.utcnow() - member.joined_at).days
        if joined_days < HOST_MIN_MEMBER_DAYS:
            return
        if server.host_role_id and member.get_role(server.host_role_id):
            return  # already a host

        # Record first, so a crash can never send a second invite.
        if not await self.repo.host_invite_create(member.guild.id, member.id, int(time.time())):
            return
        try:
            view = HostInviteViewNL() if server.is_nl else HostInviteView()
            await member.send(TEXTS[server.is_nl]["invite"], view=view)
            log.info("Hosts [%s]: invite sent user=%s", server.label, member.id)
        except discord.Forbidden:
            log.info("Hosts: invite DM blocked user=%s", member.id)
        except Exception:
            log.exception("Hosts: invite DM failed user=%s", member.id)

    async def answer(self, interaction: discord.Interaction, answer: str, *, is_nl: bool = False) -> None:
        user = interaction.user
        server = self._server_for_dm(is_nl)
        texts = TEXTS[is_nl]
        if server is None:
            await interaction.response.send_message(texts["answered"])
            return
        stored = await self.repo.host_invite_answer(server.guild_id, user.id, answer, int(time.time()))
        if not stored:
            await interaction.response.send_message(texts["answered"])
            return

        if answer == "not_now":
            await interaction.response.edit_message(content=texts["invite"] + texts["not_now"], view=None)
            log.info("Hosts [%s]: not now user=%s", server.label, user.id)
            return

        await interaction.response.edit_message(content=texts["invite"] + texts["yes"], view=None)
        await self._post_review_card(server, user.id)
        log.info("Hosts [%s]: yes user=%s", server.label, user.id)

    async def _post_review_card(self, server: Server, user_id: int) -> None:
        guild = self.bot.get_guild(server.guild_id)
        member = guild.get_member(user_id) if guild else None
        channel = self.bot.get_channel(ADMIN_SUGGESTIONS_CHANNEL_ID)
        if not isinstance(channel, discord.TextChannel):
            log.warning("Hosts: admin-suggestions channel not found")
            return

        start = await self._milestone_start(server.guild_id)
        seconds = await self.repo.user_voice_seconds_since(server.guild_id, user_id, start)
        weeks = await self.repo.user_weeks_active(server.guild_id, user_id)
        joined = member.joined_at.date().isoformat() if member and member.joined_at else "unknown"
        start_day = dt.datetime.fromtimestamp(start, tz=dt.timezone.utc).date().isoformat()

        embed = discord.Embed(title=f"Conversation Host [{server.label}]: wants to host")
        embed.add_field(name="Member", value=f"{member.mention if member else user_id} ({member.display_name if member else ''})", inline=False)
        embed.add_field(name="Voice time", value=f"{_hours(seconds)} since {start_day}", inline=True)
        embed.add_field(name="Joined", value=joined, inline=True)
        embed.add_field(name="Weeks active", value=str(weeks), inline=True)

        # EN cards keep the old custom_id; NL cards carry the server ID.
        gid = server.guild_id if server.is_nl else None
        view = discord.ui.View(timeout=None)
        view.add_item(HostReviewButton("approve", user_id, gid))
        view.add_item(HostReviewButton("decline", user_id, gid))
        await channel.send(embed=embed, view=view)

    async def _milestone_start(self, guild_id: int) -> int:
        from jobs.milestones import MILESTONE_START_KV

        raw = await self.repo.kv_get(guild_id, MILESTONE_START_KV)
        return int(raw) if raw else 0

    async def decide(self, interaction: discord.Interaction, action: str, user_id: int, guild_id: int | None = None) -> None:
        perms = getattr(interaction.user, "guild_permissions", None)
        if perms is None or not perms.manage_guild:
            await interaction.response.send_message("Only admins can decide this.", ephemeral=True)
            return

        guild_id = guild_id or self.en_guild_id
        server = self.servers.get(guild_id)
        decision = "approved" if action == "approve" else "declined"
        if not await self.repo.host_invite_decide(guild_id, user_id, decision, interaction.user.id, int(time.time())):
            await interaction.response.send_message("This one is already decided.", ephemeral=True)
            return

        note = f"{'✅ Approved' if decision == 'approved' else '❌ Declined'} by {interaction.user.display_name}"
        guild = self.bot.get_guild(guild_id)
        member = guild.get_member(user_id) if guild else None
        is_nl = bool(server and server.is_nl)

        if decision == "approved" and member is not None:
            role_id = server.host_role_id if server else 0
            role = guild.get_role(role_id) if role_id else None
            if role is None:
                note += " (role not set: give the host role by hand)"
            else:
                try:
                    await member.add_roles(role, reason="Conversation Host approved")
                except Exception:
                    log.exception("Hosts: could not add host role user=%s", user_id)
                    note += " (couldn't add the role: check the bot's role position)"
            try:
                await member.send(TEXTS[is_nl]["guide"])
            except Exception:
                log.info("Hosts: guide DM failed user=%s", user_id)
                note += " (guide DM blocked)"

        embed = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else None
        if embed is not None:
            embed.set_footer(text=note)
        await interaction.response.edit_message(embed=embed, view=None)
        log.info("Hosts: %s user=%s guild=%s by=%s", decision, user_id, guild_id, interaction.user.id)
