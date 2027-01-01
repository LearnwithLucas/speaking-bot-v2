from dataclasses import dataclass
import os
from dotenv import load_dotenv

load_dotenv()


def _parse_bool(value: str, default: bool = False) -> bool:
    if value is None:
        return default
    v = value.strip().lower()
    if v in {"1", "true", "yes", "y", "on"}:
        return True
    if v in {"0", "false", "no", "n", "off"}:
        return False
    return default


@dataclass(frozen=True)
class Settings:
    discord_token: str
    guild_id: int

    speak_now_category_id: int
    announcements_channel_id: int

    # Dutch server
    dutch_guild_id: int | None

    # Role assignment on join
    english_learner_role_id: int

    # Optional explicit AFK channel exclusion
    afk_channel_id: int | None

    # Step 4 config
    nudge_days: str
    nudge_time: str

    # Safety flags
    debug_commands: bool
    enable_inactivity_nudge: bool
    inactivity_nudge_variant: str

    # Storage/logging
    db_path: str
    log_level: str = "INFO"


def get_settings() -> Settings:
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise RuntimeError("DISCORD_TOKEN is missing in .env")

    def req_int(name: str) -> int:
        raw = os.getenv(name, "").strip()
        if not raw:
            raise RuntimeError(f"{name} is missing in .env")
        return int(raw)

    def opt_int(name: str) -> int | None:
        raw = os.getenv(name, "").strip()
        return int(raw) if raw else None

    return Settings(
        discord_token=token,
        guild_id=req_int("GUILD_ID"),
        dutch_guild_id=opt_int("DUTCH_GUILD_ID"),
        speak_now_category_id=req_int("SPEAK_NOW_CATEGORY_ID"),
        announcements_channel_id=req_int("ANNOUNCEMENTS_CHANNEL_ID"),
        english_learner_role_id=req_int("ENGLISH_LEARNER_ROLE_ID"),
        afk_channel_id=opt_int("AFK_CHANNEL_ID") or 1456557885285994506,  # EN AFK channel
        nudge_days=os.getenv("NUDGE_DAYS", "MON,FRI").strip(),
        nudge_time=os.getenv("NUDGE_TIME", "15:00").strip(),
        debug_commands=_parse_bool(os.getenv("DEBUG_COMMANDS", "0"), default=False),
        enable_inactivity_nudge=_parse_bool(os.getenv("ENABLE_INACTIVITY_NUDGE", "false"), default=False),
        inactivity_nudge_variant=os.getenv("INACTIVITY_NUDGE_VARIANT", "A").strip().upper(),
        db_path=os.getenv("DB_PATH", "botlab_speaking.sqlite").strip(),
        log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
    )

# -------------------------
# Role IDs (EN server). Fill in the IDs, or set the env var of the same
# name on Render. 0 = not set: that role is skipped.
# -------------------------
def _role_id(name: str, default: int = 0) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


# Voice time (seconds, counted from the milestone start) -> role ID.
# A member holds only the highest one they reached.
MILESTONE_ROLES: tuple[tuple[int, str, int], ...] = (
    (15 * 60, "First Words", _role_id("MILESTONE_ROLE_15M")),
    (1 * 3600, "1 hour", _role_id("MILESTONE_ROLE_1H")),
    (3 * 3600, "3 hours", _role_id("MILESTONE_ROLE_3H")),
    (10 * 3600, "10 hours", _role_id("MILESTONE_ROLE_10H")),
    (20 * 3600, "20 hours", _role_id("MILESTONE_ROLE_20H")),
    (50 * 3600, "50 hours", _role_id("MILESTONE_ROLE_50H")),
    (100 * 3600, "Speaker", _role_id("MILESTONE_ROLE_100H")),
)

CONVERSATION_HOST_ROLE_ID: int = _role_id("CONVERSATION_HOST_ROLE_ID")

# Channel for public milestone shout-outs (#your-successes-and-stories).
# Empty = no shout-outs.
MILESTONE_ANNOUNCE_CHANNEL_ID: int = _role_id("MILESTONE_ANNOUNCE_CHANNEL_ID")


# -------------------------
# Daily Café Hour (EN server). Env vars on Render.
# -------------------------
CAFE_HOUR_ENABLED: bool = _parse_bool(os.getenv("CAFE_HOUR_ENABLED", "false"), default=False)
CAFE_HOUR_TIME: str = os.getenv("CAFE_HOUR_TIME", "").strip()          # "19:00", Europe/Amsterdam
CAFE_HOUR_DURATION_MIN: int = _role_id("CAFE_HOUR_DURATION_MIN", 60)
CAFE_HOUR_VOICE_CHANNEL_ID: int = _role_id("CAFE_HOUR_VOICE_CHANNEL_ID")
CAFE_HOUR_ANNOUNCE_CHANNEL_ID: int = _role_id("CAFE_HOUR_ANNOUNCE_CHANNEL_ID")


# -------------------------
# Per-server settings. The English server keeps its old env var names; the
# Dutch server uses the same names with an NL_ prefix. Every NL feature is off
# until its NL_..._ENABLED flag is true (README: features default to OFF).
# -------------------------
EN_GUILD_ID = 1181652389732831323
NL_GUILD_ID_DEFAULT = 1336419808811679754


@dataclass(frozen=True)
class Server:
    key: str                      # "en" or "nl"
    is_nl: bool
    guild_id: int
    looking_channel_id: int       # #looking-for-a-partner / #op-zoek-naar-een-partner
    speaking_ping_role_id: int    # 0 = no role to ping
    # Milestones
    milestone_roles: tuple[tuple[int, str, int], ...]
    shoutouts_enabled: bool
    shoutout_channel_id: int
    # Conversation Hosts
    hosts_enabled: bool
    host_role_id: int
    # Café Hour
    cafe_hour_enabled: bool
    cafe_hour_time: str
    cafe_hour_duration_min: int
    cafe_hour_voice_channel_id: int
    cafe_hour_announce_channel_id: int
    # AFK mover
    afk_enabled: bool
    afk_channel_id: int
    afk_deaf_minutes: int
    afk_alone_minutes: int
    afk_muted_minutes: int
    # Weekly tip
    weekly_tip_enabled: bool
    weekly_tip_channel_id: int
    # Server Tag
    server_tag_enabled: bool
    server_name: str              # as shown in Discord's Server Tag menu

    @property
    def label(self) -> str:
        return "NL" if self.is_nl else "EN"


def _flag(name: str, default: bool = False) -> bool:
    return _parse_bool(os.getenv(name), default=default)


def _milestone_roles(prefix: str, names: tuple[str, ...]) -> tuple[tuple[int, str, int], ...]:
    keys = ("15M", "1H", "3H", "10H", "20H", "50H", "100H")
    seconds = (15 * 60, 3600, 3 * 3600, 10 * 3600, 20 * 3600, 50 * 3600, 100 * 3600)
    return tuple(
        (secs, name, _role_id(f"{prefix}MILESTONE_ROLE_{key}"))
        for secs, name, key in zip(seconds, names, keys)
    )


def en_server(guild_id: int | None = None, announcements_channel_id: int = 0) -> Server:
    return Server(
        key="en",
        is_nl=False,
        guild_id=guild_id or EN_GUILD_ID,
        looking_channel_id=1435902125652578434,
        speaking_ping_role_id=1529421061727322172,
        milestone_roles=MILESTONE_ROLES,
        shoutouts_enabled=bool(MILESTONE_ANNOUNCE_CHANNEL_ID),
        shoutout_channel_id=MILESTONE_ANNOUNCE_CHANNEL_ID,
        hosts_enabled=True,
        host_role_id=CONVERSATION_HOST_ROLE_ID,
        cafe_hour_enabled=CAFE_HOUR_ENABLED,
        cafe_hour_time=CAFE_HOUR_TIME,
        cafe_hour_duration_min=CAFE_HOUR_DURATION_MIN,
        cafe_hour_voice_channel_id=CAFE_HOUR_VOICE_CHANNEL_ID,
        cafe_hour_announce_channel_id=CAFE_HOUR_ANNOUNCE_CHANNEL_ID,
        afk_enabled=_flag("AFK_MOVE_ENABLED"),
        afk_channel_id=_role_id("AFK_MOVE_CHANNEL_ID", 1456557885285994506),
        afk_deaf_minutes=_role_id("AFK_DEAF_MINUTES", 10),
        afk_alone_minutes=_role_id("AFK_ALONE_MINUTES", 30),
        afk_muted_minutes=_role_id("AFK_MUTED_MINUTES", 60),
        weekly_tip_enabled=True,
        weekly_tip_channel_id=announcements_channel_id,
        server_tag_enabled=True,
        server_name="Online English Café",
    )


def nl_server(guild_id: int | None) -> Server:
    return Server(
        key="nl",
        is_nl=True,
        guild_id=guild_id or NL_GUILD_ID_DEFAULT,
        looking_channel_id=1484566832982654996,                               # #op-zoek-naar-een-partner
        speaking_ping_role_id=_role_id("NL_SPEAKING_PING_ROLE_ID"),
        milestone_roles=_milestone_roles(
            "NL_", ("Eerste woorden", "1 uur", "3 uur", "10 uur", "20 uur", "50 uur", "Spreker")
        ),
        shoutouts_enabled=_flag("NL_SHOUTOUTS_ENABLED"),
        shoutout_channel_id=_role_id("NL_MILESTONE_ANNOUNCE_CHANNEL_ID", 1490320826027741185),  # #jouw-successen
        hosts_enabled=_flag("NL_HOSTS_ENABLED"),
        host_role_id=_role_id("NL_CONVERSATION_HOST_ROLE_ID"),
        cafe_hour_enabled=_flag("NL_CAFE_HOUR_ENABLED"),
        cafe_hour_time=os.getenv("NL_CAFE_HOUR_TIME", "").strip(),
        cafe_hour_duration_min=_role_id("NL_CAFE_HOUR_DURATION_MIN", 60),
        cafe_hour_voice_channel_id=_role_id("NL_CAFE_HOUR_VOICE_CHANNEL_ID", 1451697963947659468),  # Open Gesprek
        cafe_hour_announce_channel_id=_role_id("NL_CAFE_HOUR_ANNOUNCE_CHANNEL_ID", 1484566832982654996),
        afk_enabled=_flag("NL_AFK_MOVE_ENABLED"),
        afk_channel_id=_role_id("NL_AFK_MOVE_CHANNEL_ID"),
        afk_deaf_minutes=_role_id("NL_AFK_DEAF_MINUTES", 10),
        afk_alone_minutes=_role_id("NL_AFK_ALONE_MINUTES", 30),
        afk_muted_minutes=_role_id("NL_AFK_MUTED_MINUTES", 60),
        weekly_tip_enabled=_flag("NL_WEEKLY_TIP_ENABLED"),
        weekly_tip_channel_id=_role_id("NL_WEEKLY_TIP_CHANNEL_ID", 1542862608695300116),  # #aankondigingen
        server_tag_enabled=_flag("NL_SERVER_TAG_ENABLED"),
        server_name=os.getenv("NL_SERVER_TAG_NAME", "Het Nederlands Café").strip(),
    )
