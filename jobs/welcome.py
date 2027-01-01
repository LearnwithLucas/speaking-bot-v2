from __future__ import annotations

# jobs/welcome.py
import logging

from typing import Any

import discord

from jobs.partner_planner import EN_LOOKING_CHANNEL_ID, NL_LOOKING_CHANNEL_ID, PartnerPlanStartView

log = logging.getLogger("jobs.welcome")

# Activation: the welcome DM pushes one action, a Table for 2 this week.
# A Table for 2 is a short voice chat with one other member, booked through
# the partner planner. Month 1 decides churn, so the first DM asks for that
# one step and nothing else.

EN_WELCOME_DM = """\
Hey, welcome to the Online English Café.

Your first step: one Table for 2 this week. \
That's a short voice chat with one other member. Just you and one person, no group.

Press the button and pick a day and a time. \
I'll post it in <#{looking}>. When someone joins, you both get a DM.

Mistakes are fine. One or two sentences is enough.\
"""

NL_WELCOME_DM = """\
Hey, welkom bij Learn with Lucas.

Je eerste stap: deze week één Tafel voor 2. \
Dat is een kort gesprek in voice met één ander lid. Alleen jij en één persoon, geen groep.

Druk op de knop en kies een dag en een tijd. \
Ik zet het in <#{looking}>. Doet iemand mee? Dan krijgen jullie allebei een DM.

Fouten maken mag. Een of twee zinnen is genoeg.\
"""


class WelcomeTableView(discord.ui.View):
    """Persistent button under the welcome DM. Opens the partner planner (no 'next week')."""

    def __init__(self, *, is_nl: bool) -> None:
        super().__init__(timeout=None)
        self.is_nl = is_nl
        button = discord.ui.Button(
            label="Plan mijn Tafel voor 2" if is_nl else "Book my Table for 2",
            style=discord.ButtonStyle.success,
            custom_id=f"welcome:table2:{'nl' if is_nl else 'en'}:v1",
        )
        button.callback = self._open_planner
        self.add_item(button)

    async def _open_planner(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        guild_id = getattr(bot, "dutch_guild_id", None) if self.is_nl else getattr(bot, "guild_id", None)
        if not guild_id:
            await interaction.response.send_message(
                "Dat lukt nu even niet. Probeer het zo opnieuw." if self.is_nl
                else "That didn't work right now. Try again in a moment."
            )
            return
        await interaction.response.send_message(
            "Welke dag past jou?" if self.is_nl else "Which day works for you?",
            view=PartnerPlanStartView(bot=bot, is_nl=self.is_nl, guild_id=guild_id, include_next_week=False),
        )
        log.info("Welcome Table for 2 opened user=%s nl=%s", interaction.user.id, self.is_nl)


def cafe_hour_line(start_epoch: int, *, today: bool, is_nl: bool = False) -> str:
    # <t:...:t> shows the time in each member's own time zone.
    if is_nl:
        when = "vandaag" if today else "morgen"
        return f"\n\nOf kom {when} om <t:{start_epoch}:t> naar het Café-uur. Dan zijn er andere leerlingen in voice. Aanmelden hoeft niet."
    when = "today" if today else "tomorrow"
    return f"\n\nOr join Café Hour {when} at <t:{start_epoch}:t>. Other learners meet in voice then, no sign-up."


async def send_welcome_dm(
    member: discord.Member,
    guild_id: int,
    en_guild_id: int,
    nl_guild_id: int,
    cafe_hour: Any = None,
) -> None:
    """cafe_hour: the CafeHour job of the member's own server (or None)."""
    if member.bot:
        return

    if member.guild.id == en_guild_id:
        is_nl = False
        text = EN_WELCOME_DM.format(looking=EN_LOOKING_CHANNEL_ID)
    elif member.guild.id == nl_guild_id:
        is_nl = True
        text = NL_WELCOME_DM.format(looking=NL_LOOKING_CHANNEL_ID)
    else:
        return

    start = cafe_hour.next_start() if cafe_hour is not None else None
    if start is not None and not await cafe_hour.is_skipped(int(start.timestamp())):
        local_today = discord.utils.utcnow().astimezone(start.tzinfo).date()
        text += cafe_hour_line(int(start.timestamp()), today=start.date() == local_today, is_nl=is_nl)

    try:
        await member.send(text, view=WelcomeTableView(is_nl=is_nl))
        log.info("Welcome DM sent user=%s guild=%s", member.id, member.guild.id)
    except discord.Forbidden:
        log.info("Welcome DM blocked by privacy settings user=%s", member.id)
    except discord.HTTPException:
        log.exception("Welcome DM failed (HTTPException) user=%s", member.id)
    except Exception:
        log.exception("Welcome DM failed user=%s", member.id)
