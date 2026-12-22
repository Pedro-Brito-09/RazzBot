import discord
from discord import app_commands
from discord.ext import commands, tasks
import os
import sys
import signal
import aiohttp
import json
import base64
import zstandard as zstd
import traceback
import asyncio
import io
import socket
import contextvars
import copy
import difflib
import functools
import random
import re
import secrets
import string
import time
from typing import Optional
from urllib.parse import quote, unquote
from datetime import datetime, time as datetime_time, timedelta, timezone

# The image cards need Pillow. Guarded so a checkout pulled before
# `pip install` still boots -- !restart installs it, then restarts again.
try:
    import card_render
    import username_effects
except ImportError as error:
    card_render = username_effects = None
    print(f"image cards disabled: {error}")

# aiohttp's default UA ("Python/3.x aiohttp/3.x") appears to get blackholed by
# Roblox's edge: requests that work instantly under curl never return headers.
# Send a conventional UA instead.
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# Staged rather than one total budget: fail fast on a dead connection, but
# still allow a slow body through. aiohttp's default total is 5 minutes.
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=60, connect=10, sock_connect=10, sock_read=30)
MAX_ATTEMPTS = 3

# Twemoji's trophy gold, so the bar matches the 🏆 in the title.
LEADERBOARD_COLOR = discord.Color(0xFFCC4D)
MAP_COLOR = discord.Color.blurple()
DAILY_CUP_COLOR = discord.Color(0xF1C40F)
PROFILE_COLOR = discord.Color(0x9B59B6)
MAX_LEADERBOARD_ROWS = 10
# Player and value are separate inline fields, so a name long enough to wrap
# pushes every row under it out of step with the values beside it.
MAX_LEADERBOARD_NAME = 18
# Maps shown per page in a search result or a player's map list.
MAPS_PER_PAGE = 10
# Admin commands are prefix-only and answer to this account alone, so they
# never appear in anyone's slash command list.
ADMIN_USER_ID = 541010558653169667

# The role !changelog can ping, and its card's accent.
CHANGELOG_ROLE_ID = 1257828474769379368
CHANGELOG_COLOR = discord.Color(0x57F287)
# Discord only renders colour inside an ansi code block, keyed by line prefix.
CHANGELOG_LINE_COLORS = {"+": "32", "-": "31", "=": "34"}
CHANGELOG_DEFAULT_COLOR = "37"
# A Components V2 message caps at 4000 characters across its text displays.
CHANGELOG_CHARACTER_BUDGET = 3900

# scope -> (datastore scope, board title, column header). The last two differ
# where the board is named for the achievement but scored in points.
GLOBAL_LEADERBOARDS = {
    "wins": ("Wins", "Wins", "Wins"),
    "medals": ("Medals", "Medals", "Points"),
    "creators": ("Creator Points", "Creator Points", "Points"),
}
HEADSHOT_SIZE = "150x150"
# Custom emoji cannot render inside a code block, so the table style needs
# Unicode stand-ins for the medals.
UNICODE_MEDALS = {0: "💎", 1: "🥇", 2: "🥈", 3: "🥉"}
# Best first, so a tier's position is also its get_medal_emoji index.
MEDAL_TIERS = ("Diamond", "Gold", "Silver", "Bronze")
# Cups shown per page of /medals.
MEDALS_PER_PAGE = 10

# The Community Maps "Ids" entry holds ~85k records, so it is fetched once and
# indexed rather than downloaded and decompressed on every lookup.
MAPS_CACHE_TTL = 600
# Only the fields the embed needs are retained, to keep the index small.
MAP_FIELDS = ("Id", "Name", "Creator", "Plays", "Favorites",
              "Playstyle", "Privacy", "Featured", "ThumbnailId")

# Luau Execution runs a script on a real server for the place. It is the only
# way to write a value the game reads back as a buffer: the datastore API can
# report a buffer but never store one. Needs the API key scope
# universe.place.luau-execution-session:write on this place.
LUAU_PLACE_ID = os.getenv("LUAU_PLACE_ID") or "86832525327994"
# The matching place in DEV_UNIVERSE_ID, for the !dev_ twins.
DEV_LUAU_PLACE_ID = os.getenv("DEV_LUAU_PLACE_ID")
# A task queues, boots a server, then runs; 10-30s is normal.
LUAU_POLL_SECONDS = 3
LUAU_TASK_TIMEOUT = 150

UNIVERSE_ID = 8993151589
# Every command has a !dev_ twin that runs against this universe instead.
DEV_UNIVERSE_ID = int(os.getenv("DEV_UNIVERSE_ID") or 7117693401)
# Ownership is checked one badge per request against inventory.roblox.com,
# the only endpoint that answers without authentication.
OWNED_BADGES_CACHE_TTL = 300
# The game's own badge list changes only when a badge is added to it.
UNIVERSE_BADGES_CACHE_TTL = 600
# How long a found account link is trusted before the table is read again.
LINKED_CACHE_TTL = 60
BADGE_CONCURRENCY = 8
# Members !sync all works on at once. Each fans out BADGE_CONCURRENCY badge
# requests, and the shared session caps the total in flight anyway.
SYNC_ALL_CONCURRENCY = 3
BADGE_ICON_SIZE = "150x150"
# 16:9, so a map thumbnail keeps its shape in the card.
MAP_THUMBNAIL_SIZE = "768x432"
# Accounts per page of !linked.
LINKED_PER_PAGE = 15

# Map reviewers: the role !submissions answers to, and the one pinged once
# the accepted rotation is close to repeating itself.
SUBMISSIONS_ROLE_ID = 1500969484738105457
SUBMISSIONS_CHANNEL_ID = os.getenv("SUBMISSIONS_CHANNEL_ID") or "1538973284731850962"
# Accepted maps still ahead of today's before the rotation wraps and starts
# replaying. At or below this the reviewers get pinged at the 09:00 rollover.
SUBMISSIONS_LOW_WATER = 5
# Submissions per page of !submissions.
SUBMISSIONS_PER_PAGE = 10

# Rows per page of a !datastore or !o_datastore listing.
DATASTORE_PER_PAGE = 15
# Keys asked for per request, and the ceiling on how many !datastore list
# walks: Main_Data holds one key per player, and the listing is read by eye.
DATASTORE_PAGE_SIZE = 100
DATASTORE_LIST_LIMIT = 1000
# Ordered stores cap maxPageSize at 100, and one page is plenty to eyeball.
ORDERED_LIST_LIMIT = 100
# A Components V2 message caps at 4000 characters across its text displays.
# A value longer than this is sent as a file rather than a code block.
DATASTORE_VALUE_BUDGET = 3000

# Roblox game URL for challenge mode on a community map.
PLAY_URL_TEMPLATE = (
    "https://www.roblox.com/games/start"
    "?placeId=86832525327994&launchData=Map%2F{id}"
)
# A Tournament Match's Play and Spectate link. The Public Game reads Match_<id>
# and sends both players, and anyone else as a spectator, into the one Party
# Mode server for that match.
TOURNAMENT_MATCH_URL_TEMPLATE = (
    "https://www.roblox.com/games/start"
    "?placeId={place_id}&launchData=Match%2F{match_id}"
)
PUBLIC_GAME_PLACE_ID = 86832525327994
# The Public Game in DEV_UNIVERSE_ID, for tournaments made with !dev_.
DEV_PUBLIC_GAME_PLACE_ID = int(os.getenv("DEV_PUBLIC_GAME_PLACE_ID")
                               or 84214369402843)
# Daily Cup announcements use the cup experience rather than Challenge Mode.
DAILY_CUP_PLAY_URL_TEMPLATE = (
    "https://www.roblox.com/games/start"
    "?placeId=133478407190616"
)
# Handed out verbatim by /invite, /game and /group so Discord unfurls them.
DISCORD_INVITE_URL = "https://discord.gg/ytbW6zMpdS"
GAME_URL = "https://www.roblox.com/games/86832525327994/Party-Chaos"
GROUP_URL = "https://www.roblox.com/communities/34940057/Chaotic-Inc#!/about"
# A community map's leaderboard is keyed by the map ID on its own.
MAP_LEADERBOARD_KEY = "{id}"
# How long the Leaderboard button stays clickable.
MAP_VIEW_TIMEOUT = 900
# Long names get truncated so the table keeps its columns.
MAX_NAME_WIDTH = 18
LINK_CODE_LENGTH = 8
LINK_CODE_ALPHABET = string.ascii_uppercase + string.digits
LINK_CODE_TTL = 5 * 60
ACCOUNT_LINK_DATASTORE = "AccountLinking"
LINK_CODE_EXPIRATIONS_KEY = "CodeExpirations"
# Discord role rules live here, keyed by guild.
ROLES_DATASTORE = "Roles"
ROLE_CONDITIONS = ("badge", "map")
# Map achievement difficulties, easiest first. Spelled as the tags on the
# forum where maps are requested. A map has one, and Low or High narrows it.
MAP_DIFFICULTIES = ("Easy", "Medium", "Hard", "Insane", "INHUMANE", "HOW")
DIFFICULTY_MODIFIERS = ("Low", "High")
# The forum those requests are posted in.
ACHIEVEMENT_FORUM_ID = 1537471287260090408
# Rewards !give can queue, mapped to the Main_Data category each one lands in.
# The record carries that category rather than the word typed, so the in-game
# giver can append straight to profile.Data[reward.Type].Owned without a
# lookup table of its own. "Badge" is the odd one out: those are real Roblox
# badges, awarded through BadgeService, not a list inside the profile.
REWARD_TYPES = {
    "badge": "Badge",
    "emote": "Emotes",
    "skin": "Skins",
    "chat_tag": "Tags",
    "username_effect": "UsernameEffects",
    "death_effect": "DeathEffects",
    "sticker": "Stickers",
}
# Every spelling accepted for a type: the bare word and its plural, so
# "sticker" and "stickers" both land, plus the shorthand for chat tags.
REWARD_TYPE_LOOKUP = {
    alias: name
    for name in REWARD_TYPES
    for alias in (name.replace("_", ""), name.replace("_", "") + "s")
}
REWARD_TYPE_LOOKUP.update({"tag": "chat_tag", "tags": "chat_tag"})
# Group-owned assets defining what each category contains. They are private,
# so Open Cloud cannot download them -- assetdelivery answers 403 -- and the
# only way to read one is from inside the game. See fetch_reward_catalogs.
REWARD_CATALOG_ASSETS = {
    "UsernameEffects": 127282682192573,
    "Tags": 72463035179278,
    "DeathEffects": 106363251529565,
    "Skins": 84460733985367,
    "Emotes": 112243662880501,
    "Stickers": 79048466389363,
}
# Reading them boots a server, so the answer is cached per universe.
REWARD_CATALOG_TTL = 1800
# Items per page of the catalog listing.
REWARD_CATALOG_PER_PAGE = 20
# Queued rewards, keyed by Roblox user ID. Each entry holds a list, so a
# player can have several waiting at once.
PENDING_REWARDS_DATASTORE = "PendingRewards"
# Always granted by /sync, but omitted from its change summary. These organize
# achievement roles into Discord profile categories rather than representing
# achievements themselves.
SYNC_CATEGORY_ROLE_IDS = {
    1537171022782926950,
    1537170258853503037,
    1537170680146165840,
    1537172902376509490,
}

TOKEN = os.getenv("TOKEN")
API_KEY = os.getenv("API_KEY")
VERIFICATION_GAME_URL = os.getenv(
    "VERIFICATION_GAME_URL",
    "https://www.roblox.com/games/start?placeId=120140749641241",
)
# The home server: the only place /sync is published.
# Nothing else is registered per-guild -- a guild copy of a global command
# shows up next to the original, which reads as every command duplicated.
# Everything else stays global, which is also all user installs support.
GUILD_ID = os.getenv("GUILD_ID")
try:
    HOME_GUILD = discord.Object(id=int(GUILD_ID)) if GUILD_ID else None
except (TypeError, ValueError):
    HOME_GUILD = None
# Channel that receives the previous leaderboard and new map every day at the
# Daily Cup rollover (09:00 UTC, matching cup_day_today()).
DAILY_CUP_CHANNEL_ID = os.getenv("DAILY_CUP_CHANNEL_ID")
DAILY_CUP_ROLE_ID = os.getenv("DAILY_CUP_ROLE_ID")
# Channel for tournament announcements: registration, check-in and results.
TOURNAMENT_CHANNEL_ID = os.getenv("TOURNAMENT_CHANNEL_ID")
# Pinged when registration opens. Player pings fall back to it when a
# tournament's own role never got created.
TOURNAMENT_ROLE_ID = (os.getenv("TOURNAMENT_ROLE_ID")
                      or "1563624540070740109")
# Every tournament winner holds this role, and each tournament's own champion
# role sits directly below it in the list.
CHAMPION_ROLE_ID = os.getenv("CHAMPION_ROLE_ID") or "1565808397109043260"
# Held by whoever is wearing this server's tag, and only while they wear it.
SERVER_TAG_ROLE_ID = os.getenv("SERVER_TAG_ROLE_ID") or "1565807324398882886"
# A permanent record of every tournament that finishes: its top 3. Lives
# outside the tournament's category, so !tournament cleanup never takes it.
TOURNAMENT_LOG_CHANNEL_ID = (os.getenv("TOURNAMENT_LOG_CHANNEL_ID")
                             or "1561880467257561159")
# Challonge owns the bracket -- seeding, byes and advancement. The bot creates
# the tournament there, fills it once check-in closes, and pushes results back.
# Bracket logic is fiddly and already solved; more to the point, a host can fix
# a DQ or a reseed in Challonge's own UI at 2am without the bot growing an
# admin panel for it.
# API v2.1 authenticates an application, not a user: the client_credentials
# grant is scoped to the app plus its owner, so brackets are created under
# the developer account with no browser round trip.
CHALLONGE_CLIENT_ID = os.getenv("CHALLONGE_CLIENT_ID")
CHALLONGE_CLIENT_SECRET = os.getenv("CHALLONGE_CLIENT_SECRET")

intents = discord.Intents.default()
intents.message_content = True
# Without this the member cache holds only whoever the bot has happened to
# see, so guild.get_member misses nearly everyone -- /sync all skips them and
# !linked calls them absent. Privileged: enable Server Members Intent in the
# developer portal first, or login fails with PrivilegedIntentsRequired.
intents.members = True
bot = commands.Bot(
    # Pinging the bot works as a second prefix: "@Razz profile" == "!profile".
    command_prefix=commands.when_mentioned_or("!"),
    intents=intents,
    # Replaced by the /help below, which can hide the admin commands.
    help_command=None,
    allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
    allowed_contexts=app_commands.AppCommandContext(
        guild=True, dm_channel=True, private_channel=True
    ),
)

_synced = False
# Persistent tournament views are bound once per process, in on_ready.
_tournament_views_bound = False
# Older champion roles are unhoisted once per process, in on_ready.
_champion_roles_flattened = False
_server_tag_sync_task = None
_session = None

# Which universe the command currently running should talk to. A ContextVar
# rather than a global so concurrent invocations can't read each other's.
_active_universe = contextvars.ContextVar("active_universe", default=None)
# Who invoked the running command, so its components can refuse everyone else.
_active_invoker = contextvars.ContextVar("active_invoker", default=None)

def current_invoker():
    return _active_invoker.get()

def current_universe():
    return _active_universe.get() or UNIVERSE_ID

def on_dev_universe():
    return current_universe() != UNIVERSE_ID

def dev_universe_note():
    """Warn on replies whenever a command isn't touching the live game."""
    if not on_dev_universe():
        return None
    return f"-# 🧪 test universe `{current_universe()}` — not the live game"

def keeps_context(method):
    """Restore the view's universe and owner around a component callback.

    A button runs in its own task long after the command returned, by which
    point the ContextVars have reset -- so without this, the buttons on a
    !dev_ card would quietly query the live universe, and any card they open
    would forget who is allowed to press it.
    """
    @functools.wraps(method)
    async def wrapper(self, *args, **kwargs):
        universe = _active_universe.set(getattr(self, "universe", None))
        invoker = _active_invoker.set(getattr(self, "owner_id", None))
        try:
            return await method(self, *args, **kwargs)
        finally:
            _active_universe.reset(universe)
            _active_invoker.reset(invoker)
    return wrapper

class OwnedView:
    """Mixin: only the person who ran the command may press the buttons."""

    def bind_owner(self):
        self.owner_id = current_invoker()

    async def interaction_check(self, interaction):
        if self.owner_id is None or interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message(
            "Only the person who ran the command can use these buttons.",
            ephemeral=True,
        )
        return False

class CardView(OwnedView, discord.ui.LayoutView):
    """A card that can navigate to others and offer a way back.

    Cards replace each other in the same message, so the card you came from
    is kept and restored rather than rebuilt -- no refetching to go back.
    """

    def __init__(self, *, parent=None, timeout=MAP_VIEW_TIMEOUT):
        super().__init__(timeout=timeout)
        self.universe = current_universe()
        self.bind_owner()
        self.message = None
        self.parent = parent

    def card_files(self):
        """Fresh discord.File objects for the attachments this card shows.

        Cards replace each other in one message, so every swap sends the new
        card's files as the message's whole attachment list. Most cards have
        none, which also clears an image card's picture on the way out.
        """
        return []

    def make_back_button(self):
        """A button returning to the card this one was opened from."""
        if self.parent is None:
            return None
        button = discord.ui.Button(
            label="Back",
            style=discord.ButtonStyle.danger,
            emoji="↩️",
        )
        button.callback = self.go_back
        return button

    def attach_back_button(self, container):
        """Add the back button on its own row, for cards without one."""
        button = self.make_back_button()
        if button is None:
            return
        row = discord.ui.ActionRow()
        row.add_item(button)
        container.add_item(row)

    @keeps_context
    async def go_back(self, interaction):
        await interaction.response.defer()
        parent = self.parent
        parent.message = interaction.message
        await show_card(interaction, parent)

    async def on_timeout(self):
        # children are Containers on a LayoutView, so walk down to the
        # buttons. Link buttons stay enabled -- Play should always work.
        for item in self.walk_children():
            if (isinstance(item, discord.ui.Button)
                    and item.style is not discord.ButtonStyle.link):
                item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

def view_files(view):
    """The attachments a card needs sent with it: none for a text card."""
    card_files = getattr(view, "card_files", None)
    return card_files() if card_files is not None else []

async def show_card(interaction, view):
    """Swap a deferred interaction's message over to another card."""
    # Always replace the attachments: a card without files of its own
    # would otherwise keep showing the previous card's picture.
    files = view.card_files() if isinstance(view, CardView) else []
    await interaction.edit_original_response(view=view, attachments=files)

_account_link_lock = asyncio.Lock()
_link_code_expirations = {}
_link_code_tasks = {}
_link_expirations_restored = False
_link_expiration_restore_task = None

async def get_session():
    """One shared session for the process, built lazily on the running loop."""
    global _session
    if _session is None or _session.closed:
        connector = aiohttp.TCPConnector(
            family=socket.AF_INET,   # apis.roblox.com has no AAAA record
            limit=10,
            ttl_dns_cache=300,
        )
        _session = aiohttp.ClientSession(
            timeout=REQUEST_TIMEOUT,
            connector=connector,
            headers={
                "User-Agent": USER_AGENT,
                # aiohttp advertises every codec it can find installed, and
                # having `zstandard` present makes it request zstd responses.
                # Pin this to what curl asks for, which is known to work.
                "Accept-Encoding": "gzip, deflate",
            },
        )
    return _session

async def request_json(url, headers=None, label="", json_body=None, method=None):
    """Fetch JSON with retries. POSTs when json_body is given, else GETs.

    Pass method to override ("PATCH", "DELETE", ...). Returns None on any
    failure, never raises.
    """
    if method is None:
        method = "POST" if json_body is not None else "GET"

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            session = await get_session()
            request = session.request(method, url, headers=headers, json=json_body)
            async with request as resp:
                if resp.status != 200:
                    body = (await resp.text())[:200]
                    print(f"{label} -> HTTP {resp.status}: {body}")
                    return None
                # Roblox doesn't always send application/json.
                return await resp.json(content_type=None)
        except (asyncio.TimeoutError, aiohttp.ClientError) as e:
            print(f"{label} -> attempt {attempt}/{MAX_ATTEMPTS} "
                  f"failed: {type(e).__name__}: {e}")
            if attempt == MAX_ATTEMPTS:
                return None
            await asyncio.sleep(2 * attempt)
    return None

def decode_buffer(value, *, compressed=True):
    decoded_bytes = base64.b64decode(value)
    if not compressed:
        try:
            return json.loads(decoded_bytes)
        except Exception:
            return decoded_bytes

    dctx = zstd.ZstdDecompressor()
    try:
        decoded_bytes = dctx.decompress(decoded_bytes)
    except zstd.ZstdError:
        # Frames written without the content size in the header can't be
        # decompressed one-shot; stream them instead.
        decoded_bytes = dctx.stream_reader(io.BytesIO(decoded_bytes)).read()
    try:
        return json.loads(decoded_bytes)
    except Exception:
        return decoded_bytes

def buffer_encoding_field(value):
    """Return Roblox's raw or compressed buffer payload field."""
    if not isinstance(value, dict):
        return None
    if isinstance(value.get("zbase64"), str):
        return "zbase64"
    if isinstance(value.get("base64"), str):
        return "base64"
    return None

def is_buffer_value(value):
    return buffer_encoding_field(value) is not None

async def fetch_entry(entry_key, datastore="Daily Cup Submissions", *, raw=False):
    """The entry's decoded value, or None. raw=True skips the decode, for a
    caller that would rather run it off the event loop."""
    # Datastore names contain spaces ("Daily Cup Submissions"), so encode
    # both segments rather than relying on the client to fix up the URL.
    url = (
        f"https://apis.roblox.com/cloud/v2/universes/{current_universe()}/"
        f"data-stores/{quote(datastore, safe='')}/entries/{quote(str(entry_key), safe='')}"
    )
    headers = {"x-api-key": API_KEY, "Accept": "application/json"}
    data = await request_json(url, headers=headers,
                              label=f"fetch_entry({datastore}/{entry_key})")
    if not data:
        return None

    value = data.get("value")
    if not value:
        return None
    return value if raw else decode_entry_value(value)

def user_restriction_url(user_id):
    return (
        f"https://apis.roblox.com/cloud/v2/universes/{current_universe()}"
        f"/user-restrictions/{quote(str(user_id), safe='')}"
    )

async def fetch_user_restriction(user_id):
    """The player's current game-join restriction, or None."""
    data = await request_json(
        user_restriction_url(user_id),
        headers={"x-api-key": API_KEY, "Accept": "application/json"},
        label=f"fetch_user_restriction({user_id})",
    )
    if not isinstance(data, dict):
        return None
    restriction = data.get("gameJoinRestriction")
    return restriction if isinstance(restriction, dict) else None

async def set_user_restriction(user_id, *, active, duration_seconds=None,
                               display_reason="", private_reason=""):
    """Ban or unban. Omitting the duration makes a ban permanent."""
    restriction = {"active": bool(active)}
    if active:
        if duration_seconds is not None:
            restriction["duration"] = f"{int(duration_seconds)}s"
        if display_reason:
            restriction["displayReason"] = display_reason[:400]
        if private_reason:
            restriction["privateReason"] = private_reason[:400]

    data = await request_json(
        user_restriction_url(user_id) + "?updateMask=gameJoinRestriction",
        headers={
            "x-api-key": API_KEY,
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        label=f"set_user_restriction({user_id}, active={active})",
        json_body={"gameJoinRestriction": restriction},
        method="PATCH",
    )
    return data is not None

DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}

def parse_ban_duration(text):
    """'7d' / '12h30m' / 'perm' -> seconds, or None for permanent.

    Returns ("permanent", None), ("seconds", n) or ("invalid", None).
    """
    if text is None:
        return "permanent", None
    cleaned = text.strip().lower()
    if cleaned in ("perm", "permanent", "forever", "inf", "0"):
        return "permanent", None

    matches = re.findall(r"(\d+)\s*([smhdw])", cleaned)
    if not matches or re.sub(r"\d+\s*[smhdw]\s*", "", cleaned):
        return "invalid", None

    total = sum(int(amount) * DURATION_UNITS[unit] for amount, unit in matches)
    return ("seconds", total) if total > 0 else ("invalid", None)

def format_ban_notice(restriction):
    """One line describing an active ban, or None when the player is clear."""
    if not isinstance(restriction, dict) or not restriction.get("active"):
        return None

    duration = restriction.get("duration")
    seconds = None
    if isinstance(duration, str) and duration.endswith("s"):
        try:
            seconds = int(float(duration[:-1]))
        except ValueError:
            seconds = None

    if seconds is None:
        line = "🔨 **Banned** · permanent"
    else:
        line = f"🔨 **Banned** · {format_ban_duration(seconds)}"
        # startTime plus duration gives the moment it lifts.
        start = restriction.get("startTime")
        if isinstance(start, str):
            try:
                began = datetime.fromisoformat(start.replace("Z", "+00:00"))
                ends = began + timedelta(seconds=seconds)
                line += f", ends <t:{int(ends.timestamp())}:R>"
            except ValueError:
                pass

    return line

def format_ban_duration(seconds):
    seconds = int(seconds)
    for unit, label, size in (
        ("w", "week", 604800), ("d", "day", 86400),
        ("h", "hour", 3600), ("m", "minute", 60),
    ):
        if seconds >= size and seconds % size == 0:
            count = seconds // size
            return f"{count} {label}{'s' if count != 1 else ''}"
    return f"{seconds} seconds"

def ordered_entry_url(entry_key, datastore, scope):
    return (
        f"https://apis.roblox.com/cloud/v2/universes/{current_universe()}/"
        f"ordered-data-stores/{quote(datastore, safe='')}/"
        f"scopes/{quote(scope, safe='')}/"
        f"entries/{quote(str(entry_key), safe='')}"
    )

async def delete_ordered_entry(entry_key, datastore="Data", scope="Wins"):
    """Drop one entry from an ordered datastore. True when it's gone."""
    url = ordered_entry_url(entry_key, datastore, scope)
    headers = {"x-api-key": API_KEY, "Accept": "application/json"}
    session = await get_session()
    try:
        async with session.delete(url, headers=headers) as resp:
            # 404 means it wasn't there, which is the state we wanted anyway.
            if resp.status in (200, 204, 404):
                return True
            body = (await resp.text())[:200]
            print(f"delete_ordered_entry({datastore}/{scope}/{entry_key}) "
                  f"-> HTTP {resp.status}: {body}")
            return False
    except (asyncio.TimeoutError, aiohttp.ClientError) as error:
        print(f"delete_ordered_entry({datastore}/{scope}/{entry_key}) failed: "
              f"{type(error).__name__}: {error}")
        return False

def current_luau_place():
    """The place to execute against, matching the active universe."""
    if on_dev_universe():
        return DEV_LUAU_PLACE_ID
    return LUAU_PLACE_ID

async def create_luau_binary_input(payload):
    """Upload bytes for a Luau task and return its binary-input path."""
    url = (
        f"https://apis.roblox.com/cloud/v2/universes/{current_universe()}"
        "/luau-execution-session-task-binary-inputs"
    )
    headers = {
        "x-api-key": API_KEY,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    session = await get_session()
    try:
        async with session.post(url, headers=headers,
                                json={"size": len(payload)}) as resp:
            if resp.status not in (200, 201):
                body = (await resp.text())[:300]
                print(f"create_luau_binary_input -> HTTP {resp.status}: {body}")
                return None
            binary_input = await resp.json(content_type=None)

        path = binary_input.get("path")
        upload_uri = binary_input.get("uploadUri")
        if not path or not upload_uri:
            print("create_luau_binary_input -> response omitted path/uploadUri")
            return None

        async with session.put(
            upload_uri,
            headers={"Content-Type": "application/octet-stream"},
            data=payload,
        ) as resp:
            if resp.status not in (200, 201, 204):
                body = (await resp.text())[:300]
                print(f"upload_luau_binary_input -> HTTP {resp.status}: {body}")
                return None
        return path
    except (asyncio.TimeoutError, aiohttp.ClientError) as error:
        print(f"create_luau_binary_input failed: {type(error).__name__}: {error}")
        return None

async def start_luau_task(script, *, binary_input=None):
    """Queue a Luau script on a real server for the place."""
    url = (
        f"https://apis.roblox.com/cloud/v2/universes/{current_universe()}"
        f"/places/{quote(str(current_luau_place()), safe='')}"
        f"/luau-execution-session-tasks"
    )
    headers = {
        "x-api-key": API_KEY,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    payload = {"script": script}
    if binary_input:
        payload["binaryInput"] = binary_input
    session = await get_session()
    try:
        async with session.post(url, headers=headers,
                                json=payload) as resp:
            if resp.status not in (200, 201):
                body = (await resp.text())[:300]
                print(f"start_luau_task -> HTTP {resp.status}: {body}")
                return None
            return await resp.json(content_type=None)
    except (asyncio.TimeoutError, aiohttp.ClientError) as error:
        print(f"start_luau_task failed: {type(error).__name__}: {error}")
        return None

async def fetch_luau_logs(path):
    """Whatever the task printed, as one string."""
    data = await request_json(
        f"https://apis.roblox.com/cloud/v2/{path}/logs",
        headers={"x-api-key": API_KEY, "Accept": "application/json"},
        label="fetch_luau_logs",
    )
    if not isinstance(data, dict):
        return ""
    lines = []
    for entry in data.get("luauExecutionSessionTaskLogs") or []:
        lines.extend(entry.get("messages") or [])
    return "\n".join(lines)

async def run_luau(script, *, binary_payload=None):
    """Run Luau on a real server. Returns (state, result).

    result is the script's first return value once COMPLETE, otherwise a short
    reason to show. Blocks while the task boots and runs, which is normally
    10-30s.
    """
    if not current_luau_place():
        return "ERROR", (
            "no place is configured for this universe — set DEV_LUAU_PLACE_ID"
            if on_dev_universe() else "LUAU_PLACE_ID is not set"
        )

    binary_input = None
    if binary_payload is not None:
        binary_input = await create_luau_binary_input(binary_payload)
        if not binary_input:
            return "ERROR", "couldn't upload the task's binary input"

    task = await start_luau_task(script, binary_input=binary_input)
    path = (task or {}).get("path")
    if not path:
        return "ERROR", (
            "couldn't queue the task — the API key may be missing "
            "`universe.place.luau-execution-session:write`"
        )

    headers = {"x-api-key": API_KEY, "Accept": "application/json"}
    deadline = time.monotonic() + LUAU_TASK_TIMEOUT
    state = task.get("state")
    while state in (None, "STATE_UNSPECIFIED", "QUEUED", "PROCESSING"):
        if time.monotonic() > deadline:
            return "TIMEOUT", f"still running after {LUAU_TASK_TIMEOUT}s"
        await asyncio.sleep(LUAU_POLL_SECONDS)
        task = await request_json(
            f"https://apis.roblox.com/cloud/v2/{path}",
            headers=headers, label="poll_luau_task",
        )
        if not isinstance(task, dict):
            return "ERROR", "lost track of the task"
        state = task.get("state")

    if state != "COMPLETE":
        logs = await fetch_luau_logs(path)
        reason = (task.get("error") or {}).get("message") or state
        print(f"run_luau {state}: {reason}\n{logs}")
        return state, reason

    results = (task.get("output") or {}).get("results") or []
    return "COMPLETE", results[0] if results else None

# Luau has no zstd, and a damaged entry's inner layer is zstd-compressed, so
# the decoding stays in Python. The JSON bytes are uploaded as the task's
# binary input, which Luau receives and stores as a real buffer.
LUAU_BUFFER_WRITE = """
local DataStoreService = game:GetService("DataStoreService")
local HttpService = game:GetService("HttpService")
local store = DataStoreService:GetDataStore(%s)

local key = %s
local arguments = ({ ... })[1]
local payload = arguments and arguments.BinaryInput
if typeof(payload) ~= "buffer" then
    return { status = "missing_binary_input", stored = typeof(payload) }
end

-- Ground truth for what is actually stored. Open Cloud reports a real buffer
-- and a plain table holding {t = "buffer", zbase64 = ...} identically, so
-- this is the only way to tell a healthy board from a broken one.
local before = typeof(store:GetAsync(key))

-- Exactly how the game saves these: JSON text wrapped in a buffer.
store:SetAsync(key, payload)

-- Then read it back the way the game reads it, so the reply proves the round
-- trip rather than assuming it. This is the line that failed before:
-- buffer.tostring on a table.
local stored = store:GetAsync(key)
if typeof(stored) ~= "buffer" then
    return { status = "not_a_buffer", stored = typeof(stored) }
end

local ok, value = pcall(function()
    return HttpService:JSONDecode(buffer.tostring(stored))
end)
if not ok or type(value) ~= "table" then
    return { status = "unreadable" }
end

return {
    status = "ok",
    was = before,
    items = #value,
    bytes = buffer.len(payload),
}
"""

def luau_result_status(result):
    return result.get("status") if isinstance(result, dict) else None

async def read_board_rows(key):
    """A board's rows, unwrapped however deep. Returns (status, rows, layers)."""
    status, resource = await fetch_entry_resource(key, "Leaderboards")
    if status != "ok":
        return status, None, 0
    rows, layers = unwrap_entry_value(resource.get("value"))
    if not isinstance(rows, list):
        return "unreadable", None, layers
    return "ok", rows, layers

async def write_buffer_value(datastore, key, value):
    """Write JSON back as a single-layer, real Luau buffer."""
    payload = json.dumps(
        value, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    state, result = await run_luau(LUAU_BUFFER_WRITE % (
        json.dumps(str(datastore)),
        json.dumps(str(key)),
    ), binary_payload=payload)
    if state != "COMPLETE":
        print(f"write_buffer_value({datastore}/{key}) {state}: {result}")
        return False, result

    status = luau_result_status(result)
    if status == "not_a_buffer":
        stored = result.get("stored")
        return False, f"it was stored back as a {stored}, not a buffer"
    if status == "unreadable":
        return False, "the entry wrote but the game's own read of it failed"
    if status == "missing_binary_input":
        return False, "the Luau task did not receive its binary input"
    if status != "ok":
        return False, f"the task returned {result!r}"
    return True, result

async def write_board_rows(key, rows):
    """Write leaderboard rows back as a single-layer buffer, through Luau."""
    return await write_buffer_value("Leaderboards", key, rows)

async def read_community_map_ids():
    """Community Maps/Ids, unwrapped however deep."""
    status, resource = await fetch_entry_resource(
        "Ids", "Community Maps", fresh=True
    )
    if status != "ok":
        return status, None, 0
    entries, layers = unwrap_entry_value(resource.get("value"))
    if not isinstance(entries, list):
        return "unreadable", None, layers
    return "ok", entries, layers

async def update_community_map_ids(transform):
    """Read-modify-write Community Maps/Ids as a real Luau buffer.

    Open Cloud is used only to read and decode the potentially damaged value.
    The write runs in-engine because sending a buffer envelope back through
    the datastore API stores a plain table that fails buffer.tostring().
    """
    status, entries, _ = await read_community_map_ids()
    if status != "ok":
        return status

    new_entries = transform(entries)
    if new_entries is None:
        return "skipped"

    written, reason = await write_buffer_value(
        "Community Maps", "Ids", new_entries
    )
    if not written:
        print(f"update_community_map_ids failed: {reason}")
        return "error"
    return "ok"

def same_roblox_id(value, user_id):
    """Compare a stored UserId to a Roblox ID, whichever way it was written."""
    try:
        return int(value) == int(user_id)
    except (TypeError, ValueError):
        return False

async def purge_player_from_board(user_id, key):
    """Drop a player's row from a map or Daily Cup leaderboard.

    Runs through Luau Execution rather than the datastore API. The game keeps
    these boards as buffers, and Open Cloud can report a buffer but never
    store one, so writing from here would leave a plain table the game fails
    to read back.
    """
    status, rows, _ = await read_board_rows(key)
    # No board at all is the state we wanted, same as a 404 on a delete.
    if status == "missing":
        return True
    if status != "ok":
        print(f"purge_player_from_board({key}) couldn't read the board: {status}")
        return False

    kept = [
        row for row in rows
        if not (isinstance(row, dict)
                and same_roblox_id(row.get("UserId"), user_id))
    ]
    if len(kept) == len(rows):
        # Not on the board, so nothing to write.
        return True

    written, reason = await write_board_rows(key, kept)
    if not written:
        print(f"purge_player_from_board({key}) failed: {reason}")
    return written

def sort_board_entries(entries):
    """Order a time board fastest-first. The game stores it unsorted.

    Rows without a usable Value sink to the bottom rather than taking a
    podium place off a real time.
    """
    def ranking(entry):
        value = entry.get("Value") if isinstance(entry, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return (1, 0)
        return (0, value)

    # sorted() is stable, so equal times keep the order the game wrote them.
    return sorted(entries, key=ranking)

async def fetch_board(key):
    """A map or Daily Cup leaderboard, sorted, or None when there isn't one.

    Every caller that cares about rank goes through here, so the position a
    player is shown at is the position their medal is calculated from.
    """
    board = await fetch_entry(key, datastore="Leaderboards")
    if not isinstance(board, list):
        return None
    return sort_board_entries(board)

def drop_map_prefix(target):
    """`map 9234` or `map "Candy Corn"` as the bare map, so the view command
    takes the same `map <id|name>` form as remove, raw and restore."""
    words = target.strip().split(None, 1)
    if len(words) == 2 and words[0].lower() == "map":
        return words[1]
    return target

def clean_map_reference(reference):
    """A map argument without the quotes a consume-rest parameter keeps."""
    return (reference or "").strip().strip("\"'“”").strip()

def official_map_keys(name):
    """Keys an official map's board may sit under, likeliest first. The game
    stores it under the map name as written, spaces and all; the title-cased
    spelling covers an admin typing "candy corn"."""
    typed = " ".join(name.split())
    titled = " ".join(word[:1].upper() + word[1:] for word in name.split())
    return [typed] if titled == typed else [typed, titled]

async def resolve_map_board(reference):
    """A map board from a community map ID or an official map name, as
    (label, key, entry, rows). entry is the community entry (None for an
    official map), rows the sorted board or None when nothing is stored.
    None when no map was given."""
    cleaned = clean_map_reference(reference)
    if not cleaned:
        return None

    if cleaned.isdigit():
        map_id = int(cleaned)
        key = MAP_LEADERBOARD_KEY.format(id=map_id)
        maps_by_id, rows = await asyncio.gather(get_community_maps(), fetch_board(key))
        entry = (maps_by_id or {}).get(map_id)
        # A board can outlive its map, so an unknown ID still resolves.
        name = (entry or {}).get("Name") or "Unnamed Map"
        return f"the **{name}** board (map `{map_id}`)", key, entry, rows

    keys = official_map_keys(cleaned)
    for key in keys:
        rows = await fetch_board(key)
        if rows is not None:
            break
    else:
        key, rows = keys[0], None
    return f"the **{key}** board (official map)", key, None, rows

async def find_player_on_board(user_id, key, value_formatter):
    """Where a player sits on a list-shaped board, as text, or None."""
    board = await fetch_board(key)
    if board is None:
        return None
    for position, entry in enumerate(board):
        if isinstance(entry, dict) and same_roblox_id(entry.get("UserId"), user_id):
            value = entry.get("Value")
            shown = (
                value_formatter(value) if isinstance(value, (int, float)) else "--"
            )
            return f"Currently #{position + 1} with `{shown}`."
    return None

async def find_player_on_ordered_board(user_id, scope, value_name):
    """The player's value on a global ordered board, as text, or None."""
    value = await fetch_ordered_entry(str(user_id), datastore="Data", scope=scope)
    if value is None:
        return None
    return f"Currently on `{format_number(value)}` {value_name}."

async def ban_purge_targets(user_id):
    """Everything a permanent ban clears, as (label, action) pairs.

    Each action stands alone so one that fails can be retried on its own
    without redoing the rest.
    """
    targets = [
        (scope, functools.partial(
            delete_ordered_entry, str(user_id), datastore="Data", scope=scope
        ))
        for scope in ("Wins", "Medals")
    ]

    index, _ = await resolve_current_cup(await fetch_entry("TodaysMap") or {})
    if index is not None:
        targets.append((
            f"Daily Cup #{index}",
            functools.partial(purge_player_from_board, user_id, f"DailyCup_{index}"),
        ))
    return targets

async def purge_player_from_leaderboards(user_id):
    """Clear a player from the global boards and the live Daily Cup.

    Returns (cleared labels, failed targets); a failed target carries the
    action that produced it, ready to be retried from a button.
    """
    targets = await ban_purge_targets(user_id)
    outcomes = await asyncio.gather(*(action() for _, action in targets))
    cleared = [label for (label, _), ok in zip(targets, outcomes) if ok]
    failed = [target for target, ok in zip(targets, outcomes) if not ok]
    return cleared, failed

def data_store_entry_url(entry_key, datastore, universe_id=None):
    return (
        f"https://apis.roblox.com/cloud/v2/universes/{universe_id or current_universe()}/"
        f"data-stores/{quote(datastore, safe='')}/entries/"
        f"{quote(str(entry_key), safe='')}"
    )

async def fetch_entry_resource(entry_key, datastore, *, universe_id=None,
                               api_key=None, fresh=False):
    """Fetch the full Open Cloud entry, including its concurrency ETag."""
    url = data_store_entry_url(entry_key, datastore, universe_id)
    headers = {"x-api-key": api_key or API_KEY, "Accept": "application/json"}
    if fresh:
        headers["Cache-Control"] = "no-cache, no-store, max-age=0"
        headers["Pragma"] = "no-cache"
    session = await get_session()
    try:
        async with session.get(url, headers=headers) as resp:
            if resp.status == 404:
                return "missing", None
            if resp.status != 200:
                body = (await resp.text())[:200]
                print(
                    f"fetch_entry_resource({datastore}/{entry_key}) "
                    f"-> HTTP {resp.status}: {body}"
                )
                return "error", None
            return "ok", await resp.json(content_type=None)
    except (asyncio.TimeoutError, aiohttp.ClientError) as error:
        print(
            f"fetch_entry_resource({datastore}/{entry_key}) failed: "
            f"{type(error).__name__}: {error}"
        )
        return "error", None

async def update_entry_resource(
    entry_key, datastore, value, *, etag=None, allow_missing=False,
    universe_id=None, api_key=None, out=None
):
    """Update an existing entry without silently replacing a newer version.

    Pass a dict as `out` to get the written entry back in out["resource"]
    (it carries the new ETag); left as None when the reply had no body.
    """
    url = data_store_entry_url(entry_key, datastore, universe_id)
    if allow_missing:
        url += "?allowMissing=true"
    headers = {
        "x-api-key": api_key or API_KEY,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    payload = {"value": value}
    if etag:
        payload["etag"] = etag

    session = await get_session()
    try:
        async with session.patch(url, headers=headers, json=payload) as resp:
            if resp.status in (200, 201):
                if out is not None:
                    try:
                        out["resource"] = await resp.json(content_type=None)
                    except (ValueError, aiohttp.ClientError):
                        out["resource"] = None
                return "ok"
            if resp.status in (409, 412):
                return "conflict"
            body = (await resp.text())[:200]
            print(
                f"update_entry_resource({datastore}/{entry_key}) "
                f"-> HTTP {resp.status}: {body}"
            )
            return "error"
    except (asyncio.TimeoutError, aiohttp.ClientError) as error:
        print(
            f"update_entry_resource({datastore}/{entry_key}) failed: "
            f"{type(error).__name__}: {error}"
        )
        return "error"

async def create_entry_resource(entry_key, datastore, value, *,
                                universe_id=None, api_key=None):
    """Create an entry that doesn't exist yet. Returns ok/conflict/error.

    v2 has a distinct create endpoint, and PATCH with allowMissing is not a
    substitute for it: against a data store that has never been written to,
    the PATCH answers 400 "Value cannot be null. (Parameter 'value')", naming
    the payload when the store is what's absent. The POST creates both.
    """
    url = (
        f"https://apis.roblox.com/cloud/v2/universes/"
        f"{universe_id or current_universe()}/"
        f"data-stores/{quote(datastore, safe='')}/entries"
    )
    headers = {
        "x-api-key": api_key or API_KEY,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    session = await get_session()
    try:
        # The key goes in the query string, not the path -- and the parameter
        # is `id`, matching every other v2 create. The docs index calls it
        # entry_id, which the API ignores, answering "Entry id required."
        async with session.post(
            url, headers=headers, params={"id": str(entry_key)},
            json={"value": value},
        ) as resp:
            if resp.status in (200, 201):
                return "ok"
            # Someone created it between the read and here.
            if resp.status in (409, 412):
                return "conflict"
            body = (await resp.text())[:200]
            print(
                f"create_entry_resource({datastore}/{entry_key}) "
                f"-> HTTP {resp.status}: {body}"
            )
            return "error"
    except (asyncio.TimeoutError, aiohttp.ClientError) as error:
        print(
            f"create_entry_resource({datastore}/{entry_key}) failed: "
            f"{type(error).__name__}: {error}"
        )
        return "error"

def unwrap_entry_value(value, *, max_depth=6):
    """Peel every buffer layer. Returns (decoded value, layers peeled).

    A healthy entry is one layer. Writing a buffer envelope back through the
    datastore API stored the envelope itself as the buffer's contents, which
    leaves two -- the game unwraps one and finds an envelope where the rows
    should be. tools/inspect_entry.py reports the layer count.
    """
    layers = 0
    for _ in range(max_depth):
        field = buffer_encoding_field(value)
        if field is None:
            break
        value = decode_buffer(value[field], compressed=field == "zbase64")
        layers += 1
    return value, layers

def decode_entry_value(value):
    return unwrap_entry_value(value)[0]

def encode_entry_value(original, new_value):
    """Re-encode a value in whatever envelope the entry already used.

    Roblox may return buffers as raw `base64` or compressed `zbase64`.
    Preserve that choice so in-game buffer.tostring keeps working.
    """
    encoding_field = buffer_encoding_field(original)
    if encoding_field is not None:
        raw = json.dumps(new_value, separators=(",", ":"),
                         ensure_ascii=False).encode("utf-8")
        encoded = (
            zstd.ZstdCompressor().compress(raw)
            if encoding_field == "zbase64" else raw
        )
        # Keep Roblox's exact discriminator and any non-null metadata. Its
        # buffer type marker is not consistently the literal string "buffer".
        envelope = {
            key: value for key, value in original.items()
            if key not in ("base64", "zbase64") and value is not None
        }
        envelope[encoding_field] = base64.b64encode(encoded).decode("ascii")
        return envelope
    return new_value

async def update_entry_with_retry(entry_key, datastore, transform, *, attempts=4,
                                  universe_id=None, api_key=None, default=None):
    """Read-modify-write guarded by the ETag -- Open Cloud's UpdateAsync.

    transform(decoded_value) returns the new value, or None to leave the
    entry alone. Pass default to create the entry when it doesn't exist yet.
    Returns "ok", "skipped", "conflict", "missing", "buffer" or "error".
    """
    for attempt in range(1, attempts + 1):
        status, resource = await fetch_entry_resource(
            entry_key, datastore, universe_id=universe_id, api_key=api_key
        )
        if status == "missing" and default is not None:
            raw_value, etag, allow_missing = default, None, True
        elif status != "ok":
            return status
        else:
            raw_value = resource.get("value")
            etag, allow_missing = resource.get("etag"), False

        # Open Cloud only *reports* a Luau buffer, as {"t": "buffer", ...}. It
        # does not take one back: writing that envelope stores a plain table,
        # and the game then dies on buffer.tostring reading its own entry.
        # Refuse the write rather than corrupt the entry. Restoring one takes
        # a Luau-side SetAsync -- see purge_player_from_board.
        if is_buffer_value(raw_value):
            print(
                f"update_entry_with_retry({datastore}/{entry_key}) refused: "
                f"the entry is a Luau buffer, which Open Cloud cannot write"
            )
            return "buffer"

        new_value = transform(decode_entry_value(raw_value))
        if new_value is None:
            return "skipped"

        result = await update_entry_resource(
            entry_key, datastore,
            encode_entry_value(raw_value, new_value),
            etag=etag, allow_missing=allow_missing,
            universe_id=universe_id, api_key=api_key,
        )
        if result != "conflict":
            return result

        # The game wrote underneath us; re-read and reapply.
        print(f"update_entry_with_retry({datastore}/{entry_key}) "
              f"conflict on attempt {attempt}")
        await asyncio.sleep(0.5 * attempt)
    return "conflict"

async def delete_entry_resource(entry_key, datastore, *, universe_id=None,
                                api_key=None):
    """Delete one datastore entry. True when it's gone."""
    url = data_store_entry_url(entry_key, datastore, universe_id)
    headers = {"x-api-key": api_key or API_KEY, "Accept": "application/json"}
    session = await get_session()
    try:
        async with session.delete(url, headers=headers) as resp:
            if resp.status in (200, 204, 404):
                return True
            body = (await resp.text())[:200]
            print(f"delete_entry_resource({datastore}/{entry_key}) "
                  f"-> HTTP {resp.status}: {body}")
            return False
    except (asyncio.TimeoutError, aiohttp.ClientError) as error:
        print(f"delete_entry_resource({datastore}/{entry_key}) failed: "
              f"{type(error).__name__}: {error}")
        return False

async def fetch_cloud_page(url, label):
    """One page of a v2 list endpoint, as (status, payload).

    Status separates the failures the admin can act on -- a key missing a
    scope, a store that isn't there -- from anything else, which is "error".
    """
    headers = {"x-api-key": API_KEY, "Accept": "application/json"}
    session = await get_session()
    try:
        async with session.get(url, headers=headers) as resp:
            if resp.status == 200:
                return "ok", await resp.json(content_type=None)
            body = (await resp.text())[:200]
            print(f"{label} -> HTTP {resp.status}: {body}")
            if resp.status in (401, 403):
                return "forbidden", None
            if resp.status == 404:
                return "missing", None
            if resp.status == 400:
                return "rejected", None
            return "error", None
    except (asyncio.TimeoutError, aiohttp.ClientError) as error:
        print(f"{label} failed: {type(error).__name__}: {error}")
        return "error", None

def cloud_resource_id(resource):
    """The id of a listed v2 resource, or the tail of its path."""
    if not isinstance(resource, dict):
        return None
    identifier = resource.get("id")
    if isinstance(identifier, str) and identifier:
        return identifier
    path = resource.get("path")
    if isinstance(path, str) and "/" in path:
        return unquote(path.rsplit("/", 1)[-1])
    return None

async def walk_cloud_list(url, field, *, label, query=None,
                          limit=DATASTORE_LIST_LIMIT):
    """Page a v2 list endpoint. Returns (status, ids, more still waiting).

    Stops at the limit rather than walking a store with a key per player to
    the end -- what comes back is only ever read by eye.
    """
    ids = []
    page_token = None
    while True:
        parts = [f"maxPageSize={DATASTORE_PAGE_SIZE}"]
        if query:
            parts.append(query)
        if page_token:
            parts.append(f"pageToken={quote(page_token, safe='')}")

        status, payload = await fetch_cloud_page(f"{url}?{'&'.join(parts)}", label)
        if status != "ok":
            return status, ids, False

        # An empty store omits the field rather than sending an empty list.
        items = (payload or {}).get(field)
        items = items if isinstance(items, list) else []
        for resource in items:
            identifier = cloud_resource_id(resource)
            if identifier is not None:
                ids.append(identifier)

        page_token = (payload or {}).get("nextPageToken")
        if not page_token or not items:
            return "ok", ids, False
        if len(ids) >= limit:
            return "ok", ids[:limit], True

async def list_data_stores():
    """Every data store in the universe, as (status, names, truncated)."""
    return await walk_cloud_list(
        f"https://apis.roblox.com/cloud/v2/universes/{current_universe()}"
        f"/data-stores",
        "dataStores",
        label="list_data_stores",
    )

# Listing a store's entries returns each key with its scope in front --
# "global/114213348" -- and the list filter matches against that form too.
DEFAULT_ENTRY_SCOPE = "global/"

def data_store_entries_url(datastore):
    return (
        f"https://apis.roblox.com/cloud/v2/universes/{current_universe()}"
        f"/data-stores/{quote(datastore, safe='')}/entries"
    )

async def data_store_scope_prefix(datastore):
    """"global/" when this store lists its keys scoped, else "".

    One small page tells: every listed id carries the scope or none do.
    """
    status, ids, _ = await walk_cloud_list(
        data_store_entries_url(datastore), "dataStoreEntries",
        label=f"data_store_scope_prefix({datastore})", limit=1,
    )
    if status == "ok" and ids and str(ids[0]).startswith(DEFAULT_ENTRY_SCOPE):
        return DEFAULT_ENTRY_SCOPE
    return ""

def unscoped_key(identifier, scope_prefix):
    """The key `!datastore get` takes. Other scopes keep their prefix."""
    if scope_prefix and identifier.startswith(scope_prefix):
        return identifier[len(scope_prefix):]
    return identifier

async def list_data_store_keys(datastore, prefix=None, *, limit=DATASTORE_LIST_LIMIT,
                               scope_prefix=None):
    """Keys in one data store, as (status, keys, truncated).

    Keys come back without the default scope, ready for `!datastore get`.
    A prefix is pushed to Roblox, which is the only way to narrow a store
    holding more keys than the walk limit. If it refuses the expression the
    walk runs unfiltered and the prefix is applied here instead.
    """
    url = data_store_entries_url(datastore)
    label = f"list_data_store_keys({datastore})"
    if scope_prefix is None:
        scope_prefix = await data_store_scope_prefix(datastore)

    def strip(result):
        status, ids, truncated = result
        return status, [unscoped_key(i, scope_prefix) for i in ids], truncated

    if not prefix:
        return strip(await walk_cloud_list(url, "dataStoreEntries", label=label, limit=limit))

    full_prefix = scope_prefix + prefix
    # The filter is a quoted string, so the prefix can't carry its own quote.
    escaped = full_prefix.replace("\\", "\\\\").replace('"', '\\"')
    expression = 'id.startsWith("' + escaped + '")'
    status, keys, truncated = await walk_cloud_list(
        url, "dataStoreEntries", label=label,
        query="filter=" + quote(expression, safe=""), limit=limit,
    )
    if status != "rejected":
        return strip((status, keys, truncated))

    print(f"{label}: filter refused, narrowing locally instead")
    status, keys, truncated = await walk_cloud_list(
        url, "dataStoreEntries", label=label, limit=limit,
    )
    return strip((status, [key for key in keys if key.startswith(full_prefix)], truncated))

# Where a key that isn't a player ID can start. Keys list in sorted order,
# digits first, so in a store with a key per player the named keys come
# after every ID -- past the list limit. Asking per starting character
# reaches them directly.
NAMED_KEY_STARTS = string.ascii_letters + "_-.:@#$!~+"
# Parallel Open Cloud requests for the per-character and per-store walks.
DATASTORE_WALK_CONCURRENCY = 4

async def list_data_store_named_keys(datastore):
    """Keys not starting with a digit, as (status, keys, truncated)."""
    semaphore = asyncio.Semaphore(DATASTORE_WALK_CONCURRENCY)
    scope_prefix = await data_store_scope_prefix(datastore)

    async def walk(start):
        async with semaphore:
            return await list_data_store_keys(datastore, start, scope_prefix=scope_prefix)

    results = await asyncio.gather(*(walk(start) for start in NAMED_KEY_STARTS))
    keys, truncated = [], False
    for status, found, more in results:
        if status != "ok":
            return status, keys, truncated
        keys.extend(found)
        truncated = truncated or more
    return "ok", sorted(set(keys)), truncated

async def list_ordered_entries(datastore, scope, *, limit=ORDERED_LIST_LIMIT):
    """One page of an ordered store's scope, highest value first.

    Returns (status, [(id, value)], more still waiting).
    """
    url = (
        f"https://apis.roblox.com/cloud/v2/universes/{current_universe()}/"
        f"ordered-data-stores/{quote(datastore, safe='')}/"
        f"scopes/{quote(scope, safe='')}/entries"
        f"?maxPageSize={limit}&orderBy={quote('value desc', safe='')}"
    )
    status, payload = await fetch_cloud_page(
        url, f"list_ordered_entries({datastore}/{scope})"
    )
    if status != "ok":
        return status, [], False

    entries = (payload or {}).get("orderedDataStoreEntries")
    entries = entries if isinstance(entries, list) else []
    rows = []
    for entry in entries:
        identifier = cloud_resource_id(entry)
        if identifier is None:
            continue
        # int64 arrives as a string often enough to coerce every time.
        value = entry.get("value") if isinstance(entry, dict) else None
        if isinstance(value, str):
            try:
                value = int(value)
            except ValueError:
                pass
        rows.append((identifier, value))

    return "ok", rows, bool((payload or {}).get("nextPageToken"))

async def fetch_ordered_entry_resource(entry_key, datastore, scope):
    """The whole ordered entry, rather than fetch_ordered_entry's number."""
    return await fetch_cloud_page(
        ordered_entry_url(entry_key, datastore, scope),
        f"fetch_ordered_entry_resource({datastore}/{scope}/{entry_key})",
    )

def invalidate_maps_cache():
    _maps_cache.pop(current_universe(), None)

def decode_json_value(value):
    """Decode JSON stored in a Roblox buffer, byte string, or JSON string."""
    value = decode_entry_value(value)
    if isinstance(value, (bytes, bytearray)):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError:
            return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value

def find_account_code(codes, account_id):
    account_id = str(account_id)
    for code, stored_account_id in codes.items():
        if str(stored_account_id) == account_id:
            return code
    return None

async def delete_link_code(code, account_id):
    """Delete a code only if it still maps to the expected Discord account."""
    async with _account_link_lock:
        for _ in range(MAX_ATTEMPTS):
            fetch_status, resource = await fetch_entry_resource(
                "Codes", ACCOUNT_LINK_DATASTORE, fresh=True
            )
            if fetch_status == "missing":
                return "absent"
            if fetch_status == "error":
                return "error"

            raw_codes = resource.get("value")
            codes = decode_entry_value(raw_codes)
            if not isinstance(codes, dict):
                return "absent"
            if str(codes.get(code)) != str(account_id):
                return "absent"

            del codes[code]
            result = await update_entry_resource(
                "Codes",
                ACCOUNT_LINK_DATASTORE,
                encode_entry_value(raw_codes, codes),
                etag=resource.get("etag"),
            )
            if result == "ok":
                return "deleted"
            if result != "conflict":
                return "error"

        return "error"


def link_code_expiry_record(account_id, expires_at):
    return {
        "AccountId": str(account_id),
        "ExpiresAt": int(expires_at),
    }


def parse_link_code_expiry(record, account_id):
    if not isinstance(record, dict):
        return None
    if str(record.get("AccountId")) != str(account_id):
        return None
    try:
        return int(record.get("ExpiresAt"))
    except (TypeError, ValueError):
        return None


async def save_link_code_expiry(code, account_id, expires_at):
    """Persist a timer separately so Codes remains {code: DiscordUserId}."""
    def transform(stored):
        stored = dict(stored) if isinstance(stored, dict) else {}
        stored[code] = link_code_expiry_record(account_id, expires_at)
        return stored

    return await update_entry_with_retry(
        LINK_CODE_EXPIRATIONS_KEY,
        ACCOUNT_LINK_DATASTORE,
        transform,
        default={},
    )


async def remove_link_code_expiry(code):
    def transform(stored):
        if not isinstance(stored, dict) or code not in stored:
            return None
        stored = dict(stored)
        del stored[code]
        return stored

    return await update_entry_with_retry(
        LINK_CODE_EXPIRATIONS_KEY,
        ACCOUNT_LINK_DATASTORE,
        transform,
        default={},
    )


async def expire_link_code(code, account_id, expires_at):
    try:
        delay = max(0, expires_at - time.time())
        await asyncio.sleep(delay)

        # Keep retrying temporary Open Cloud failures after expiry. The guarded
        # delete cannot remove a replacement code or another user's code.
        while True:
            try:
                result = await delete_link_code(code, account_id)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                print(
                    f"Link code {code} expiration failed: "
                    f"{type(error).__name__}: {error}"
                )
                result = "error"
            if result in ("deleted", "absent"):
                await remove_link_code_expiry(code)
                print(f"Expired account-link code {code}: {result}")
                break
            print(f"Link code {code} expiration will retry in 30 seconds")
            await asyncio.sleep(30)
    finally:
        current_task = asyncio.current_task()
        if _link_code_tasks.get(code) is current_task:
            _link_code_expirations.pop(code, None)
            _link_code_tasks.pop(code, None)


def schedule_link_code_expiry(code, account_id, expires_at):
    """Start one in-process cleanup task for a persisted expiration."""
    existing_expiry = _link_code_expirations.get(code)
    if existing_expiry is not None:
        return existing_expiry

    expires_at = int(expires_at)
    _link_code_expirations[code] = expires_at
    _link_code_tasks[code] = asyncio.create_task(
        expire_link_code(code, account_id, expires_at)
    )
    return expires_at


async def ensure_link_code_expiry(code, account_id, expires_at=None):
    """Persist and schedule a code's five-minute cleanup."""
    existing_expiry = _link_code_expirations.get(code)
    if existing_expiry is not None:
        return existing_expiry

    expires_at = int(expires_at or (time.time() + LINK_CODE_TTL))
    result = await save_link_code_expiry(code, account_id, expires_at)
    if result not in ("ok", "skipped"):
        print(
            f"Couldn't persist expiration for link code {code}: {result}; "
            "the in-process timer will still run"
        )
    return schedule_link_code_expiry(code, account_id, expires_at)


async def cancel_link_code_expiry(code):
    """Cancel and forget a code's scheduled cleanup after verification."""
    _link_code_expirations.pop(code, None)
    task = _link_code_tasks.pop(code, None)
    if task is not None and not task.done():
        task.cancel()
    await remove_link_code_expiry(code)


async def restore_link_code_expirations():
    """Restore pending five-minute timers after a process or server restart."""
    async with _account_link_lock:
        codes_status, codes_resource = await fetch_entry_resource(
            "Codes", ACCOUNT_LINK_DATASTORE, fresh=True
        )
        if codes_status == "missing":
            codes = {}
        elif codes_status == "ok":
            codes = decode_entry_value(codes_resource.get("value"))
            codes = codes if isinstance(codes, dict) else {}
        else:
            return "error"

        expiry_status, expiry_resource = await fetch_entry_resource(
            LINK_CODE_EXPIRATIONS_KEY, ACCOUNT_LINK_DATASTORE, fresh=True
        )
        if expiry_status == "ok":
            persisted = decode_entry_value(expiry_resource.get("value"))
            persisted = persisted if isinstance(persisted, dict) else {}
        elif expiry_status == "missing":
            persisted = {}
        else:
            return "error"

        # Legacy codes have no creation time, so expire them immediately. New
        # codes persist their deadline and retain the remainder across restarts.
        now = int(time.time())
        restored = {}
        timers = []
        for code, account_id in codes.items():
            expires_at = parse_link_code_expiry(
                persisted.get(code), account_id
            )
            if expires_at is None:
                expires_at = now
            restored[code] = link_code_expiry_record(account_id, expires_at)
            timers.append((code, account_id, expires_at))

        def replace_expirations(_stored):
            return restored

        save_status = await update_entry_with_retry(
            LINK_CODE_EXPIRATIONS_KEY,
            ACCOUNT_LINK_DATASTORE,
            replace_expirations,
            default={},
        )
        if save_status != "ok":
            return save_status

        for code, account_id, expires_at in timers:
            schedule_link_code_expiry(code, account_id, expires_at)
        print(f"Restored {len(timers)} account-link expiration timer(s)")
        return "ok"


async def restore_link_code_expirations_until_ready():
    """Retry restoration until Open Cloud is reachable."""
    global _link_expirations_restored
    while not _link_expirations_restored:
        try:
            status = await restore_link_code_expirations()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            print(
                "Account-link expiration restoration crashed: "
                f"{type(error).__name__}: {error}"
            )
            status = "error"
        if status == "ok":
            _link_expirations_restored = True
            return
        print(
            "Account-link expiration restoration failed: "
            f"{status}; retrying in 30 seconds"
        )
        await asyncio.sleep(30)

async def create_link_code(account_id, *, previous_code=None):
    """Add or reuse a code; returns (status, code, Unix expiry)."""
    async with _account_link_lock:
        for _ in range(MAX_ATTEMPTS):
            fetch_status, resource = await fetch_entry_resource(
                "Codes", ACCOUNT_LINK_DATASTORE, fresh=True
            )
            if fetch_status == "error":
                return "error", None, None

            resource = resource or {}
            raw_codes = resource.get("value")
            codes = decode_entry_value(raw_codes)
            if not isinstance(codes, dict):
                codes = {}

            active_code = find_account_code(codes, account_id)
            if previous_code is not None:
                if previous_code in codes:
                    expires_at = await ensure_link_code_expiry(
                        previous_code, account_id
                    )
                    return "pending", previous_code, expires_at
                if active_code is not None:
                    expires_at = await ensure_link_code_expiry(
                        active_code, account_id
                    )
                    return "active", active_code, expires_at
            elif active_code is not None:
                expires_at = await ensure_link_code_expiry(
                    active_code, account_id
                )
                return "active", active_code, expires_at

            code = "".join(
                secrets.choice(LINK_CODE_ALPHABET) for _ in range(LINK_CODE_LENGTH)
            )
            while code in codes:
                code = "".join(
                    secrets.choice(LINK_CODE_ALPHABET)
                    for _ in range(LINK_CODE_LENGTH)
                )

            codes[code] = str(account_id)
            result = await update_entry_resource(
                "Codes",
                ACCOUNT_LINK_DATASTORE,
                encode_entry_value(raw_codes, codes),
                etag=resource.get("etag"),
                allow_missing=fetch_status == "missing",
            )
            if result == "ok":
                expires_at = await ensure_link_code_expiry(code, account_id)
                return "created", code, expires_at
            if result != "conflict":
                return "error", None, None

        return "error", None, None

async def fetch_role_rules(guild_id):
    """The role rules for one guild, as a list."""
    rules = await fetch_entry("Rules", datastore=ROLES_DATASTORE)
    if not isinstance(rules, dict):
        return []
    guild_rules = rules.get(str(guild_id))
    return guild_rules if isinstance(guild_rules, list) else []

async def save_role_rules(guild_id, mutate):
    """Read-modify-write one guild's rules. mutate(list) returns the new list."""
    def transform(stored):
        stored = stored if isinstance(stored, dict) else {}
        current = stored.get(str(guild_id))
        current = current if isinstance(current, list) else []
        updated = mutate(list(current))
        if updated is None:
            return None
        stored[str(guild_id)] = updated
        return stored

    return await update_entry_with_retry(
        "Rules", ROLES_DATASTORE, transform, default={},
    )

async def map_finishers(map_id, cache):
    """Roblox IDs on a map's leaderboard, fetched once per sync."""
    if map_id in cache:
        return cache[map_id]
    board = await fetch_entry(
        MAP_LEADERBOARD_KEY.format(id=map_id), datastore="Leaderboards"
    )
    finishers = set()
    if isinstance(board, list):
        for row in board:
            if isinstance(row, dict) and row.get("UserId") is not None:
                try:
                    finishers.add(int(row["UserId"]))
                except (TypeError, ValueError):
                    continue
    cache[map_id] = finishers
    return finishers

def rule_role_id(rule):
    """Return an exact Discord role snowflake, rejecting damaged floats."""
    raw_role_id = rule.get("role") if isinstance(rule, dict) else None
    if isinstance(raw_role_id, bool) or isinstance(raw_role_id, float):
        # Discord snowflakes exceed JSON's safe integer range. Once Roblox
        # returns one as a float, its original digits cannot be recovered.
        return None
    if isinstance(raw_role_id, int):
        return raw_role_id if raw_role_id > 0 else None
    if isinstance(raw_role_id, str) and raw_role_id.isascii() and raw_role_id.isdigit():
        role_id = int(raw_role_id)
        return role_id if role_id > 0 else None
    return None


async def qualifying_roles(rules, roblox_id, *, map_cache):
    """Return (earned role IDs, role IDs skipped after lookup failures)."""
    badge_ids = [r["value"] for r in rules if r.get("type") == "badge"]
    owned_badges = (
        await fetch_owned_badge_ids(roblox_id, badge_ids) if badge_ids else set()
    )

    earned = set()
    unresolved = set()
    for rule in rules:
        kind, value = rule.get("type"), rule.get("value")
        role_id = rule_role_id(rule)
        if role_id is None:
            continue
        if kind == "badge" and value in owned_badges:
            earned.add(role_id)
        elif kind == "map" and roblox_id in await map_finishers(value, map_cache):
            earned.add(role_id)
    return earned, unresolved

def manageable_role(guild, role_id):
    """The role, when the bot is actually allowed to grant or take it."""
    role = guild.get_role(role_id)
    if role is None or role.managed or role.is_default():
        return None
    me = guild.me
    if me is None or not me.guild_permissions.manage_roles:
        return None
    return role if role < me.top_role else None

async def sync_member_roles(member, roblox_id, rules, *, map_cache, apply=True):
    """Bring one member's roles in line with the rules.

    Only roles named by a rule are ever touched, so unrelated roles are
    left alone. Returns (added, removed, blocked) as role lists. With
    apply=False nothing is changed: it only says what a sync would do.
    """
    # A rule whose condition this build no longer understands is ignored
    # outright -- treating it as unmet would strip the role from everyone.
    rules = [rule for rule in rules if rule.get("type") in ROLE_CONDITIONS]
    earned, unresolved = await qualifying_roles(
        rules, roblox_id, map_cache=map_cache
    )
    governed = {
        role_id for rule in rules
        if (role_id := rule_role_id(rule)) is not None
    } - SYNC_CATEGORY_ROLE_IDS - unresolved
    held = {role.id for role in member.roles}

    blocked = []
    add, remove = [], []
    for role_id in governed:
        role = manageable_role(member.guild, role_id)
        if role is None:
            # Missing, or above the bot in the hierarchy.
            if (role_id in earned) != (role_id in held):
                blocked.append(role_id)
            continue
        if role_id in earned and role_id not in held:
            add.append(role)
        elif role_id not in earned and role_id in held:
            remove.append(role)

    # Category roles are unconditional and deliberately absent from the
    # returned `add` list, keeping them out of the user-facing sync summary.
    category_add = []
    for role_id in SYNC_CATEGORY_ROLE_IDS - held:
        role = manageable_role(member.guild, role_id)
        if role is not None:
            category_add.append(role)

    roles_to_add = add + category_add
    if not apply:
        return add, remove, blocked
    if roles_to_add:
        await member.add_roles(*roles_to_add, reason="RazzBot role sync")
    if remove:
        await member.remove_roles(*remove, reason="RazzBot role sync")
    return add, remove, blocked

def wears_server_tag(member):
    tag = member.primary_guild
    return bool(tag.identity_enabled) and tag.id == member.guild.id

async def sync_server_tag_role(member):
    """Give or take the tag role. Quietly skips a guild without that role."""
    role = manageable_role(member.guild, int(SERVER_TAG_ROLE_ID))
    if role is None:
        return
    wearing = wears_server_tag(member)
    if wearing == (role in member.roles):
        return
    try:
        if wearing:
            await member.add_roles(role, reason="Wearing the server tag")
        else:
            await member.remove_roles(role, reason="Stopped wearing the server tag")
    except discord.HTTPException as error:
        print(f"Couldn't update the server tag role for {member.id}: {error}")

async def sync_server_tag_roles():
    """Catch up on tags changed while the bot wasn't listening."""
    for guild in bot.guilds:
        for member in guild.members:
            await sync_server_tag_role(member)

@bot.event
async def on_user_update(_before, after):
    for guild in after.mutual_guilds:
        member = guild.get_member(after.id)
        if member is not None:
            await sync_server_tag_role(member)

@bot.event
async def on_member_join(member):
    await sync_server_tag_role(member)

# The Linked table as last read, per universe: {discord id: roblox id}.
_linked_cache = {}

async def fetch_linked_user_id(account_id):
    """The linked Roblox user ID, or None.

    A recent copy of the table answers when it has the account. A miss
    always reads fresh: the game writes links, not the bot, so nothing here
    knows when one lands, and someone who just linked must not be told
    they haven't.
    """
    cached = _linked_cache.get(current_universe())
    if cached and time.monotonic() - cached[0] < LINKED_CACHE_TTL:
        stored = cached[1].get(normalize_discord_id(account_id))
        try:
            if stored is not None:
                return int(stored)
        except (TypeError, ValueError):
            pass
    _, user_id = await fetch_linked_account(account_id)
    return user_id

def in_home_guild(guild):
    """True in the home server, the one place achievement roles exist."""
    return (
        guild is not None
        and HOME_GUILD is not None
        and guild.id == HOME_GUILD.id
    )

def normalize_discord_id(value):
    """Normalize datastore keys to the digits in a Discord snowflake."""
    return "".join(
        character for character in str(value)
        if character.isascii() and character.isdigit()
    )

async def fetch_linked_account(account_id, *, attempts=1):
    """Return (status, Roblox user ID) for a Discord account link."""
    expected_id = normalize_discord_id(account_id)
    last_status = "error"

    for attempt in range(attempts):
        fetch_status, resource = await fetch_entry_resource(
            "Linked", ACCOUNT_LINK_DATASTORE, fresh=True
        )
        if fetch_status == "ok":
            try:
                linked = decode_json_value(resource.get("value"))
            except Exception as error:
                print(
                    "AccountLinking/Linked decode failed: "
                    f"{type(error).__name__}: {error}"
                )
                last_status = "error"
            else:
                if not isinstance(linked, dict):
                    print(
                        "AccountLinking/Linked has unexpected type: "
                        f"{type(linked).__name__}"
                    )
                    last_status = "error"
                else:
                    last_status = "missing"
                    by_account = {
                        normalize_discord_id(key): value
                        for key, value in linked.items()
                    }
                    _linked_cache[current_universe()] = (
                        time.monotonic(), by_account
                    )
                    if expected_id in by_account:
                        try:
                            return "linked", int(by_account[expected_id])
                        except (TypeError, ValueError):
                            print(
                                "AccountLinking/Linked contains an invalid Roblox "
                                f"user ID for Discord account {expected_id}"
                            )
                            return "error", None

                    print(
                        f"AccountLinking/Linked has no key for {expected_id} "
                        f"({len(by_account)} accounts linked)"
                    )
        elif fetch_status == "missing":
            last_status = "missing"
        else:
            last_status = "error"

        if attempt + 1 < attempts:
            await asyncio.sleep(1)

    return last_status, None

_owned_badges_cache = {}

_universe_badges_cache = {}

async def fetch_universe_badges():
    """Every badge the game defines. Public, no auth needed.

    Cached per universe, but only once every page came back: a list cut
    short by a failed page would hide badges until the entry expired.
    """
    universe = current_universe()
    cached = _universe_badges_cache.get(universe)
    if cached and time.monotonic() - cached[0] < UNIVERSE_BADGES_CACHE_TTL:
        return list(cached[1])

    badges, cursor = [], None
    while True:
        url = (f"https://badges.roblox.com/v1/universes/{universe}/badges"
               f"?limit=100&sortOrder=Asc")
        if cursor:
            url += f"&cursor={quote(cursor)}"
        data = await request_json(url, label="fetch_universe_badges")
        if not data:
            return badges
        badges.extend(data.get("data") or [])
        cursor = data.get("nextPageCursor")
        if not cursor:
            break

    if badges:
        _universe_badges_cache[universe] = (time.monotonic(), badges)
    return list(badges)

async def _badge_is_owned(user_id, badge_id, semaphore):
    async with semaphore:
        url = (f"https://inventory.roblox.com/v1/users/{user_id}"
               f"/items/Badge/{badge_id}/is-owned")
        # The body is a bare `true` or `false`, which is still valid JSON.
        owned = await request_json(url, label=f"badge_is_owned({badge_id})")
        return badge_id, owned is True

def evict_expired_owned_badges(now):
    """Drop finished entries. Each new player and badge set gets its own key,
    so without this the cache grows until the bot restarts."""
    expired = [key for key, entry in _owned_badges_cache.items()
               if now - entry[0] >= OWNED_BADGES_CACHE_TTL]
    for key in expired:
        del _owned_badges_cache[key]

async def fetch_owned_badge_ids(user_id, badge_ids):
    """Which of badge_ids the player owns. One request per badge, so the
    result is cached briefly per player."""
    now = time.monotonic()
    # Keyed by the badges asked about too: /sync asks only for the rule
    # badges, and that answer must not stand in for the full badge card.
    cache_key = (current_universe(), user_id, frozenset(badge_ids))
    cached = _owned_badges_cache.get(cache_key)
    if cached and now - cached[0] < OWNED_BADGES_CACHE_TTL:
        return cached[1]

    semaphore = asyncio.Semaphore(BADGE_CONCURRENCY)
    results = await asyncio.gather(*(
        _badge_is_owned(user_id, badge_id, semaphore) for badge_id in badge_ids
    ))
    owned = {badge_id for badge_id, has in results if has}
    evict_expired_owned_badges(now)
    _owned_badges_cache[cache_key] = (now, owned)
    return owned

async def fetch_badge_icons(badge_ids):
    """Badge icon URLs keyed by badge ID. One batched request."""
    ids = [str(b) for b in badge_ids if b is not None]
    if not ids:
        return {}

    url = (
        "https://thumbnails.roblox.com/v1/badges/icons"
        f"?badgeIds={','.join(ids)}&size={BADGE_ICON_SIZE}"
        "&format=Png&isCircular=false"
    )
    data = await request_json(url, label="fetch_badge_icons")
    if not data:
        return {}

    icons = {}
    for item in data.get("data", []):
        if item.get("state") == "Completed" and item.get("imageUrl"):
            icons[item.get("targetId")] = item["imageUrl"]
    return icons

async def fetch_ordered_entry(entry_key, datastore="Data", scope="Wins"):
    """Read one entry from an ordered datastore, which has its own endpoint.

    Returns the integer value, or None. int64 fields often arrive as strings
    in JSON, so the value is coerced.
    """
    url = (
        f"https://apis.roblox.com/cloud/v2/universes/{current_universe()}/"
        f"ordered-data-stores/{quote(datastore, safe='')}/"
        f"scopes/{quote(scope, safe='')}/"
        f"entries/{quote(str(entry_key), safe='')}"
    )
    headers = {"x-api-key": API_KEY, "Accept": "application/json"}
    data = await request_json(
        url, headers=headers,
        label=f"fetch_ordered_entry({datastore}/{scope}/{entry_key})",
    )
    if not data:
        return None

    value = data.get("value")
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return value if isinstance(value, (int, float)) else None

async def fetch_ordered_leaderboard(datastore="Data", scope="Wins", limit=10):
    """Return the highest-valued entries from an ordered datastore."""
    url = (
        f"https://apis.roblox.com/cloud/v2/universes/{current_universe()}/"
        f"ordered-data-stores/{quote(datastore, safe='')}/"
        f"scopes/{quote(scope, safe='')}/entries"
        f"?maxPageSize={limit}&orderBy={quote('value desc', safe='')}"
    )
    headers = {"x-api-key": API_KEY, "Accept": "application/json"}
    data = await request_json(
        url, headers=headers,
        label=f"fetch_ordered_leaderboard({datastore}/{scope})",
    )
    if not data:
        return None

    entries = data.get("orderedDataStoreEntries")
    if not isinstance(entries, list):
        return None

    leaderboard = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue

        entry_id = entry.get("id")
        try:
            user_id = int(entry_id)
        except (TypeError, ValueError):
            user_id = None

        value = entry.get("value")
        if isinstance(value, str):
            try:
                value = int(value)
            except ValueError:
                continue
        if not isinstance(value, (int, float)):
            continue

        leaderboard.append({
            "UserId": user_id,
            "Name": str(entry_id) if user_id is None and entry_id is not None else None,
            "Value": value,
        })
    return leaderboard

def cup_day_today():
    """The cup's current day. Its rollover is 9 hours behind UTC."""
    return (datetime.now(timezone.utc) - timedelta(hours=9)).date()

def get_todays_date():
    return cup_day_today().strftime("%d/%m/%Y")

def parse_cup_date(text):
    try:
        return datetime.strptime(text.strip(), "%d/%m/%Y").date()
    except (ValueError, AttributeError):
        return None

async def resolve_current_cup(todays_map):
    """Today's cup index and map ID, allowing for a stale TodaysMap.

    The entry is only written when a player joins, so after the 09:00 UTC
    rollover it can still hold yesterday's cup. When its Date isn't today's
    cup day, the live cup is the next one in the queue -- the game advances
    a single cup per join regardless of how long it sat idle.
    """
    index = todays_map.get("Index") if isinstance(todays_map, dict) else None
    map_id = todays_map.get("Id") if isinstance(todays_map, dict) else None
    if not isinstance(index, int):
        return None, None

    raw_date = todays_map.get("Date")
    stamp = parse_cup_date(raw_date)
    if stamp is None:
        print(f"TodaysMap Date unreadable ({raw_date!r}); "
              f"using stored Daily Cup #{index}")
        return index, map_id

    if stamp == cup_day_today():
        return index, map_id

    next_index = index + 1
    print(f"TodaysMap is stale (Date {stamp}, today {cup_day_today()}); "
          f"advancing to Daily Cup #{next_index}")
    return next_index, await get_cup_map_id(next_index, todays_map)

async def cup_map_rotation(todays_map):
    """The accepted-submission rotation, as an index -> map ID function.

    Built once and reused, so resolving a whole medal history costs a single
    Submissions read rather than one per cup.
    """
    current_index = todays_map.get("Index") if isinstance(todays_map, dict) else None
    current_id = todays_map.get("Id") if isinstance(todays_map, dict) else None

    submissions = await fetch_entry("Submissions")
    accepted = [
        submission for submission in submissions
        if isinstance(submission, dict)
        and submission.get("Status") == "Accepted"
        and submission.get("Id") is not None
    ] if isinstance(submissions, list) else []
    accepted.sort(key=lambda submission: submission.get("Timestamp", 0))
    map_ids = [submission["Id"] for submission in accepted]

    def resolve(index):
        if index == current_index and current_id is not None:
            return current_id
        if not map_ids:
            return None
        if isinstance(current_index, int) and current_id in map_ids:
            position = map_ids.index(current_id)
            return map_ids[(position + index - current_index) % len(map_ids)]
        return map_ids[index % len(map_ids)]

    return resolve

async def get_cup_map_id(index, todays_map):
    """Resolve a cup index to its map, anchored to the current rotation."""
    current_index = todays_map.get("Index") if isinstance(todays_map, dict) else None
    current_id = todays_map.get("Id") if isinstance(todays_map, dict) else None
    # Answered without touching Submissions, which the live cup usually is.
    if index == current_index and current_id is not None:
        return current_id
    return (await cup_map_rotation(todays_map))(index)

def cup_date_for_index(index, current_index):
    """The cup day an index fell on, counted back from the live cup."""
    if not isinstance(index, int) or not isinstance(current_index, int):
        return None
    return cup_day_today() - timedelta(days=current_index - index)

def coerce_cup_index(value):
    """A stored cup index as an int, however Roblox serialised it."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None

def format_time(time_value):
    minutes = (time_value / 60) % 60
    seconds = time_value % 60
    milliseconds = (seconds * 1000) % 1000

    return f"{int(minutes):02d}:{int(seconds):02d}.{int(milliseconds):03d}"

def country_code_to_emoji(code: str) -> str:
    if not isinstance(code, str):
        return ""
    code = code.strip().upper()
    if len(code) != 2 or not code.isalpha():
        return ""
    return ''.join(chr(127397 + ord(c)) for c in code)

def dig(data, *keys, default=None):
    """Walk nested dicts, returning default the moment anything is missing."""
    for key in keys:
        if not isinstance(data, dict):
            return default
        data = data.get(key)
        if data is None:
            return default
    return data

def format_number(value):
    """Trim the .0 off whole floats so 21167.5 and 8 both read naturally."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return f"{value:,}" if isinstance(value, (int, float)) else "0"

def get_medal_emoji(pos):
    if pos == 0:
        return "<:DiamondMedal:1466201150314385471>"
    elif pos == 1:
        return "<:GoldMedal:1466201173877981449>"
    elif pos == 2:
        return "<:SilverMedal:1466201197840044065>"
    elif pos == 3:
        return "<:BronzeMedal:1466201227997089873>"
    else:
        return ""

def get_cup_medal_emoji(rank, total):
    """Match the game's 1-based GetMedal(Rank, Total) calculation."""
    tier = cup_medal_tier(rank, total)
    return "" if tier is None else get_medal_emoji(tier)

def cup_medal_tier(rank, total):
    """The game's GetMedal(Rank, Total) as a MEDAL_TIERS index (0 is
    Diamond), or None for no medal. Rank is 1-based."""
    if total <= 0:
        return None

    diamond_slots = 1
    gold_slots = 1
    silver_slots = 1
    bronze_slots = 1

    remaining = total - (
        diamond_slots + gold_slots + silver_slots + bronze_slots
    )
    if remaining > 0:
        diamond_slots = max(diamond_slots, total * 5 // 100)
        gold_slots = max(gold_slots, total * 25 // 100)
        silver_slots = max(silver_slots, total * 50 // 100)
        bronze_slots = max(bronze_slots, total * 90 // 100)

    cumulative = 0
    for tier, slots in enumerate(
        (diamond_slots, gold_slots, silver_slots, bronze_slots)
    ):
        cumulative += slots
        if rank <= cumulative:
            return tier
    return None

async def fetch_user_id(username):
    """Resolve a Roblox username to (id, canonical_name), or (None, None).

    The lookup is a POST; Roblox retired the GET equivalent.
    """
    data = await request_json(
        "https://users.roblox.com/v1/usernames/users",
        label=f"fetch_user_id({username})",
        json_body={"usernames": [username], "excludeBannedUsers": False},
    )
    if not data:
        return None, None
    users = data.get("data") or []
    if not users:
        return None, None
    # Roblox matches case-insensitively; take the name it considers canonical.
    return users[0].get("id"), users[0].get("name")

def normalize_user_id(value):
    """A Roblox user ID as an int, or None. Boards store it either way."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None

async def fetch_usernames(user_ids):
    """Resolve many user IDs to names in one request per 100."""
    unique = [uid for uid in dict.fromkeys(user_ids) if uid is not None]
    if not unique:
        return {}

    names = {}
    for start in range(0, len(unique), 100):
        chunk = unique[start:start + 100]
        data = await request_json(
            "https://users.roblox.com/v1/users",
            label=f"fetch_usernames({len(chunk)})",
            json_body={"userIds": chunk, "excludeBannedUsers": False},
        )
        if not data:
            continue
        for user in data.get("data") or []:
            if user.get("id") is not None and user.get("name"):
                names[user["id"]] = user["name"]
    return names

async def fetch_username(user_id):
    url = f"https://users.roblox.com/v1/users/{user_id}"
    data = await request_json(url, label=f"fetch_username({user_id})")
    return data.get("name") if data else None

async def resolve_command_user(ctx, username):
    """Resolve an explicit username or the caller's linked Roblox account."""
    if username:
        user_id, canonical = await fetch_user_id(username)
        if not user_id:
            await ctx.send(f"No Roblox user named `{username}`.")
            return None, None
        return user_id, canonical

    user_id = await fetch_linked_user_id(ctx.author.id)
    if user_id is None:
        await ctx.send(
            "You don't have a linked Roblox account. Use `/link` or provide "
            "a username."
        )
        return None, None

    canonical = await fetch_username(user_id)
    if canonical is None:
        await ctx.send("Your linked Roblox account could not be found.")
        return None, None
    return user_id, canonical

def format_position(pos):
    return f"`{f'#{pos + 1}':>3}`"

def resolve_medal(pos, total):
    """Resolve a cup medal using the full participant count."""
    return get_cup_medal_emoji(pos + 1, total)

async def fetch_headshots(user_ids):
    """Roblox avatar headshot URLs, keyed by user ID. One batched request."""
    ids = [str(u) for u in user_ids if u is not None]
    if not ids:
        return {}

    url = (
        "https://thumbnails.roblox.com/v1/users/avatar-headshot"
        f"?userIds={','.join(ids)}&size={HEADSHOT_SIZE}&format=Png&isCircular=true"
    )
    data = await request_json(url, label="fetch_headshots")
    if not data:
        return {}

    headshots = {}
    for item in data.get("data", []):
        if item.get("state") == "Completed" and item.get("imageUrl"):
            headshots[item.get("targetId")] = item["imageUrl"]
    return headshots

# Square, for the image cards' framed avatar tile.
AVATAR_IMAGE_SIZE = "420x420"

async def download_bytes(url, label):
    """GET a file's raw bytes, or None. For images the cards draw in."""
    try:
        session = await get_session()
        async with session.get(url) as resp:
            if resp.status != 200:
                print(f"{label} -> HTTP {resp.status}")
                return None
            return await resp.read()
    except (asyncio.TimeoutError, aiohttp.ClientError) as e:
        print(f"{label} -> {type(e).__name__}: {e}")
        return None

async def fetch_avatar_png(user_id):
    """A player's square headshot as PNG bytes, or None if it can't be had."""
    url = (
        "https://thumbnails.roblox.com/v1/users/avatar-headshot"
        f"?userIds={user_id}&size={AVATAR_IMAGE_SIZE}&format=Png&isCircular=false"
    )
    data = await request_json(url, label="fetch_avatar_png")
    item = next(iter((data or {}).get("data") or []), None)
    if not item or item.get("state") != "Completed" or not item.get("imageUrl"):
        return None
    return await download_bytes(item["imageUrl"], "fetch_avatar_png")

# A player's chosen profile card background lives in the Roles data store,
# which the API key can already write, one small entry per player:
# {"MapId": <community map id>}.
PROFILE_BACKGROUND_KEY = "Background_{}"

# Every player's username flair lives in one Main_Data entry, a Luau buffer
# mapping Roblox user ID -> {"Effect": "<ezVisualz preset name>"}.
USERNAME_CUSTOMIZATION_KEY = "Username Customization"
# The table grows with every player who picks a flair, so it's fetched at
# most this often rather than once per profile.
USERNAME_CUSTOMIZATION_TTL = 60
# Keyed by universe: a !dev_ command must never poison the live cache.
_username_customization_cache = {}
_username_customization_locks = {}

async def fetch_username_customizations():
    """The whole flair table, cached for USERNAME_CUSTOMIZATION_TTL seconds.

    On a failed refresh the previous table is kept, so a blip upstream only
    costs a card its flair instead of breaking it.
    """
    universe = current_universe()

    def fresh():
        entry = _username_customization_cache.get(universe)
        if entry and time.monotonic() - entry["at"] < USERNAME_CUSTOMIZATION_TTL:
            return entry["table"]
        return None

    table = fresh()
    if table is not None:
        return table
    async with _username_customization_locks.setdefault(universe, asyncio.Lock()):
        # Whoever held the lock may have just refreshed it.
        table = fresh()
        if table is not None:
            return table
        raw = await fetch_entry(USERNAME_CUSTOMIZATION_KEY, datastore="Main_Data", raw=True)
        # Decompressing and parsing it off the event loop, like the maps index.
        table = await asyncio.to_thread(decode_entry_value, raw) if raw else None
        if not isinstance(table, dict):
            stale = _username_customization_cache.get(universe)
            return stale["table"] if stale else {}
        _username_customization_cache[universe] = {"table": table, "at": time.monotonic()}
        return table

async def fetch_equipped_username_effect(user_id):
    """The preset name of the player's equipped username flair, or None."""
    record = (await fetch_username_customizations()).get(str(user_id))
    effect = record.get("Effect") if isinstance(record, dict) else None
    return effect if isinstance(effect, str) and effect.strip() else None

async def fetch_profile_background_map_id(user_id):
    """The map whose thumbnail backs this player's card, or None."""
    value = await fetch_entry(
        PROFILE_BACKGROUND_KEY.format(user_id), datastore=ROLES_DATASTORE
    )
    map_id = value.get("MapId") if isinstance(value, dict) else None
    return map_id if isinstance(map_id, int) else None

async def save_profile_background(user_id, map_id):
    """Point the player's card at a map. True when it was saved."""
    status = await update_entry_with_retry(
        PROFILE_BACKGROUND_KEY.format(user_id), ROLES_DATASTORE,
        lambda _stored: {"MapId": int(map_id)}, default={},
    )
    return status == "ok"

async def clear_profile_background(user_id):
    """Back to the chat-colour backdrop. True when it's gone."""
    return await delete_entry_resource(
        PROFILE_BACKGROUND_KEY.format(user_id), ROLES_DATASTORE
    )

async def fetch_profile_background_png(user_id):
    """The chosen map's thumbnail as PNG bytes, or None.

    None also covers a map that has since been deleted, made private or
    lost its thumbnail -- the card then falls back to the chat colour.
    """
    map_id = await fetch_profile_background_map_id(user_id)
    if map_id is None:
        return None
    entry = (await get_community_maps() or {}).get(map_id)
    if not entry or entry.get("Privacy") != "Public":
        return None
    url = await fetch_map_thumbnail(entry)
    return await download_bytes(url, "fetch_profile_background_png") if url else None

async def fetch_map_thumbnails(entries):
    """ThumbnailId image URLs keyed by map ID. One batched request.

    Maps without a ThumbnailId, or whose image isn't ready, are left out.
    """
    asset_to_map = {}
    for entry in entries:
        if entry.get("ThumbnailId"):
            asset_to_map.setdefault(entry["ThumbnailId"], []).append(entry.get("Id"))
    if not asset_to_map:
        return {}

    url = (
        "https://thumbnails.roblox.com/v1/assets"
        f"?assetIds={','.join(str(a) for a in asset_to_map)}"
        f"&size={MAP_THUMBNAIL_SIZE}&format=Png&isCircular=false"
    )
    data = await request_json(url, label="fetch_map_thumbnails")
    if not data:
        return {}

    thumbnails = {}
    for item in data.get("data", []):
        if item.get("state") == "Completed" and item.get("imageUrl"):
            for map_id in asset_to_map.get(item.get("targetId"), []):
                thumbnails[map_id] = item["imageUrl"]
        else:
            print(f"fetch_map_thumbnails: asset not ready: {item}")
    return thumbnails

async def fetch_map_thumbnail(entry):
    """The map's ThumbnailId image URL, or None when it has none."""
    return (await fetch_map_thumbnails([entry])).get(entry.get("Id"))

MENTION_PATTERN = re.compile(r"<@!?\d+>")

def truncate_name(name, limit=MAX_LEADERBOARD_NAME):
    """Shorten a display name so the value column stays aligned.

    A mention is left alone -- Discord renders it as a pill and sizes it
    itself, and cutting one up would leave raw markup on screen.
    """
    name = " ".join(str(name).split())
    if MENTION_PATTERN.fullmatch(name) or len(name) <= limit:
        return name
    # Never end on a lone backslash: escaping runs after this, and a trailing
    # one would escape the bold marker that follows and swallow it.
    return name[:limit - 1].rstrip("\\") + "…"

async def collect_leaderboard_rows(
    leaderboard, limit, *, value_formatter=format_time,
    name_limit=MAX_LEADERBOARD_NAME,
):
    """Resolve a leaderboard into plain row dicts, ready for either renderer.

    name_limit=None keeps names whole, for the image card, which fits them
    itself.
    """
    rows = []
    total = len(leaderboard)
    shown = leaderboard[:limit]
    # Every missing name in one batched request rather than one per row.
    names = await fetch_usernames([
        normalize_user_id(entry.get("UserId")) for entry in shown
        if isinstance(entry, dict) and not entry.get("Name")
    ])
    for pos, entry in enumerate(shown):
        if not isinstance(entry, dict):
            continue

        user_id = entry.get("UserId")
        name = entry.get("Name")
        if not name and user_id is not None:
            name = names.get(normalize_user_id(user_id))
        resolved = bool(name)
        if not name:
            # A failed username lookup shouldn't drop the whole row.
            name = f"User {user_id}" if user_id is not None else "Unknown"
        # Trimmed first, then escaped, so the limit counts visible characters
        # rather than the backslashes escaping adds.
        name = (truncate_name(name, name_limit) if name_limit
                else " ".join(str(name).split()))

        country = entry.get("Country")
        country = country.strip().upper()[:2] if isinstance(country, str) else ""

        value = entry.get("Value")
        rows.append({
            "pos": pos,
            "user_id": user_id,
            "name": name,
            # False for the "User 123" stand-in when the lookup failed.
            "name_resolved": resolved,
            "country": country,
            "value": value_formatter(value) if isinstance(value, (int, float)) else "--",
            "medal": resolve_medal(pos, total),
            "medal_tier": cup_medal_tier(pos + 1, total),
        })
    return rows

def render_leaderboard_table(
    rows, *, show_country=True, show_medals=False, value_name="Time"
):
    """Monospace table. Columns align because a code block is fixed width.

    Custom emoji do not render inside code blocks, so ranks are numbers and
    countries are their two letter codes.
    """
    name_w = min(max(len(r["name"]) for r in rows), MAX_NAME_WIDTH)
    name_w = max(name_w, len("PLAYER"))

    header = f"{'#':>2}  "
    if show_country:
        header += f"{'CC':<2}  "
    header += f"{'PLAYER':<{name_w}}  "
    if show_medals:
        header += "   "
    value_width = max(len(value_name), max(len(r["value"]) for r in rows))
    header += f"{value_name.upper():>{value_width}}"

    lines = [header, "-" * len(header)]
    for r in rows:
        name = r["name"]
        if len(name) > name_w:
            name = name[:name_w - 1] + "."
        line = f"{r['pos'] + 1:>2}  "
        if show_country:
            line += f"{r['country'] or '--':<2}  "
        line += f"{name:<{name_w}}  "
        if show_medals:
            # An emoji renders about two cells wide but counts as one
            # character, so pad it to three cells with a single space.
            medal = UNICODE_MEDALS.get(r["pos"], "")
            line += f"{medal} " if medal else "   "
        line += f"{r['value']:>{value_width}}"
        lines.append(line)

    return "```\n" + "\n".join(lines) + "\n```"

def emphasise_name(name):
    """Bold a plain name; leave a mention alone, since a pill is already loud."""
    return name if MENTION_PATTERN.fullmatch(name) else f"**{name}**"

def render_leaderboard_fields(
    rows, *, show_country=True, show_medals=True, value_name="Time"
):
    """Columns as side by side inline fields.

    Each field is its own column, so rows line up without a code block --
    which means custom emoji still render.
    """
    players, times = [], []
    for r in rows:
        parts = [format_position(r["pos"])]
        if show_country:
            flag = country_code_to_emoji(r["country"])
            if flag:
                parts.append(flag)
        parts.append(emphasise_name(r["name"]))
        players.append(" ".join(parts))

        medal = r["medal"] if show_medals else ""
        times.append(f"{medal} `{r['value']}`" if medal else f"`{r['value']}`")

    return [
        ("Player", "\n".join(players), True),
        (value_name, "\n".join(times), True),
    ]

def render_leaderboard_list(
    rows, *, show_country=True, show_medals=True, value_name="Time"
):
    """Proportional rows that keep the custom medal emoji and flag emoji."""
    lines = []
    for r in rows:
        parts = [format_position(r["pos"])]
        if show_country:
            flag = country_code_to_emoji(r["country"])
            if flag:
                parts.append(flag)
        parts.append(emphasise_name(r["name"]))

        medal = r["medal"] if show_medals else ""
        tail = f"{medal} `{r['value']}`" if medal else f"`{r['value']}`"
        lines.append(f"{' '.join(parts)} - {tail}")
    return "\n".join(lines)

# Keyed by universe: a !dev_ command must never poison the live cache.
_maps_cache = {}
# One refresh at a time per universe, so commands arriving together on an
# expired cache share a single download instead of each starting their own.
_maps_locks = {}

def index_community_maps(raw):
    """Decode the Ids entry and index it by Id. Runs in a worker thread:
    decompressing and parsing ~85k records would otherwise stall the bot."""
    entries = decode_entry_value(raw)
    if not isinstance(entries, list):
        return None
    by_id = {}
    for e in entries:
        if isinstance(e, dict) and e.get("Id") is not None:
            by_id[e["Id"]] = {k: e.get(k) for k in MAP_FIELDS}
    return by_id

async def get_community_maps():
    """Community maps indexed by Id, cached for MAPS_CACHE_TTL seconds.

    On a failed refresh the previous index is kept and returned, so a blip
    upstream doesn't take the command down.
    """
    universe = current_universe()
    entry = _maps_cache.get(universe)
    cached = entry["by_id"] if entry else None
    if cached and time.monotonic() - entry["at"] < MAPS_CACHE_TTL:
        return cached

    async with _maps_locks.setdefault(universe, asyncio.Lock()):
        # Whoever held the lock may have just refreshed it.
        now = time.monotonic()
        entry = _maps_cache.get(universe)
        cached = entry["by_id"] if entry else None
        if cached and now - entry["at"] < MAPS_CACHE_TTL:
            return cached

        raw = await fetch_entry("Ids", datastore="Community Maps", raw=True)
        by_id = await asyncio.to_thread(index_community_maps, raw) if raw else None
        if not by_id:
            return cached

        _maps_cache[universe] = {"by_id": by_id, "at": now}
        print(f"community maps indexed: {len(by_id)} entries (universe {universe})")
        return by_id

def badge_display_name(badge):
    return badge.get("displayName") or badge.get("name") or "Unnamed"

class MapsCardView(CardView):
    pass

PROFILE_CARD_FILENAME = "profile"

def profile_card_fields(entry, *, user_id, username, wins=None, avatar_png=None,
                        background_png=None):
    """render_profile_card's arguments, read out of a Main_Data entry."""
    data = entry.get("Data") if isinstance(entry, dict) else None
    data = data if isinstance(data, dict) else {}
    meta = entry.get("MetaData") if isinstance(entry, dict) else None
    meta = meta if isinstance(meta, dict) else {}
    stats = data.get("Stats") if isinstance(data.get("Stats"), dict) else {}

    def number(value):
        return value if isinstance(value, (int, float)) else 0

    def timestamp(value):
        return value if isinstance(value, (int, float)) and value > 0 else None

    # Medals are stored as the cup indexes they were won in, so the count is
    # the length. The card orders them diamond, gold, silver, bronze.
    medal_count = {
        tier: len(dig(data, "Medals", tier, default=[]) or [])
        for tier in MEDAL_TIERS
    }
    return dict(
        username=username,
        avatar_png=avatar_png,
        tag=dig(data, "Tags", "Equipped"),
        stars=number(data.get("Stars")),
        stars_all_time=number(stats.get("AllTimeStars")),
        medals=tuple(medal_count[t] for t in ("Diamond", "Gold", "Silver", "Bronze")),
        games_played=number(stats.get("GamesPlayed")),
        # Wins come from an ordered datastore, so they may be unavailable
        # even when the rest of the profile loaded.
        wins=wins,
        win_streak=number(stats.get("WinStreak")),
        flags_reached=number(stats.get("FlagsReached")),
        kills=number(stats.get("Kills")),
        deaths=number(stats.get("Deaths")),
        furthest_round=number(stats.get("FurthestRound")),
        login_streak=number(data.get("LoginStreak")),
        login_streak_best=number(stats.get("HighestLoginStreak")),
        user_id=user_id,
        joined=timestamp(meta.get("ProfileCreateTime")),
        last_seen=timestamp(data.get("LastLogin")),
        background_png=background_png,
    )

class ProfileView(CardView):
    """Components V2 profile card built from a Main_Data entry."""

    def __init__(self, entry, *, user_id, username, headshot=None, wins=None,
                 restriction=None, guild=None, parent=None,
                 timeout=MAP_VIEW_TIMEOUT):
        super().__init__(parent=parent, timeout=timeout)
        self.user_id = user_id
        self.username = username
        # The server the card was opened in.
        self.guild = guild

        data = entry.get("Data") if isinstance(entry, dict) else None
        data = data if isinstance(data, dict) else {}
        meta = entry.get("MetaData") if isinstance(entry, dict) else None
        meta = meta if isinstance(meta, dict) else {}

        tag = dig(data, "Tags", "Equipped")
        skin = dig(data, "Skins", "Equipped")
        subtitle = "  ·  ".join(p for p in (
            f"🏷️ {tag}" if tag else "",
            f"🎨 {skin}" if skin else "",
        ) if p)

        heading = f"## {username}"
        if subtitle:
            heading += f"\n-# {subtitle}"

        stars = format_number(data.get("Stars") or 0)
        all_time = format_number(dig(data, "Stats", "AllTimeStars", default=0))
        currency = f"⭐  **{stars}** Stars\n-# {all_time} earned all time"

        # Medals are stored as the cup indexes they were won in, so the count
        # is the length. /medals resolves those indexes back to cups.
        medal_counts = [
            (get_medal_emoji(i), len(dig(data, "Medals", tier, default=[]) or []))
            for i, tier in enumerate(MEDAL_TIERS)
        ]
        medals = "  ·  ".join(f"{emoji} **{count}**" for emoji, count in medal_counts)

        ban_notice = format_ban_notice(restriction)

        container = discord.ui.Container(accent_colour=PROFILE_COLOR)
        # A Section takes the height of its thumbnail, so the heading block
        # carries enough text to fill it -- otherwise the leftover space shows
        # as a gap above the buttons. Three text displays is the maximum.
        if headshot:
            children = [discord.ui.TextDisplay(heading)]
            # A Section allows three text displays, so the ban notice takes
            # the medals' slot and the medals move below it.
            if ban_notice:
                children.append(discord.ui.TextDisplay(ban_notice))
            children.append(discord.ui.TextDisplay(medals))
            container.add_item(discord.ui.Section(
                *children, accessory=discord.ui.Thumbnail(media=headshot)
            ))
        else:
            blocks = [heading]
            if ban_notice:
                blocks.append(ban_notice)
            blocks.append(medals)
            container.add_item(discord.ui.TextDisplay("\n\n".join(blocks)))

        # Buttons sit directly under the block above.
        container.add_item(self.profile_buttons())

        container.add_item(discord.ui.Separator())

        container.add_item(discord.ui.TextDisplay(currency))

        container.add_item(discord.ui.Separator(
            visible=False, spacing=discord.SeparatorSpacing.small
        ))

        stats = data.get("Stats") if isinstance(data.get("Stats"), dict) else {}
        streak = data.get("LoginStreak") or 0
        best_streak = stats.get("HighestLoginStreak") or 0
        # Wins come from an ordered datastore, so they may be unavailable
        # even when the rest of the profile loaded.
        win_streak = f"⚡  win streak **{format_number(stats.get('WinStreak') or 0)}**"
        if wins is not None:
            wins_line = f"👑  **{format_number(wins)}** wins  ·  {win_streak}"
        else:
            wins_line = win_streak

        lines = [
            f"🎮  **{format_number(stats.get('GamesPlayed') or 0)}** games played",
            wins_line,
            f"🏁  **{format_number(stats.get('FlagsReached') or 0)}** flags reached",
            f"⚔️  **{format_number(stats.get('Kills') or 0)}** kills"
            f"  ·  ☠️  **{format_number(stats.get('Deaths') or 0)}** deaths",
            f"🏔️  furthest round **{format_number(stats.get('FurthestRound') or 0)}**",
            f"🔥  **{streak}** day login streak  ·  best **{best_streak}**",
        ]
        container.add_item(discord.ui.TextDisplay("\n".join(lines)))

        container.add_item(discord.ui.Separator(
            visible=False, spacing=discord.SeparatorSpacing.small
        ))

        footer = [f"ID {user_id}"]
        created = meta.get("ProfileCreateTime")
        if isinstance(created, (int, float)):
            footer.append(f"joined <t:{int(created)}:D>")
        last_login = data.get("LastLogin")
        if isinstance(last_login, (int, float)):
            footer.append(f"last seen <t:{int(last_login)}:R>")
        container.add_item(discord.ui.TextDisplay("-# " + "  ·  ".join(footer)))

        self.add_item(container)

    def profile_buttons(self):
        """Maps / Achievements / Medals, plus Back when nested."""
        row = discord.ui.ActionRow()
        maps_button = discord.ui.Button(
            label="Maps",
            style=discord.ButtonStyle.secondary,
            emoji="🗺️",
        )
        maps_button.callback = self.show_created_maps
        row.add_item(maps_button)

        # Badges and map achievements share one card, so one button.
        achievements_button = discord.ui.Button(
            label="Achievements",
            style=discord.ButtonStyle.secondary,
            emoji="💎",
        )
        achievements_button.callback = self.show_achievements
        row.add_item(achievements_button)

        medals_button = discord.ui.Button(
            label="Medals",
            style=discord.ButtonStyle.secondary,
            emoji="🏅",
        )
        medals_button.callback = self.show_medals
        row.add_item(medals_button)

        # When this profile was opened from another card, offer the way back
        # alongside its own actions rather than on a separate row.
        back = self.make_back_button()
        if back is not None:
            row.add_item(back)
        return row

    @keeps_context
    async def show_achievements(self, interaction):
        # thinking=True would post a new message and
        # edit_original_response would then edit that, not the card.
        await interaction.response.defer()

        view, error = await build_achievements_card(self.user_id, self.username, parent=self)
        if view is None:
            await interaction.followup.send(error, ephemeral=True)
            return

        view.message = interaction.message
        await show_card(interaction, view)

    @keeps_context
    async def show_medals(self, interaction):
        # thinking=True would post a new message and
        # edit_original_response would then edit that, not the card.
        await interaction.response.defer()

        view = await build_medals_view(self.user_id, self.username, parent=self)
        if view is None:
            await interaction.followup.send(
                f"**{self.username}** hasn't earned any daily cup medals.",
                ephemeral=True,
            )
            return

        view.message = interaction.message
        await show_card(interaction, view)

    @keeps_context
    async def show_created_maps(self, interaction):
        # thinking=True would post a new message and
        # edit_original_response would then edit that, not the card.
        await interaction.response.defer()

        include_hidden = shows_hidden_maps(interaction.channel)
        view = await build_created_maps_view(
            self.user_id, self.username, parent=self,
            include_hidden=include_hidden,
        )
        if view is None:
            await interaction.followup.send(
                no_maps_message(self.username, include_hidden), ephemeral=True
            )
            return

        view.message = interaction.message
        await show_card(interaction, view)

class ProfileCardView(ProfileView):
    """The profile as a rendered image, with the same buttons under it.

    /profile's card; ProfileView is the fallback without Pillow. The stats
    live in the picture (card_render.render_profile_card); the buttons stay
    real components, and their callbacks are ProfileView's.
    """

    def __init__(self, card_image, *, user_id, username, extension="png",
                 restriction=None, guild=None, parent=None, note=None,
                 timeout=MAP_VIEW_TIMEOUT):
        # Skip ProfileView's text layout; only its callbacks are wanted.
        CardView.__init__(self, parent=parent, timeout=timeout)
        self.user_id = user_id
        self.username = username
        self.card_image = card_image
        # png, or webp when the username effect plays.
        self.filename = f"{PROFILE_CARD_FILENAME}.{extension}"
        # The server the card was opened in.
        self.guild = guild

        # A ban isn't part of the design, so it rides above the picture.
        ban_notice = format_ban_notice(restriction)
        if ban_notice:
            self.add_item(discord.ui.TextDisplay(ban_notice))

        gallery = discord.ui.MediaGallery()
        gallery.add_item(
            media=f"attachment://{self.filename}",
            description=f"{username}'s profile",
        )
        self.add_item(gallery)
        if note:
            self.add_item(discord.ui.TextDisplay(note))

        self.add_item(self.profile_buttons())

    def card_files(self):
        return [discord.File(io.BytesIO(self.card_image), filename=self.filename)]

async def home_achievement_roles():
    """The home server's achievement roles, as (role, rule) pairs: one per
    rule whose role still exists."""
    home = bot.get_guild(HOME_GUILD.id) if HOME_GUILD is not None else None
    if home is None:
        return []
    pairs = []
    for rule in visible_achievement_rules(await fetch_role_rules(home.id)):
        role_id = rule_role_id(rule)
        role = home.get_role(role_id) if role_id is not None else None
        if role is not None and role_id not in SYNC_CATEGORY_ROLE_IDS:
            pairs.append((role, rule))
    return pairs

async def map_achievement_items(user_id):
    """The home server's map achievements as badge card items: one per
    role whose rule is completing a map, earned when the player is on that
    map's leaderboard (the check /sync grants the role from).

    Badge rules are left out: the badge itself is already on the card.
    """
    wanted, seen = [], set()
    for role, rule in await home_achievement_roles():
        if rule["type"] != "map" or role.id in seen:
            continue
        try:
            map_id = int(rule.get("value"))
        except (TypeError, ValueError):
            continue
        seen.add(role.id)
        wanted.append((role.name, map_id))
    if not wanted:
        return []

    cache = {}
    maps_by_id, *finishers = await asyncio.gather(
        get_community_maps(),
        *(map_finishers(map_id, cache) for _, map_id in wanted),
    )
    return [
        {"kind": "map", "key": map_id, "entry": (maps_by_id or {}).get(map_id),
         "name": name, "earned": user_id in done, "circle": False}
        for (name, map_id), done in zip(wanted, finishers)
    ]

async def badge_card_items(user_id):
    """Every game badge (round), then the map achievements (square), each
    marked earned or not, with a colour for its placeholder art. None without the game's
    badge list."""
    badges = await fetch_universe_badges()
    if not badges:
        return None
    owned_ids, maps = await asyncio.gather(
        fetch_owned_badge_ids(user_id, [b["id"] for b in badges]),
        map_achievement_items(user_id),
    )
    items = [
        {"kind": "badge", "key": badge["id"], "name": badge_display_name(badge),
         "earned": badge["id"] in owned_ids, "circle": True}
        for badge in badges
    ] + maps
    # Earned first, locked after; each keeps its order within its group.
    items.sort(key=lambda item: not item["earned"])
    colors = card_render.BADGE_COLORS
    for index, item in enumerate(items):
        item["color"] = colors[index % len(colors)]
    return items

async def load_badge_card_icons(items):
    """Download the art for the items that don't have it yet: badge icons
    and map thumbnails, a page (24) at a time. Missing art stays None and
    the card draws a placeholder."""
    todo = [item for item in items if "icon_png" not in item]
    if not todo:
        return
    badge_ids = [item["key"] for item in todo if item["kind"] == "badge"]
    entries = [item["entry"] for item in todo if item["kind"] == "map" and item.get("entry")]
    badge_urls, map_urls = await asyncio.gather(
        fetch_badge_icons(badge_ids),
        fetch_map_thumbnails(entries) if entries else asyncio.sleep(0, {}),
    )
    urls = [(badge_urls if item["kind"] == "badge" else map_urls).get(item["key"])
            for item in todo]
    images = await asyncio.gather(*(
        download_bytes(url, f"badge_card_icon({item['key']})") if url else asyncio.sleep(0)
        for item, url in zip(todo, urls)
    ))
    for item, image in zip(todo, images):
        item["icon_png"] = image

class BadgesImageCardView(CardView):
    """Badges and map achievements as one rendered grid, a page at a time.

    What /achievements and the profile's Achievements button open. Earned
    items come first, so the locked ones fill the last pages.
    """

    def __init__(self, items, *, username, avatar_png=None, background_png=None,
                 effect=None, parent=None, timeout=MAP_VIEW_TIMEOUT):
        super().__init__(parent=parent, timeout=timeout)
        self.items = items
        self.username = username
        self.avatar_png = avatar_png
        # The profile's chosen map, so the card shares its background.
        self.background_png = background_png
        # The player's username effect plays on the name, as on the profile
        # card, which makes every page an animated WebP.
        self.effect = effect
        self.filename = f"badges.{'webp' if effect else 'png'}"
        self.page = 0
        self.card_image = None
        self._render_lock = asyncio.Lock()

    @property
    def page_count(self):
        return max(1, -(-len(self.items) // card_render.BADGES_PER_PAGE))

    async def refresh(self):
        """Fetch the page's art, draw the page, and lay out the message."""
        async with self._render_lock:
            self.page = max(0, min(self.page, self.page_count - 1))
            per_page = card_render.BADGES_PER_PAGE
            page_items = self.items[self.page * per_page:(self.page + 1) * per_page]
            await load_badge_card_icons(page_items)
            fields = dict(
                username=self.username, avatar_png=self.avatar_png,
                background_png=self.background_png, items=[dict(item) for item in page_items],
                unlocked=sum(1 for item in self.items if item["earned"]),
                total=len(self.items), page=self.page + 1, pages=self.page_count,
            )
            if self.effect:
                self.card_image = await asyncio.to_thread(
                    card_render.render_badges_card_animated, self.effect, **fields)
            else:
                self.card_image = await asyncio.to_thread(
                    card_render.render_badges_card, **fields)
            self.lay_out()

    def lay_out(self):
        self.clear_items()
        gallery = discord.ui.MediaGallery()
        gallery.add_item(
            media=f"attachment://{self.filename}",
            description=f"{self.username}'s badges and achievements",
        )
        self.add_item(gallery)

        note = dev_universe_note()
        if note:
            self.add_item(discord.ui.TextDisplay(note))

        row = discord.ui.ActionRow()
        previous = discord.ui.Button(
            label="Previous", style=discord.ButtonStyle.secondary, emoji="◀️",
            disabled=self.page == 0,
        )
        previous.callback = self.previous_page
        row.add_item(previous)
        following = discord.ui.Button(
            label="Next", style=discord.ButtonStyle.secondary, emoji="▶️",
            disabled=self.page >= self.page_count - 1,
        )
        following.callback = self.next_page
        row.add_item(following)
        back = self.make_back_button()
        if back is not None:
            row.add_item(back)
        self.add_item(row)

    def card_files(self):
        return [discord.File(io.BytesIO(self.card_image), filename=self.filename)]

    async def show(self, interaction):
        # A render plus up to 24 downloads outlasts the 3s to answer.
        await interaction.response.defer()
        await self.refresh()
        await show_card(interaction, self)

    @keeps_context
    async def previous_page(self, interaction):
        self.page -= 1
        await self.show(interaction)

    @keeps_context
    async def next_page(self, interaction):
        self.page += 1
        await self.show(interaction)

async def build_badges_image_view(user_id, username, parent=None, *, effect_name=None):
    """The badges and achievements card, first page drawn, or None
    without the game's badge list. Their equipped username effect plays on
    the name; effect_name forces one, for previews."""
    items, avatar_png, background_png, equipped = await asyncio.gather(
        badge_card_items(user_id), fetch_avatar_png(user_id),
        fetch_profile_background_png(user_id), fetch_equipped_username_effect(user_id),
    )
    if items is None:
        return None
    effect = username_effects.resolve_effect(effect_name or equipped)
    view = BadgesImageCardView(items, username=username, avatar_png=avatar_png,
                               background_png=background_png, effect=effect,
                               parent=parent)
    await view.refresh()
    return view

async def build_achievements_card(user_id, username, parent=None):
    """build_badges_image_view for a command or button: (view, None), or
    (None, what to tell the user)."""
    if card_render is None:
        return None, "Image cards need Pillow — run `!restart` to install it."
    view = await build_badges_image_view(user_id, username, parent=parent)
    if view is None:
        return None, "Couldn't fetch the game's badge list."
    return view, None

def search_public_maps(maps_by_id, query, limit=50):
    """Public maps whose name matches, best match first.

    Only Privacy == "Public" qualifies, which leaves out both Private and
    Unlisted maps.
    """
    needle = query.strip().lower()
    if not needle:
        return []

    scored = []
    for entry in maps_by_id.values():
        if entry.get("Privacy") != "Public":
            continue
        name = (entry.get("Name") or "").lower()
        if name == needle:
            rank = 0
        elif name.startswith(needle):
            rank = 1
        elif needle in name:
            rank = 2
        else:
            continue
        scored.append((rank, -(entry.get("Plays") or 0), entry))

    # key= avoids falling through to comparing the dicts on a tie.
    scored.sort(key=lambda item: (item[0], item[1]))
    return [entry for _, _, entry in scored[:limit]]

PRIVACY_BADGES = {"Public": "🌐", "Private": "🔒", "Unlisted": "🔗"}

class MapListView(CardView):
    """A paginated list of maps, shared by search results and a player's maps."""

    def __init__(self, entries, *, title, subtitle, creators=None, parent=None):
        super().__init__(parent=parent)
        self.entries = entries
        self.title = title
        self.subtitle = subtitle
        self.creators = creators or {}
        self.page = 0
        self.render()

    @property
    def page_count(self):
        return max(1, -(-len(self.entries) // MAPS_PER_PAGE))

    def describe(self, entry):
        name = entry.get("Name") or "Unnamed Map"
        star = " 🌟" if entry.get("Featured") else ""
        creator_id = entry.get("Creator")
        creator = self.creators.get(creator_id)
        by = f"  ·  👤 {creator}" if creator else (
            f"  ·  👤 User {creator_id}" if creator_id else "")
        # Only the staff map lists ever contain non-public maps.
        privacy = entry.get("Privacy")
        if privacy and privacy != "Public":
            star += f" {PRIVACY_BADGES.get(privacy, '')} *{privacy}*"
        return (
            f"`#{entry.get('Id')}` **{name}**{star}\n"
            f"-# ▶️ {format_number(entry.get('Plays') or 0)} plays"
            f"  ·  ⭐ {format_number(entry.get('Favorites') or 0)}{by}"
        )

    def render(self):
        self.clear_items()
        container = discord.ui.Container(accent_colour=MAP_COLOR)

        heading = f"## {self.title}\n-# {self.subtitle}"
        if self.page_count > 1:
            heading += f" · page {self.page + 1}/{self.page_count}"
        container.add_item(discord.ui.TextDisplay(heading))
        container.add_item(discord.ui.Separator())

        start = self.page * MAPS_PER_PAGE
        page_entries = self.entries[start:start + MAPS_PER_PAGE]
        container.add_item(discord.ui.TextDisplay(
            "\n".join(self.describe(entry) for entry in page_entries)
        ))

        note = dev_universe_note()
        if note:
            container.add_item(discord.ui.TextDisplay(note))

        row = discord.ui.ActionRow()
        if self.page_count > 1:
            previous = discord.ui.Button(
                label="Previous", style=discord.ButtonStyle.secondary, emoji="◀️",
                disabled=self.page == 0,
            )
            previous.callback = self.previous_page
            row.add_item(previous)

            following = discord.ui.Button(
                label="Next", style=discord.ButtonStyle.secondary, emoji="▶️",
                disabled=self.page >= self.page_count - 1,
            )
            following.callback = self.next_page
            row.add_item(following)

        back = self.make_back_button()
        if back is not None:
            row.add_item(back)
        if row.children:
            container.add_item(row)

        self.add_item(container)

    async def show_page(self, interaction, page):
        self.page = max(0, min(page, self.page_count - 1))
        self.render()
        await interaction.response.edit_message(view=self)

    @keeps_context
    async def previous_page(self, interaction):
        await self.show_page(interaction, self.page - 1)

    @keeps_context
    async def next_page(self, interaction):
        await self.show_page(interaction, self.page + 1)

class MedalListView(CardView):
    """A paginated history of the daily cups a player medalled in."""

    def __init__(self, medals, *, username, parent=None):
        super().__init__(parent=parent)
        self.medals = medals
        self.username = username
        self.page = 0
        self.render()

    @property
    def page_count(self):
        return max(1, -(-len(self.medals) // MEDALS_PER_PAGE))

    def summary(self):
        """The per-tier tally, in the same order as the profile card."""
        counts = {}
        for medal in self.medals:
            counts[medal["tier"]] = counts.get(medal["tier"], 0) + 1
        return "  ·  ".join(
            f"{get_medal_emoji(tier)} **{counts[tier]}**"
            for tier in range(len(MEDAL_TIERS)) if counts.get(tier)
        )

    def describe(self, medal):
        when = f"{medal['date']:%d/%m/%Y}" if medal["date"] else "unknown date"
        map_id = medal["map_id"]
        tail = f" `#{map_id}`" if map_id is not None else ""
        return (
            f"{get_medal_emoji(medal['tier'])} Cup #{medal['index']} - {when}"
            f"  ·  **{medal['map_name']}**{tail}"
        )

    def render(self):
        self.clear_items()
        container = discord.ui.Container(accent_colour=DAILY_CUP_COLOR)

        heading = f"## 🏅 {self.username}\n-# {self.summary()}"
        if self.page_count > 1:
            heading += f" · page {self.page + 1}/{self.page_count}"
        container.add_item(discord.ui.TextDisplay(heading))
        container.add_item(discord.ui.Separator())

        start = self.page * MEDALS_PER_PAGE
        page_medals = self.medals[start:start + MEDALS_PER_PAGE]
        container.add_item(discord.ui.TextDisplay(
            "\n".join(self.describe(medal) for medal in page_medals)
        ))

        note = dev_universe_note()
        if note:
            container.add_item(discord.ui.TextDisplay(note))

        row = discord.ui.ActionRow()
        if self.page_count > 1:
            previous = discord.ui.Button(
                label="Previous", style=discord.ButtonStyle.secondary, emoji="◀️",
                disabled=self.page == 0,
            )
            previous.callback = self.previous_page
            row.add_item(previous)

            following = discord.ui.Button(
                label="Next", style=discord.ButtonStyle.secondary, emoji="▶️",
                disabled=self.page >= self.page_count - 1,
            )
            following.callback = self.next_page
            row.add_item(following)

        back = self.make_back_button()
        if back is not None:
            row.add_item(back)
        if row.children:
            container.add_item(row)

        self.add_item(container)

    async def show_page(self, interaction, page):
        self.page = max(0, min(page, self.page_count - 1))
        self.render()
        await interaction.response.edit_message(view=self)

    @keeps_context
    async def previous_page(self, interaction):
        await self.show_page(interaction, self.page - 1)

    @keeps_context
    async def next_page(self, interaction):
        await self.show_page(interaction, self.page + 1)

async def fetch_medal_history(user_id):
    """A player's medals, newest cup first, as dicts of index, tier, date,
    map_id, map_name and entry (the map's community entry, or None). An
    empty list when they have none.

    Medals are stored as the cup indexes they were won in, so the map and the
    date are resolved back out of the rotation rather than read from the entry.
    """
    entry = await fetch_entry(str(user_id), datastore="Main_Data")
    data = entry.get("Data") if isinstance(entry, dict) else None
    data = data if isinstance(data, dict) else {}

    earned = []
    for tier, name in enumerate(MEDAL_TIERS):
        for stored in dig(data, "Medals", name, default=[]) or []:
            index = coerce_cup_index(stored)
            if index is not None:
                earned.append((index, tier))
    if not earned:
        return []

    todays_map = await fetch_entry("TodaysMap") or {}
    current_index, _ = await resolve_current_cup(todays_map)
    resolve_map, maps_by_id = await asyncio.gather(
        cup_map_rotation(todays_map), get_community_maps()
    )
    maps_by_id = maps_by_id or {}

    # Newest cup first, and the better medal first if a cup ever yields two.
    earned.sort(key=lambda item: (-item[0], item[1]))
    medals = []
    for index, tier in earned:
        map_id = resolve_map(index)
        medals.append({
            "index": index,
            "tier": tier,
            "date": cup_date_for_index(index, current_index),
            "map_id": map_id,
            "map_name": (maps_by_id.get(map_id) or {}).get("Name") or "Unknown Map",
            "entry": maps_by_id.get(map_id),
        })
    return medals

async def build_medals_view(user_id, username, parent=None):
    """The medals image card, or the text list without Pillow (None when
    they have no medals)."""
    if card_render is not None:
        return await build_medals_image_view(user_id, username, parent=parent)
    return await build_medals_text_view(user_id, username, parent=parent)

async def build_medals_text_view(user_id, username, parent=None):
    """A player's medal history, newest cup first, or None when they have none."""
    medals = await fetch_medal_history(user_id)
    if not medals:
        return None
    return MedalListView(medals, username=username, parent=parent)

class PolaroidGridView(CardView):
    """A rendered grid of map polaroids, ten a page: the medals and maps
    image cards. Each item carries map_id and entry (the map's community
    entry, or None); thumbnails are fetched a page at a time and kept for
    the view's life. Subclasses say how a page is drawn (render_page)."""

    # Attachment name, before the extension.
    stem = "grid"

    def __init__(self, items, *, description, effect=None, parent=None,
                 timeout=MAP_VIEW_TIMEOUT):
        super().__init__(parent=parent, timeout=timeout)
        self.items = items
        self.description = description
        # A username effect playing on the name makes every page an animated WebP.
        self.effect = effect
        self.filename = f"{self.stem}.{'webp' if effect else 'png'}"
        self.page = 0
        self.card_image = None
        self._thumbnails = {}
        self._render_lock = asyncio.Lock()

    @property
    def page_count(self):
        return max(1, -(-len(self.items) // card_render.CUPS_PER_PAGE))

    def thumbnail(self, item):
        return self._thumbnails.get(item["map_id"])

    async def load_thumbnails(self, items):
        """Download the thumbnails of the page's maps not fetched yet."""
        entries, seen = [], set()
        for item in items:
            map_id = item["map_id"]
            if item["entry"] and map_id not in self._thumbnails and map_id not in seen:
                seen.add(map_id)
                entries.append(item["entry"])
        if not entries:
            return
        urls = await fetch_map_thumbnails(entries)
        ids = [entry.get("Id") for entry in entries]
        images = await asyncio.gather(*(
            download_bytes(urls[map_id], f"{self.stem}_card_thumbnail({map_id})")
            if urls.get(map_id) else asyncio.sleep(0)
            for map_id in ids
        ))
        self._thumbnails.update(zip(ids, images))

    def render_page(self, page_items):
        """The page's card as image bytes. Runs in a thread."""
        raise NotImplementedError

    async def refresh(self):
        """Fetch the page's thumbnails, draw the page, lay out the message."""
        async with self._render_lock:
            self.page = max(0, min(self.page, self.page_count - 1))
            per_page = card_render.CUPS_PER_PAGE
            page_items = self.items[self.page * per_page:(self.page + 1) * per_page]
            await self.load_thumbnails(page_items)
            self.card_image = await asyncio.to_thread(self.render_page, page_items)
            self.lay_out()

    def lay_out(self):
        self.clear_items()
        gallery = discord.ui.MediaGallery()
        gallery.add_item(media=f"attachment://{self.filename}", description=self.description)
        self.add_item(gallery)

        note = dev_universe_note()
        if note:
            self.add_item(discord.ui.TextDisplay(note))

        row = discord.ui.ActionRow()
        if self.page_count > 1:
            previous = discord.ui.Button(
                label="Previous", style=discord.ButtonStyle.secondary, emoji="◀️",
                disabled=self.page == 0,
            )
            previous.callback = self.previous_page
            row.add_item(previous)
            following = discord.ui.Button(
                label="Next", style=discord.ButtonStyle.secondary, emoji="▶️",
                disabled=self.page >= self.page_count - 1,
            )
            following.callback = self.next_page
            row.add_item(following)
        back = self.make_back_button()
        if back is not None:
            row.add_item(back)
        if row.children:
            self.add_item(row)

    def card_files(self):
        return [discord.File(io.BytesIO(self.card_image), filename=self.filename)]

    async def show(self, interaction):
        # A render plus up to ten downloads outlasts the 3s to answer.
        await interaction.response.defer()
        await self.refresh()
        await show_card(interaction, self)

    @keeps_context
    async def previous_page(self, interaction):
        self.page -= 1
        await self.show(interaction)

    @keeps_context
    async def next_page(self, interaction):
        self.page += 1
        await self.show(interaction)

class MedalsImageCardView(PolaroidGridView):
    """A player's Daily Cup medals as rendered polaroids, ten cups a page.

    /medals' card; MedalListView is the fallback without Pillow.
    """

    stem = "medals"

    def __init__(self, medals, *, username, avatar_png=None, background_png=None,
                 effect=None, parent=None, timeout=MAP_VIEW_TIMEOUT):
        super().__init__(medals, description=f"{username}'s Daily Cup medals",
                         effect=effect, parent=parent, timeout=timeout)
        self.username = username
        self.avatar_png = avatar_png
        # The profile's chosen map, so the card shares its background.
        self.background_png = background_png
        self.counts = [0] * len(MEDAL_TIERS)
        for medal in medals:
            self.counts[medal["tier"]] += 1

    def render_page(self, page_items):
        fields = dict(
            username=self.username, avatar_png=self.avatar_png,
            background_png=self.background_png, counts=tuple(self.counts),
            page=self.page + 1, pages=self.page_count,
            cups=[{
                "cup": medal["index"],
                "date": f"{medal['date']:%d/%m/%Y}" if medal["date"] else "unknown date",
                "name": medal["map_name"],
                "tier": medal["tier"],
                "thumbnail_png": self.thumbnail(medal),
            } for medal in page_items],
        )
        if self.effect:
            return card_render.render_medals_card_animated(self.effect, **fields)
        return card_render.render_medals_card(**fields)

async def build_medals_image_view(user_id, username, parent=None, *, effect_name=None):
    """The image version of build_medals_view, first page drawn. A player
    without medals gets the card's empty state. Their equipped username
    effect plays on the name; effect_name forces one, for previews."""
    medals, avatar_png, background_png, equipped = await asyncio.gather(
        fetch_medal_history(user_id), fetch_avatar_png(user_id),
        fetch_profile_background_png(user_id), fetch_equipped_username_effect(user_id),
    )
    effect = username_effects.resolve_effect(effect_name or equipped)
    view = MedalsImageCardView(medals, username=username, avatar_png=avatar_png,
                               background_png=background_png, effect=effect, parent=parent)
    await view.refresh()
    return view

class MapsImageCardView(PolaroidGridView):
    """Maps as rendered polaroids, ten a page: a player's maps (/maps) or a
    name search (/map), with a label top right naming which.

    MapListView is the fallback without Pillow.
    """

    stem = "maps"

    def __init__(self, entries, *, title, label, subtitle, description, search=False,
                 avatar_png=None, background_png=None, effect=None, parent=None,
                 timeout=MAP_VIEW_TIMEOUT):
        items = [{"map_id": entry.get("Id"), "entry": entry} for entry in entries]
        super().__init__(items, description=description, effect=effect, parent=parent,
                         timeout=timeout)
        self.title = title
        self.label = label
        self.subtitle = subtitle
        self.search = search
        self.avatar_png = avatar_png
        self.background_png = background_png

    def render_page(self, page_items):
        fields = dict(
            title=self.title, label=self.label, subtitle=self.subtitle,
            search=self.search, avatar_png=self.avatar_png,
            background_png=self.background_png, page=self.page + 1, pages=self.page_count,
            maps=[{
                "id": item["map_id"],
                "name": item["entry"].get("Name") or "Unnamed Map",
                "plays": item["entry"].get("Plays") or 0,
                "privacy": item["entry"].get("Privacy"),
                "thumbnail_png": self.thumbnail(item),
            } for item in page_items],
        )
        if self.effect:
            return card_render.render_maps_card_animated(self.effect, **fields)
        return card_render.render_maps_card(**fields)

async def build_created_maps_image_view(user_id, username, parent=None, include_hidden=False,
                                        *, effect_name=None):
    """The image version of build_created_maps_view, first page drawn, or
    None when they have no maps (or the map list is down). Their profile's
    background and username effect, as on the medals card."""
    (maps_by_id, avatar_png, background_png, equipped) = await asyncio.gather(
        get_community_maps(), fetch_avatar_png(user_id),
        fetch_profile_background_png(user_id), fetch_equipped_username_effect(user_id),
    )
    listed = created_maps(maps_by_id, user_id, include_hidden)
    if listed is None:
        return None
    owned, subtitle = listed
    view = MapsImageCardView(
        owned, title=username, label="Created maps", subtitle=subtitle,
        description=f"Maps by {username}", avatar_png=avatar_png,
        background_png=background_png,
        effect=username_effects.resolve_effect(effect_name or equipped), parent=parent,
    )
    await view.refresh()
    return view

async def build_map_search_image_view(query, matches, parent=None):
    """The image version of build_map_search_view, first page drawn."""
    count = len(matches)
    view = MapsImageCardView(
        matches, title=query, label="Map search", search=True,
        subtitle=f"{count} result{'s' if count != 1 else ''} · /map <id> opens one",
        description=f"Maps matching {query}", parent=parent,
    )
    await view.refresh()
    return view

class LinkedListView(CardView):
    """Every Discord account linked to a Roblox one, paged."""

    def __init__(self, links, *, parent=None):
        super().__init__(parent=parent)
        self.links = links
        self.page = 0
        self.render()

    @property
    def page_count(self):
        return max(1, -(-len(self.links) // LINKED_PER_PAGE))

    def describe(self, position, link):
        # A raw mention renders whether or not the account is cached, or even
        # still in the server, so there is nothing to resolve here.
        name = link["name"] or "unknown"
        tail = "  ·  not in this server" if link["absent"] else ""
        return (
            f"`{position:>3}.` <@{link['account_id']}> → **{name}**\n"
            f"-# Discord `{link['account_id']}`  ·  "
            f"Roblox `{link['roblox_id']}`{tail}"
        )

    def render(self):
        self.clear_items()
        container = discord.ui.Container(accent_colour=PROFILE_COLOR)

        heading = (
            f"## 🔗 Linked accounts\n"
            f"-# {len(self.links)} link{'s' if len(self.links) != 1 else ''}"
        )
        if self.page_count > 1:
            heading += f" · page {self.page + 1}/{self.page_count}"
        container.add_item(discord.ui.TextDisplay(heading))
        container.add_item(discord.ui.Separator())

        start = self.page * LINKED_PER_PAGE
        page_links = self.links[start:start + LINKED_PER_PAGE]
        container.add_item(discord.ui.TextDisplay("\n".join(
            self.describe(start + offset + 1, link)
            for offset, link in enumerate(page_links)
        )))

        note = dev_universe_note()
        if note:
            container.add_item(discord.ui.TextDisplay(note))

        row = discord.ui.ActionRow()
        if self.page_count > 1:
            previous = discord.ui.Button(
                label="Previous", style=discord.ButtonStyle.secondary, emoji="◀️",
                disabled=self.page == 0,
            )
            previous.callback = self.previous_page
            row.add_item(previous)

            following = discord.ui.Button(
                label="Next", style=discord.ButtonStyle.secondary, emoji="▶️",
                disabled=self.page >= self.page_count - 1,
            )
            following.callback = self.next_page
            row.add_item(following)

        back = self.make_back_button()
        if back is not None:
            row.add_item(back)
        if row.children:
            container.add_item(row)

        self.add_item(container)

    async def show_page(self, interaction, page):
        self.page = max(0, min(page, self.page_count - 1))
        self.render()
        await interaction.response.edit_message(view=self)

    @keeps_context
    async def previous_page(self, interaction):
        await self.show_page(interaction, self.page - 1)

    @keeps_context
    async def next_page(self, interaction):
        await self.show_page(interaction, self.page + 1)

async def build_linked_view(guild, parent=None):
    """Resolve the whole link table into a card, or None when it's empty."""
    linked = await fetch_entry("Linked", datastore=ACCOUNT_LINK_DATASTORE)
    if not isinstance(linked, dict):
        return None

    pairs = []
    for account_id, roblox_id in linked.items():
        try:
            pairs.append((int(account_id), int(roblox_id)))
        except (TypeError, ValueError):
            # A damaged row shouldn't cost the whole listing.
            print(f"linked: skipping {account_id!r} -> {roblox_id!r}")
    if not pairs:
        return None

    names = await fetch_usernames([roblox_id for _, roblox_id in pairs])
    # Only claim someone is absent when the member list is actually complete.
    # Without the members intent the cache holds almost nobody, and every row
    # would be labelled absent whether or not it is.
    members_known = bool(guild is not None and guild.chunked)

    links = []
    for account_id, roblox_id in pairs:
        links.append({
            "account_id": account_id,
            "roblox_id": roblox_id,
            "name": names.get(roblox_id),
            "absent": members_known and guild.get_member(account_id) is None,
        })

    # Named accounts first, alphabetically; unresolved Roblox IDs last.
    links.sort(key=lambda link: (link["name"] is None,
                                 (link["name"] or "").lower()))
    return LinkedListView(links, parent=parent)

async def build_map_search_view(query, matches, parent=None):
    """The search results as the maps image grid, or a text pick-list
    without Pillow."""
    if card_render is not None:
        return await build_map_search_image_view(query, matches, parent=parent)
    return await build_map_search_text_view(query, matches, parent=parent)

async def build_map_search_text_view(query, matches, parent=None):
    """A pick-list of maps matching a name search."""
    creators = await fetch_usernames([m.get("Creator") for m in matches])
    return MapListView(
        matches,
        title=f"🔎 Maps matching “{query}”",
        subtitle=(f"{len(matches)} result{'s' if len(matches) != 1 else ''}"
                  f" · use `/map <id>` to open one"),
        creators=creators,
        parent=parent,
    )

# Staff channels where a player's map list also shows their Private and
# Unlisted maps. Who can read the channel is the access control.
ALL_MAPS_CHANNEL_IDS = {1257828475231010817, 1465654101248311419}

def shows_hidden_maps(channel):
    """True in a staff channel, or a thread inside one."""
    if channel is None:
        return False
    return (channel.id in ALL_MAPS_CHANNEL_IDS
            or getattr(channel, "parent_id", None) in ALL_MAPS_CHANNEL_IDS)

def no_maps_message(username, include_hidden):
    return f"**{username}** has no {'' if include_hidden else 'public '}maps..."

def created_maps(maps_by_id, user_id, include_hidden=False):
    """A player's community maps, most played first, and the subtitle
    counting them; None when they have none or the map list is down.

    include_hidden adds their Private and Unlisted maps to the public ones.
    """
    if not maps_by_id:
        return None
    owned = [
        m for m in maps_by_id.values()
        if m.get("Creator") == user_id
        and (include_hidden or m.get("Privacy") == "Public")
    ]
    if not owned:
        return None
    owned.sort(key=lambda m: m.get("Plays") or 0, reverse=True)

    if include_hidden:
        public = sum(1 for m in owned if m.get("Privacy") == "Public")
        subtitle = (f"{len(owned)} map{'s' if len(owned) != 1 else ''}"
                    f" · {public} public, {len(owned) - public} hidden")
    else:
        subtitle = f"{len(owned)} public map{'s' if len(owned) != 1 else ''}"
    return owned, subtitle

async def build_created_maps_view(user_id, username, parent=None,
                                  include_hidden=False):
    """A player's maps as the image grid, or the text list without Pillow."""
    if card_render is not None:
        return await build_created_maps_image_view(
            user_id, username, parent=parent, include_hidden=include_hidden)
    return await build_created_maps_text_view(
        user_id, username, parent=parent, include_hidden=include_hidden)

async def build_created_maps_text_view(user_id, username, parent=None,
                                       include_hidden=False):
    """List the community maps a player has created, most played first."""
    listed = created_maps(await get_community_maps(), user_id, include_hidden)
    if listed is None:
        return None
    owned, subtitle = listed

    creators = await fetch_usernames([user_id])
    return MapListView(
        owned,
        title=f"🗺️ Maps by {username}",
        subtitle=subtitle,
        creators=creators,
        parent=parent,
    )

async def build_profile_view(user_id, username, parent=None, guild=None):
    """The profile image card, or the text card without Pillow; None when
    the player has no saved data."""
    if card_render is not None:
        return await build_profile_card_view(user_id, username, parent=parent, guild=guild)
    return await build_profile_text_view(user_id, username, parent=parent, guild=guild)

async def build_profile_text_view(user_id, username, parent=None, guild=None):
    """Assemble a profile card, or None when the player has no saved data."""
    entry = await fetch_entry(str(user_id), datastore="Main_Data")
    if not entry:
        return None

    headshot_map, wins, restriction = await asyncio.gather(
        fetch_headshots([user_id]),
        fetch_ordered_entry(str(user_id), datastore="Data", scope="Wins"),
        fetch_user_restriction(user_id),
    )
    headshot = headshot_map.get(user_id)
    return ProfileView(
        entry, user_id=user_id, username=username,
        headshot=headshot, wins=wins, restriction=restriction,
        guild=guild, parent=parent,
    )

async def build_profile_card_view(user_id, username, parent=None, guild=None, *,
                                  effect_name=None):
    """The image version of build_profile_view, or None without saved data.

    The player's equipped username effect plays on the name when it maps to
    an ezVisualz preset, which makes the card an animated WebP; otherwise
    it's a PNG. effect_name forces an effect, for previews. Under the
    picture: the player's name, ID and when they were last seen.
    """
    entry = await fetch_entry(str(user_id), datastore="Main_Data")
    if not entry:
        return None

    avatar_png, wins, restriction, background_png, equipped = await asyncio.gather(
        fetch_avatar_png(user_id),
        fetch_ordered_entry(str(user_id), datastore="Data", scope="Wins"),
        fetch_user_restriction(user_id),
        fetch_profile_background_png(user_id),
        fetch_equipped_username_effect(user_id),
    )
    fields = profile_card_fields(
        entry, user_id=user_id, username=username, wins=wins,
        avatar_png=avatar_png, background_png=background_png,
    )

    wanted = effect_name or equipped
    effect = username_effects.resolve_effect(wanted)

    # Pillow holds the GIL for most of a render, but a thread still keeps
    # the gateway heartbeat from waiting on the whole thing.
    if effect:
        image = await asyncio.to_thread(
            card_render.render_profile_card_animated, effect, **fields
        )
        extension = "webp"
    else:
        image = await asyncio.to_thread(card_render.render_profile_card, **fields)
        extension = "png"

    # Escaped, or an underscore in a name would turn the line italic.
    parts = [discord.utils.escape_markdown(username), str(user_id)]
    last_seen = fields.get("last_seen")
    if last_seen is not None:
        parts.append(f"last seen: <t:{int(last_seen)}:R>")
    line = "-# " + " · ".join(parts)

    return ProfileCardView(
        image, user_id=user_id, username=username, extension=extension,
        restriction=restriction, guild=guild, parent=parent, note=line,
    )

def build_map_container(entry, *, headshot=None, creator_text="Unknown",
                        accent_colour=MAP_COLOR, banner=None, thumbnail=None):
    """The body of a map card, without any action buttons.

    Shared by the normal map card and the delete confirmation, so the two
    can't drift apart.
    """
    map_id = entry.get("Id")
    name = entry.get("Name") or "Unnamed Map"
    if entry.get("Featured"):
        name = f"{name} 🌟"

    plays = entry.get("Plays") or 0
    favorites = entry.get("Favorites") or 0
    playstyle = (entry.get("Playstyle") or "Unknown").upper()
    privacy = entry.get("Privacy")

    heading = f"## {name}\n-# by {creator_text}"

    container = discord.ui.Container(accent_colour=accent_colour)
    if banner:
        container.add_item(discord.ui.TextDisplay(banner))
        container.add_item(discord.ui.Separator())

    # The headshot rides along as a section accessory when we have one.
    if headshot:
        container.add_item(discord.ui.Section(
            discord.ui.TextDisplay(heading),
            accessory=discord.ui.Thumbnail(media=headshot),
        ))
    else:
        container.add_item(discord.ui.TextDisplay(heading))

    container.add_item(discord.ui.Separator())

    info = [f"🎮  **{playstyle}**",
            f"▶️  **{plays:,}** plays",
            f"⭐  **{favorites:,}** favourites",
            f"ID {map_id}"]
    if privacy:
        badge = PRIVACY_BADGES.get(privacy, "")
        info.append(f"{badge} {privacy}".strip())
    container.add_item(discord.ui.TextDisplay("  ·  ".join(info)))

    # Last, so it sits between the info and whatever buttons follow.
    container.add_item(discord.ui.Separator())
    if thumbnail:
        gallery = discord.ui.MediaGallery()
        gallery.add_item(media=thumbnail, description=entry.get("Name") or None)
        container.add_item(gallery)
        container.add_item(discord.ui.Separator())
    return container

class MapView(CardView):
    """Components V2 map card with configurable action buttons."""

    def __init__(self, entry, *, headshot=None, creator_text="Unknown",
                 creator_id=None, creator_name=None, parent=None,
                 thumbnail=None, timeout=MAP_VIEW_TIMEOUT,
                 play_label="Play in Challenge Mode",
                 play_url_template=PLAY_URL_TEMPLATE,
                 show_leaderboard=True, show_creator=True):
        super().__init__(parent=parent, timeout=timeout)
        self.entry = entry
        self.creator_id = creator_id
        self.creator_name = creator_name

        container = build_map_container(
            entry, headshot=headshot, creator_text=creator_text,
            thumbnail=thumbnail,
        )
        row = self.map_buttons(
            play_label=play_label, play_url_template=play_url_template,
            show_leaderboard=show_leaderboard, show_creator=show_creator,
        )
        if row is not None:
            container.add_item(row)

        self.add_item(container)

    def map_buttons(self, *, play_label="Play in Challenge Mode",
                    play_url_template=PLAY_URL_TEMPLATE,
                    show_leaderboard=True, show_creator=True):
        """The card's action row (Play, Leaderboard, creator), or None if empty."""
        map_id = self.entry.get("Id")
        privacy = self.entry.get("Privacy")
        creator_id, creator_name = self.creator_id, self.creator_name
        row = discord.ui.ActionRow()
        has_actions = False
        if privacy != "Private":
            row.add_item(discord.ui.Button(
                label=play_label,
                style=discord.ButtonStyle.link,
                url=play_url_template.format(id=map_id),
                emoji="▶️",
            ))
            has_actions = True
        if show_leaderboard:
            leaderboard_button = discord.ui.Button(
                label="Leaderboard",
                style=discord.ButtonStyle.secondary,
                emoji="🏆",
            )
            leaderboard_button.callback = self.show_leaderboard
            row.add_item(leaderboard_button)
            has_actions = True

        # Text can't trigger a bot action, so the creator gets a button.
        if show_creator and creator_id:
            label = creator_name or str(creator_id)
            creator_button = discord.ui.Button(
                label=label[:78],
                style=discord.ButtonStyle.secondary,
                emoji="👤",
            )
            creator_button.callback = self.show_creator_profile
            row.add_item(creator_button)
            has_actions = True

        return row if has_actions else None

    @keeps_context
    async def show_leaderboard(self, interaction):
        await interaction.response.defer(thinking=True)

        map_id = self.entry.get("Id")
        key = MAP_LEADERBOARD_KEY.format(id=map_id)
        embed = await build_map_leaderboard_embed(
            map_id, self.entry.get("Name") or "Unnamed Map"
        )
        if embed is None:
            await interaction.followup.send(
                f"No leaderboard found for `{key}`.", ephemeral=True
            )
            return

        # This one can't edit the card in place: the map card is a Components
        # V2 message, and Discord won't let that flag be cleared, so it can
        # never carry an embed. The leaderboard needs embed fields for its
        # columns, so it goes out as its own message.
        await interaction.followup.send(embed=embed)

    @keeps_context
    async def show_creator_profile(self, interaction):
        # thinking=True would post a new message and
        # edit_original_response would then edit that, not the card.
        await interaction.response.defer()

        name = self.creator_name or str(self.creator_id)
        view = await build_profile_view(
            self.creator_id, name, parent=self, guild=interaction.guild
        )
        if view is None:
            await interaction.followup.send(
                f"No game data saved for **{name}**.", ephemeral=True
            )
            return

        view.message = interaction.message
        await show_card(interaction, view)

# Extension added per card: png, or webp when the creator's username
# effect plays on their handle.
MAP_CARD_FILENAME = "map"

class MapCardView(MapView):
    """The map card as a rendered image, with MapView's buttons under it.

    /map's card; MapView is the fallback without Pillow. The details live
    in the picture (card_render.render_map_card); the buttons stay real
    components, and their callbacks are MapView's.
    """

    def __init__(self, card_image, entry, *, creator_id=None, creator_name=None,
                 extension="png", parent=None, note=None, header=None,
                 timeout=MAP_VIEW_TIMEOUT, **button_options):
        # Skip MapView's text layout; only its buttons and callbacks are wanted.
        CardView.__init__(self, parent=parent, timeout=timeout)
        self.entry = entry
        self.creator_id = creator_id
        self.creator_name = creator_name
        self.card_image = card_image
        self.filename = f"{MAP_CARD_FILENAME}.{extension}"

        # Text above the picture, such as the Daily Cup's role ping: a
        # Components V2 message has no content of its own to carry it.
        if header:
            self.add_item(discord.ui.TextDisplay(header))
        gallery = discord.ui.MediaGallery()
        gallery.add_item(
            media=f"attachment://{self.filename}",
            description=entry.get("Name") or "Community map",
        )
        self.add_item(gallery)
        if note:
            self.add_item(discord.ui.TextDisplay(note))

        row = self.map_buttons(**button_options)
        if row is not None:
            self.add_item(row)

    def card_files(self):
        return [discord.File(io.BytesIO(self.card_image), filename=self.filename)]

    @keeps_context
    async def show_leaderboard(self, interaction):
        # Unlike MapView's embed, the image card is Components V2 too, so it
        # can take the map card's place, with Back to return to it.
        await interaction.response.defer()

        map_id = self.entry.get("Id")
        view = await build_map_leaderboard_card_view(self.entry, parent=self)
        if view is None:
            key = MAP_LEADERBOARD_KEY.format(id=map_id)
            await interaction.followup.send(
                f"No leaderboard found for `{key}`.", ephemeral=True
            )
            return

        view.message = interaction.message
        await show_card(interaction, view)

async def build_map_card_view(entry, parent=None, view_class=None):
    """The image version of build_map_view; view_class defaults to MapCardView.

    The creator's equipped username effect plays on their handle, as on
    their profile card, which makes the card an animated WebP.
    """
    view_class = view_class or MapCardView
    creator_id = entry.get("Creator")

    async def no_bytes():
        return None

    map_id = entry.get("Id")
    creator, thumbnail_url, avatar_png, board, equipped = await asyncio.gather(
        fetch_username(creator_id) if creator_id else no_bytes(),
        fetch_map_thumbnail(entry),
        fetch_avatar_png(creator_id) if creator_id else no_bytes(),
        fetch_board(MAP_LEADERBOARD_KEY.format(id=map_id)),
        fetch_equipped_username_effect(creator_id) if creator_id else no_bytes(),
    )
    thumbnail_png = (await download_bytes(thumbnail_url, "build_map_card_view")
                     if thumbnail_url else None)
    # Only on a real handle: "unknown" isn't anyone's name.
    effect = username_effects.resolve_effect(equipped) if creator else None
    fields = dict(
        name=entry.get("Name"),
        map_id=map_id,
        creator_name=creator,
        creator_avatar_png=avatar_png,
        thumbnail_png=thumbnail_png,
        mode=entry.get("Playstyle"),
        plays=entry.get("Plays") or 0,
        favourites=entry.get("Favorites") or 0,
        visibility=entry.get("Privacy"),
        featured=bool(entry.get("Featured")),
        # One leaderboard entry per player who has finished the map. A map
        # nobody has finished has no board at all.
        completions=len(board) if board else 0,
    )
    if effect:
        image = await asyncio.to_thread(card_render.render_map_card_animated, effect, **fields)
        extension = "webp"
    else:
        image = await asyncio.to_thread(card_render.render_map_card, **fields)
        extension = "png"

    # The exact name and creator in text: the card's font drops emoji and
    # most non-Latin letters, and text can be copied. Escaped, or an
    # underscore would turn the line italic.
    parts = [discord.utils.escape_markdown(entry.get("Name") or "Unnamed Map")]
    if creator:
        parts.append(f"by @{discord.utils.escape_markdown(creator)}")
    elif creator_id:
        parts.append(f"by User {creator_id}")
    parts.append(f"ID {map_id}")
    note = "-# " + " · ".join(parts)

    return view_class(
        image, entry, creator_id=creator_id, creator_name=creator,
        extension=extension, parent=parent, note=note,
    )

class DailyCupMapView(OwnedView, discord.ui.View):
    """The Daily Cup card's single experience Play action."""

    def __init__(self):
        super().__init__(timeout=None)
        self.owner_id = None   # posted by the scheduler; anyone may use it
        self.message = None
        self.add_item(discord.ui.Button(
            label="Play",
            style=discord.ButtonStyle.link,
            url=DAILY_CUP_PLAY_URL_TEMPLATE,
            emoji="▶️",
        ))

async def build_leaderboard_embed(
    leaderboard,
    *,
    title,
    subtitle=None,
    limit=MAX_LEADERBOARD_ROWS,
    style="fields",
    show_medals=False,
    show_country=True,
    show_headshot=False,
    value_name="Time",
    value_formatter=format_time,
    color=LEADERBOARD_COLOR,
):
    """Render any leaderboard-shaped list into an embed.

    Entries are dicts with UserId / Value / Country. Returns None when there
    is nothing renderable, so the caller decides what to say about it.

    style="fields" (default) puts each column in its own inline field, which
    lines up and still renders custom emoji.
    style="table" is a monospace code block: strictest alignment, but emoji
    cannot render there, so ranks are numbers and countries are codes.
    style="list" is one decorated line per row, no columns.
    """
    if not leaderboard:
        return None

    rows = await collect_leaderboard_rows(
        leaderboard, limit, value_formatter=value_formatter
    )
    if not rows:
        return None

    description = None
    fields = None
    if style == "fields":
        fields = render_leaderboard_fields(
            rows, show_country=show_country, show_medals=show_medals,
            value_name=value_name,
        )
    elif style == "table":
        description = render_leaderboard_table(
            rows, show_country=show_country, show_medals=show_medals,
            value_name=value_name,
        )
    else:
        description = render_leaderboard_list(
            rows, show_country=show_country, show_medals=show_medals,
            value_name=value_name,
        )

    embed = discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=datetime.now(timezone.utc),
    )
    for field_name, field_value, field_inline in (fields or []):
        embed.add_field(name=field_name, value=field_value, inline=field_inline)
    if subtitle:
        embed.set_author(name=subtitle)

    # An embed allows exactly one thumbnail, so it goes to the leader.
    if show_headshot:
        headshots = await fetch_headshots([rows[0]["user_id"]])
        leader_headshot = headshots.get(rows[0]["user_id"])
        if leader_headshot:
            embed.set_thumbnail(url=leader_headshot)

    total = len(leaderboard)
    if total > len(rows):
        embed.set_footer(text=f"Top {len(rows)} of {total}")
    else:
        embed.set_footer(text=f"{total} {'entry' if total == 1 else 'entries'}")
    return embed

async def build_map_leaderboard_embed(map_id, map_name):
    """Build the same map leaderboard used by the map card button and command."""
    key = MAP_LEADERBOARD_KEY.format(id=map_id)
    leaderboard = await fetch_board(key)
    if leaderboard is None:
        return None

    return await build_leaderboard_embed(
        leaderboard,
        title=f"🏆 {map_name or 'Unnamed Map'}",
        subtitle=f"Map #{map_id}",
    )

# Extension added per card: png, or webp when username effects play.
LEADERBOARD_CARD_FILENAME = "leaderboard"
# The podium's avatars, by user ID: (expiry, PNG bytes or None). The same
# few players top a board each time it's opened, so their pictures are kept
# briefly rather than fetched again for every view.
LEADERBOARD_AVATAR_TTL = 600
LEADERBOARD_AVATAR_CACHE_SIZE = 60
_leaderboard_avatars = {}

async def fetch_leaderboard_avatar(user_id):
    """fetch_avatar_png, remembered for a few minutes. None for no ID."""
    user_id = normalize_user_id(user_id)
    if user_id is None:
        return None
    now = time.monotonic()
    cached = _leaderboard_avatars.get(user_id)
    if cached and cached[0] > now:
        return cached[1]
    avatar = await fetch_avatar_png(user_id)
    if len(_leaderboard_avatars) >= LEADERBOARD_AVATAR_CACHE_SIZE:
        # Drop whatever expires first to make room.
        del _leaderboard_avatars[min(_leaderboard_avatars,
                                     key=lambda k: _leaderboard_avatars[k][0])]
    _leaderboard_avatars[user_id] = (now + LEADERBOARD_AVATAR_TTL, avatar)
    return avatar

class LeaderboardCardView(CardView):
    """A map or Daily Cup leaderboard as a rendered image.

    Used by /leaderboard and /cup; the embeds are the fallback. A
    Components V2 message, so unlike the embed it can replace the map card
    in place, with a Back button to return to it.
    """

    def __init__(self, card_image, *, description, extension="png", note=None,
                 parent=None, timeout=MAP_VIEW_TIMEOUT):
        super().__init__(parent=parent, timeout=timeout)
        self.card_image = card_image
        # png, or webp when someone's username effect plays.
        self.filename = f"{LEADERBOARD_CARD_FILENAME}.{extension}"

        gallery = discord.ui.MediaGallery()
        gallery.add_item(
            media=f"attachment://{self.filename}",
            description=description,
        )
        self.add_item(gallery)
        if note:
            self.add_item(discord.ui.TextDisplay(note))

        back = self.make_back_button()
        if back is not None:
            row = discord.ui.ActionRow()
            row.add_item(back)
            self.add_item(row)

    def card_files(self):
        return [discord.File(io.BytesIO(self.card_image), filename=self.filename)]

async def leaderboard_entry_avatar(entry):
    """A board entry's podium picture: its Roblox headshot, or for an
    achievements row with no linked account, the member's Discord avatar."""
    avatar = await fetch_leaderboard_avatar(entry.get("UserId"))
    member = entry.get("Member")
    if avatar is None and member is not None:
        try:
            avatar = await member.display_avatar.replace(size=256, format="png").read()
        except (discord.HTTPException, ValueError):
            avatar = None
    return avatar

async def build_leaderboard_card_view(leaderboard, *, title, subtitle, footer,
                                      shown_title, medals, thumbnail_png=None,
                                      value_formatter=format_time,
                                      sheet_title=None, parent=None):
    """Render any leaderboard-shaped list (map, cup, global or achievements)
    as a LeaderboardCardView, or None when it has no rows.

    `shown_title` is the exact title in plain text, for the line under the
    picture: the card's font drops emoji and most non-Latin letters.
    `value_formatter` turns each entry's Value into its tag's text, and
    `sheet_title` replaces the sheet's "Top 10 of N" / "N times".
    """
    rows = await collect_leaderboard_rows(
        leaderboard, MAX_LEADERBOARD_ROWS, value_formatter=value_formatter,
        name_limit=None,
    )
    if not rows:
        return None

    async def equipped_effect(row):
        # Only on a real name: "User 123" isn't anyone's handle.
        if not row["name_resolved"] or normalize_user_id(row["user_id"]) is None:
            return None
        return username_effects.resolve_effect(
            await fetch_equipped_username_effect(normalize_user_id(row["user_id"]))
        )

    # The flair table is one cached download, so ten lookups cost one fetch.
    avatars, effects = await asyncio.gather(
        # A row's "pos" indexes the board: collect_leaderboard_rows walks it in order.
        asyncio.gather(*(leaderboard_entry_avatar(leaderboard[row["pos"]])
                         for row in rows[:3])),
        asyncio.gather(*(equipped_effect(row) for row in rows)),
    )
    players = [
        {
            "rank": row["pos"] + 1,
            "name": row["name"],
            "time": row["value"],
            "country": row["country"] or None,
            "tier": row["medal_tier"] if medals else None,
            "avatar_png": avatars[index] if index < len(avatars) else None,
            "effect": effects[index],
        }
        for index, row in enumerate(rows)
    ]
    total = len(leaderboard)
    if sheet_title is None and total > len(rows):
        sheet_title = f"Top {len(rows)} of {format_number(total)}"
    elif sheet_title is None:
        sheet_title = f"{total} {'time' if total == 1 else 'times'}"

    fields = dict(title=title, subtitle=subtitle, sheet_title=sheet_title,
                  footer=footer, players=players, thumbnail_png=thumbnail_png)
    if any(effects):
        image = await asyncio.to_thread(card_render.render_leaderboard_card_animated, **fields)
        extension = "webp"
    else:
        image = await asyncio.to_thread(card_render.render_leaderboard_card, **fields)
        extension = "png"
    note = (f"-# {discord.utils.escape_markdown(shown_title)} · "
            f"as of <t:{int(time.time())}:R>")
    return LeaderboardCardView(
        image, description=f"{shown_title} leaderboard", extension=extension,
        note=note, parent=parent,
    )

def card_timestamp():
    """Now, for a card's footer. In UTC: a picture can't show local time."""
    now = datetime.now(timezone.utc)
    return f"{now.day} {now:%b %Y, %H:%M} UTC"

async def fetch_map_thumbnail_png(entry):
    """A community map's thumbnail as PNG bytes, or None (no map, none set,
    or the download failed)."""
    if not entry:
        return None
    url = await fetch_map_thumbnail(entry)
    return await download_bytes(url, "fetch_map_thumbnail_png") if url else None

async def build_map_leaderboard_card_view(entry, parent=None):
    """The image version of build_map_leaderboard_embed, on the map's
    thumbnail, or None without a board."""
    map_id = entry.get("Id")
    leaderboard, thumbnail_png = await asyncio.gather(
        fetch_board(MAP_LEADERBOARD_KEY.format(id=map_id)),
        fetch_map_thumbnail_png(entry),
    )
    if leaderboard is None:
        return None
    name = entry.get("Name") or "Unnamed Map"
    return await build_leaderboard_card_view(
        leaderboard,
        title=name,
        subtitle=f"Map #{map_id} · Leaderboard",
        footer=card_timestamp(),
        shown_title=f"{name} · Map #{map_id}",
        medals=False,
        thumbnail_png=thumbnail_png,
        parent=parent,
    )

async def build_cup_leaderboard_card_view(index, date_text, *, todays_map=None):
    """The image version of send_cup_leaderboard's embed, on the cup map's
    thumbnail: (view, error text)."""
    leaderboard, map_id, maps_by_id = await asyncio.gather(
        fetch_board(f"DailyCup_{index}"),
        get_cup_map_id(index, todays_map or {}),
        get_community_maps(),
    )
    if not leaderboard:
        return None, f"No leaderboard found for `DailyCup_{index}` ({date_text})."
    thumbnail_png = await fetch_map_thumbnail_png((maps_by_id or {}).get(map_id))
    view = await build_leaderboard_card_view(
        leaderboard,
        title=f"Daily Cup #{index}",
        subtitle=f"Leaderboard · {date_text}",
        footer=f"Map ID {map_id}" if map_id is not None else "",
        shown_title=f"Daily Cup #{index} · {date_text}",
        medals=True,
        thumbnail_png=thumbnail_png,
    )
    if view is None:
        return None, "The leaderboard came back empty."
    return view, None

async def build_global_leaderboard_card_view(selected):
    """The image version of a global board (wins, medals, creators):
    (view, error text). An ordered datastore hands back only its top
    entries, so the sheet says "Top 10" with no total."""
    scope, title, value_name = GLOBAL_LEADERBOARDS[selected]
    leaderboard = await fetch_ordered_leaderboard(
        datastore="Data", scope=scope, limit=MAX_LEADERBOARD_ROWS
    )
    view = None
    if leaderboard:
        view = await build_leaderboard_card_view(
            leaderboard,
            title=f"{title} Leaderboard",
            subtitle=f"All time · {value_name}",
            footer=card_timestamp(),
            shown_title=f"{title} Leaderboard",
            medals=False,
            value_formatter=format_number,
            sheet_title=f"Top {min(len(leaderboard), MAX_LEADERBOARD_ROWS)}",
        )
    if view is None:
        return None, f"No entries found for the **{title}** leaderboard."
    return view, None

async def build_achievement_leaderboard_card_view(guild):
    """The image version of the achievements board: (view, error text).

    Its rows are Discord members, so each shows their display name. A
    member who linked a Roblox account gets that account's headshot and
    username effect; anyone else, their Discord avatar.
    """
    if not in_home_guild(guild):
        return None, "The achievements leaderboard only exists in the home server."
    rules = visible_achievement_rules(await fetch_role_rules(guild.id))
    rows = achievement_leaderboard_rows(guild, rules)
    if not rows:
        return None, "Nobody has earned an achievement role yet."

    # One read of the Linked table covers every row on the card.
    linked = await fetch_entry("Linked", datastore=ACCOUNT_LINK_DATASTORE)
    linked = linked if isinstance(linked, dict) else {}
    entries = []
    for row in rows:
        member = row["Member"]
        try:
            roblox_id = int(linked.get(str(member.id)))
        except (TypeError, ValueError):
            roblox_id = None
        entries.append({"Name": member.display_name, "UserId": roblox_id,
                        "Value": row["Value"], "Member": member})

    total = len(entries)
    if total > MAX_LEADERBOARD_ROWS:
        sheet_title = f"Top {MAX_LEADERBOARD_ROWS} of {format_number(total)} members"
    else:
        sheet_title = f"{total} member{'' if total == 1 else 's'}"
    view = await build_leaderboard_card_view(
        entries,
        title="Achievements Leaderboard",
        subtitle=guild.name,
        footer=card_timestamp(),
        shown_title=f"Achievements Leaderboard · {guild.name}",
        medals=False,
        value_formatter=format_number,
        sheet_title=sheet_title,
    )
    if view is None:
        return None, "Nobody has earned an achievement role yet."
    return view, None

async def build_map_card(entry, **view_options):
    """Resolve a map creator and build the same card used by /map."""
    creator_id = entry.get("Creator")
    creator = await fetch_username(creator_id) if creator_id else None
    if creator:
        creator_text = f"@{creator}"
    elif creator_id:
        creator_text = f"User {creator_id}"
    else:
        creator_text = "Unknown"

    headshot = None
    if creator_id:
        headshot = (await fetch_headshots([creator_id])).get(creator_id)

    return MapView(
        entry,
        headshot=headshot,
        thumbnail=await fetch_map_thumbnail(entry),
        creator_text=creator_text,
        creator_id=creator_id,
        creator_name=creator,
        **view_options,
    )

async def build_daily_cup_map_card(entry, cup_index, cup_date):
    """Build the Daily Cup-specific embed and its one-button view."""
    creator_id = entry.get("Creator")
    creator = await fetch_username(creator_id) if creator_id else None
    if creator:
        creator_text = f"@{creator}"
    elif creator_id:
        creator_text = f"User {creator_id}"
    else:
        creator_text = "Unknown"

    headshot = None
    if creator_id:
        headshot = (await fetch_headshots([creator_id])).get(creator_id)

    map_id = entry.get("Id")
    name = entry.get("Name") or "Unnamed Map"
    plays = entry.get("Plays") or 0
    favorites = entry.get("Favorites") or 0

    embed = discord.Embed(
        title=f"🏆 {name}",
        description=(
            f"### Daily Cup #{cup_index} is live!\n"
            "Compete now and set your best time before the next Daily Cup."
        ),
        color=DAILY_CUP_COLOR,
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_author(name="TODAY'S DAILY CUP")
    embed.add_field(name="Creator", value=creator_text, inline=True)
    embed.add_field(
        name="Community",
        value=f"▶️ {plays:,} plays\n⭐ {favorites:,} favourites",
        inline=True,
    )
    embed.set_footer(
        text=f"Daily Cup #{cup_index}  ·  {cup_date:%d/%m/%Y}  ·  Map ID {map_id}"
    )
    if headshot:
        embed.set_thumbnail(url=headshot)
    thumbnail = await fetch_map_thumbnail(entry)
    if thumbnail:
        embed.set_image(url=thumbnail)

    return embed, DailyCupMapView()

def daily_cup_role_mention(destination):
    """Resolve the configured notification role, falling back to its name."""
    try:
        role_id = int(DAILY_CUP_ROLE_ID)
    except (TypeError, ValueError):
        role_id = None

    guild = getattr(destination, "guild", None)
    if role_id is not None:
        role = guild.get_role(role_id) if guild is not None else None
        return role.mention if role is not None else f"<@&{role_id}>"

    if guild is not None:
        role = discord.utils.get(guild.roles, name="Daily Cup Notification")
        if role is not None:
            return role.mention

    print("Daily Cup notification role was not found")
    return None

async def crosspost_message(message):
    """Publish a message to the servers following its announcement channel.

    A no-op anywhere else, so the same call is safe in an ordinary channel.
    Publishing the bot's own message needs only Send Messages; a failure is
    logged rather than raised, since the post itself already succeeded.
    """
    channel = message.channel
    if not isinstance(channel, discord.TextChannel) or not channel.is_news():
        return False
    try:
        await message.publish()
    except discord.HTTPException as error:
        print(f"Crossposting message {message.id} failed: {error}")
        return False
    return True

# The scheduled post's format: the image cards, or the embeds when False.
# !testcup always uses the image cards.
DAILY_CUP_IMAGE_CARDS = True

async def build_daily_cup_image_messages(previous_leaderboard, previous_index,
                                         previous_map_id, entry, current_index,
                                         current_date, maps_by_id, role_mention):
    """The image-card version of the cup announcement: (leaderboard view,
    map view), or (None, None) when the leaderboard has no rows.

    Reuses the leaderboard and map image cards. The map card carries the
    role ping and the "is live" line above its picture, and only a Play
    button for the cup experience, like DailyCupMapView.
    """
    previous_date = current_date - timedelta(days=1)
    date_text = f"{previous_date:%d/%m/%Y}"
    thumbnail_png = await fetch_map_thumbnail_png(maps_by_id.get(previous_map_id))
    leaderboard_view = await build_leaderboard_card_view(
        previous_leaderboard,
        title=f"Daily Cup #{previous_index}",
        subtitle=f"Yesterday's Results · {date_text}",
        footer=f"Map ID {previous_map_id}" if previous_map_id is not None else "",
        shown_title=f"Daily Cup #{previous_index} results · {date_text}",
        medals=True,
        thumbnail_png=thumbnail_png,
    )
    if leaderboard_view is None:
        return None, None

    header = "\n".join(filter(None, (
        role_mention,
        f"### 🏆 Daily Cup #{current_index} is live!",
        "Compete now and set your best time before the next Daily Cup.",
    )))
    map_view = await build_map_card_view(entry, view_class=functools.partial(
        MapCardView,
        header=header,
        timeout=None,   # only a link button, which never expires
        play_label="Play",
        play_url_template=DAILY_CUP_PLAY_URL_TEMPLATE,
        show_leaderboard=False,
        show_creator=False,
    ))
    # Posted by the scheduler; anyone may use it.
    leaderboard_view.owner_id = map_view.owner_id = None
    return leaderboard_view, map_view

async def publish_daily_cup_announcement(destination=None, *, crosspost=True,
                                         cards=None):
    """Post yesterday's cup leaderboard, followed by today's map card.

    crosspost=False keeps a preview from reaching every following server if
    it happens to be run in the announcement channel itself. cards=True
    posts the image cards instead of the embeds; None follows
    DAILY_CUP_IMAGE_CARDS.
    """
    if cards is None:
        cards = DAILY_CUP_IMAGE_CARDS
    if cards and card_render is None:
        print("Daily Cup announcement: Pillow is missing, using the embeds")
        cards = False
    if destination is None:
        try:
            channel_id = int(DAILY_CUP_CHANNEL_ID)
        except (TypeError, ValueError):
            print("Daily Cup announcement skipped: invalid DAILY_CUP_CHANNEL_ID")
            return False

        destination = bot.get_channel(channel_id)
        if destination is None:
            destination = await bot.fetch_channel(channel_id)
    else:
        channel_id = destination.id

    todays_map = await fetch_entry("TodaysMap") or {}
    # TodaysMap only updates when a player joins, so at 09:00 UTC it can still
    # hold yesterday's cup. resolve_current_cup advances past a stale entry.
    current_index, map_id = await resolve_current_cup(todays_map)
    if current_index is None or map_id is None:
        print("Daily Cup announcement skipped: TodaysMap has no Index or Id")
        return False

    current_date = cup_day_today()
    previous_index = current_index - 1
    previous_leaderboard, previous_map_id, maps_by_id = await asyncio.gather(
        fetch_board(f"DailyCup_{previous_index}"),
        get_cup_map_id(previous_index, todays_map),
        get_community_maps(),
    )

    # The image cards build their own leaderboard once the map is found.
    leaderboard_embed = None if cards else await build_leaderboard_embed(
        previous_leaderboard,
        title="🏆 Yesterday's Results",
        subtitle=f"Daily Cup #{previous_index}",
        show_medals=True,
        show_country=True,
    )
    if not previous_leaderboard or (not cards and leaderboard_embed is None):
        print(
            "Daily Cup announcement skipped: no leaderboard for "
            f"DailyCup_{previous_index}"
        )
        return False

    if leaderboard_embed is not None and previous_map_id is not None:
        entry_count = leaderboard_embed.footer.text
        map_footer = f"Map ID: {previous_map_id}"
        leaderboard_embed.set_footer(
            text=f"{entry_count}  ·  {map_footer}" if entry_count else map_footer
        )

    if not maps_by_id:
        print("Daily Cup announcement skipped: community maps are unavailable")
        return False
    try:
        lookup_id = int(map_id)
    except (TypeError, ValueError):
        lookup_id = map_id
    entry = maps_by_id.get(lookup_id)
    if entry is None:
        print(f"Daily Cup announcement skipped: map {map_id} was not found")
        return False

    role_mention = daily_cup_role_mention(destination)
    ping_role = discord.AllowedMentions(
        everyone=False,
        users=False,
        roles=True,
        replied_user=False,
    )

    if cards:
        leaderboard_view, map_view = await build_daily_cup_image_messages(
            previous_leaderboard, previous_index, previous_map_id, entry,
            current_index, current_date, maps_by_id, role_mention,
        )
        if leaderboard_view is None:
            print("Daily Cup announcement skipped: the leaderboard card had no rows")
            return False
        # Same order as the embeds: completed cup first, new cup second.
        leaderboard_message = await destination.send(
            view=leaderboard_view, files=leaderboard_view.card_files(),
        )
        map_view.message = await destination.send(
            view=map_view, files=map_view.card_files(),
            allowed_mentions=ping_role,
        )
    else:
        map_embed, map_view = await build_daily_cup_map_card(
            entry, current_index, current_date
        )
        # Preserve the requested order: completed cup first, new cup second.
        leaderboard_message = await destination.send(embed=leaderboard_embed)
        map_view.message = await destination.send(
            content=(
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"{role_mention or ''}"
            ).rstrip(),
            embed=map_embed,
            view=map_view,
            allowed_mentions=ping_role,
        )
    if crosspost:
        published = 0
        for message in (leaderboard_message, map_view.message):
            published += await crosspost_message(message)
        if published:
            print(f"Crossposted {published} Daily Cup message(s) to followers")

    print(
        f"Posted Daily Cup #{previous_index} results and "
        f"Daily Cup #{current_index} map {map_id} to channel {channel_id}"
    )
    # The channel it landed in, so a caller can say where it went. Still
    # truthy, which is all the scheduled task and !testcup check.
    return destination

async def fetch_submissions():
    """Every map submission, as stored. Damaged rows are dropped."""
    submissions = await fetch_entry("Submissions")
    if not isinstance(submissions, list):
        return None
    return [
        submission for submission in submissions
        if isinstance(submission, dict)
    ]

def submission_order(submission):
    """Submission timestamp as something sortable, whatever was stored."""
    stamp = submission.get("Timestamp", 0)
    if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
        return 0
    return stamp

def submissions_by_status(submissions):
    """Status as stored -> its submissions, oldest first."""
    buckets = {}
    for submission in sorted(submissions, key=submission_order):
        status = submission.get("Status")
        label = str(status) if status is not None else "No status"
        buckets.setdefault(label, []).append(submission)
    return buckets

def accepted_rotation_runway(submissions, current_id):
    """Accepted maps left before the rotation wraps back to the start.

    cup_map_rotation walks the accepted maps in timestamp order and takes
    the index modulo their count, so reaching the end replays the lot rather
    than running dry. Returns (remaining, total), remaining being None when
    today's map isn't among them and the position can't be placed.
    """
    accepted = [
        submission for submission in submissions
        if submission.get("Status") == "Accepted"
        and submission.get("Id") is not None
    ]
    accepted.sort(key=submission_order)
    map_ids = [submission["Id"] for submission in accepted]

    if not map_ids:
        return 0, 0
    if current_id not in map_ids:
        return None, len(map_ids)
    return len(map_ids) - 1 - map_ids.index(current_id), len(map_ids)

async def resolve_current_map_id():
    """Today's cup map, allowing for a TodaysMap that hasn't caught up."""
    _, current_id = await resolve_current_cup(await fetch_entry("TodaysMap") or {})
    return current_id

async def current_rotation_runway():
    """The runway against today's live cup, as (remaining, total)."""
    current_id = await resolve_current_map_id()
    submissions = await fetch_submissions()
    if submissions is None:
        return None, None
    return accepted_rotation_runway(submissions, current_id)

def submissions_role_mention(destination):
    """The reviewer role, by mention even when it isn't cached."""
    guild = getattr(destination, "guild", None)
    role = guild.get_role(SUBMISSIONS_ROLE_ID) if guild is not None else None
    return role.mention if role is not None else f"<@&{SUBMISSIONS_ROLE_ID}>"

async def announce_low_submissions(destination=None, *, force=False, ping=True):
    """Ping the reviewers when the accepted rotation is nearly exhausted.

    Runs at the rollover, so it repeats daily for as long as the pool stays
    low -- which is the point, and self-limiting at one message a day.

    force posts whatever the runway is, and ping=False leaves the role out
    of it; !testsubmissions uses both to preview the real message safely.
    Returns the channel it posted to, or False.
    """
    if destination is None:
        try:
            channel_id = int(SUBMISSIONS_CHANNEL_ID)
        except (TypeError, ValueError):
            print("Low submissions check skipped: invalid SUBMISSIONS_CHANNEL_ID")
            return False
    else:
        channel_id = destination.id

    remaining, total = await current_rotation_runway()
    if remaining is None:
        print(
            "Low submissions check skipped: today's map isn't in the accepted "
            "rotation, so there's no position to count from"
            if total is not None else
            "Low submissions check skipped: Submissions couldn't be read"
        )
        return False
    if remaining > SUBMISSIONS_LOW_WATER and not force:
        return False

    if destination is None:
        destination = bot.get_channel(channel_id)
        if destination is None:
            destination = await bot.fetch_channel(channel_id)

    if remaining == 0:
        headline = (
            "⚠️ **Today's map is the last accepted one.** Tomorrow the Daily "
            "Cup wraps around and starts replaying maps."
        )
    else:
        wraps = cup_day_today() + timedelta(days=remaining + 1)
        headline = (
            f"⚠️ **{remaining} accepted map{'s' if remaining != 1 else ''} "
            f"left** after today. The rotation starts repeating on "
            f"{wraps:%d/%m/%Y} unless more get accepted."
        )

    lines = []
    if ping:
        lines.append(submissions_role_mention(destination))
    lines.append(headline)
    lines.append(
        f"-# {total} accepted in total · check the queue with "
        f"`!submissions pending`"
    )
    # Said plainly, so a forced preview in a live channel can't be mistaken
    # for the real alarm.
    if force and remaining > SUBMISSIONS_LOW_WATER:
        lines.append(
            f"-# 🧪 Preview — the pool isn't actually low. The real ping "
            f"waits for {SUBMISSIONS_LOW_WATER} or fewer."
        )

    await destination.send(
        content="\n".join(lines),
        allowed_mentions=discord.AllowedMentions(
            everyone=False, users=False, roles=ping, replied_user=False
        ),
    )
    print(
        f"Posted the submissions warning to {channel_id}: {remaining} accepted "
        f"map(s) left of {total}{'' if ping else ' (role not pinged)'}"
    )
    return destination

@tasks.loop(time=datetime_time(hour=9, minute=0, tzinfo=timezone.utc))
async def daily_cup_announcement():
    try:
        await publish_daily_cup_announcement()
    except Exception:
        print("Daily Cup announcement failed:")
        traceback.print_exc()

    # Independent of the announcement: the queue still needs watching on a
    # day the cup card couldn't be built.
    try:
        await announce_low_submissions()
    except Exception:
        print("Low submissions check failed:")
        traceback.print_exc()

@daily_cup_announcement.before_loop
async def before_daily_cup_announcement():
    await bot.wait_until_ready()

@bot.before_invoke
async def remember_invoker(ctx):
    """Runs in the command's own task, so views built there see the caller."""
    _active_invoker.set(ctx.author.id)

@bot.event
async def on_ready():
    global _synced, _link_expiration_restore_task, _server_tag_sync_task
    print(f"Logged in as {bot.user}")

    await announce_restart_done()

    # Every ready, not just the first: a reconnect can miss tag changes too.
    if _server_tag_sync_task is None or _server_tag_sync_task.done():
        _server_tag_sync_task = asyncio.create_task(sync_server_tag_roles())

    if (
        not _link_expirations_restored
        and (
            _link_expiration_restore_task is None
            or _link_expiration_restore_task.done()
        )
    ):
        _link_expiration_restore_task = asyncio.create_task(
            restore_link_code_expirations_until_ready()
        )

    if DAILY_CUP_CHANNEL_ID and not daily_cup_announcement.is_running():
        daily_cup_announcement.start()
        print("Daily Cup announcements scheduled for 09:00 UTC")

    # Registration and check-in buttons outlive a redeploy, so their views
    # are re-registered by custom_id rather than rebuilt from the message.
    if not _tournament_views_bound:
        try:
            bot.add_view(TournamentRegisterView())
            bot.add_view(TournamentCheckinView())
            globals()["_tournament_views_bound"] = True
        except Exception:
            # Without this the buttons on an already-posted announcement go
            # dead after a redeploy, so it is worth shouting about.
            print("Binding the persistent tournament views failed:")
            traceback.print_exc()

    if not _champion_roles_flattened:
        try:
            await flatten_champion_roles()
            globals()["_champion_roles_flattened"] = True
        except Exception:
            print("Flattening the champion roles failed:")
            traceback.print_exc()

    if not match_tick.is_running():
        match_tick.start()
        print(f"Match loop ticking every {MATCH_TICK_SECONDS}s")

    if not tournament_tick.is_running():
        tournament_tick.start()
        print(f"Tournament scheduler ticking every "
              f"{TOURNAMENT_TICK_SECONDS}s")

    # on_ready fires again on every reconnect; only sync once per process.
    if _synced:
        return
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} slash command(s) globally "
              f"(may take up to an hour to show up)")
        _synced = True
    except Exception:
        print("Global slash command sync failed:")
        traceback.print_exc()
        return

    if HOME_GUILD is not None:
        # Only the home-guild commands are published here. The globals are
        # deliberately NOT copied across: a guild copy of a global command
        # shows up alongside the original, so every command would appear
        # twice in this one server.
        #
        # Guild commands cannot carry user-install or context metadata, so
        # the tree defaults come off while this sync runs.
        global_contexts = bot.tree.allowed_contexts
        global_installs = bot.tree.allowed_installs
        bot.tree.allowed_contexts = app_commands.AppCommandContext()
        bot.tree.allowed_installs = app_commands.AppInstallationType()
        try:
            guild_synced = await bot.tree.sync(guild=HOME_GUILD)
            print(f"Synced {len(guild_synced)} command(s) to guild {GUILD_ID}")
        except Exception:
            print(f"Home guild {GUILD_ID} command sync failed:")
            traceback.print_exc()
        finally:
            bot.tree.allowed_contexts = global_contexts
            bot.tree.allowed_installs = global_installs

MENTION_REPLY = (
    "<:razz_wave:1425152760889868298> Hey!! Type `/help` for a list of all "
    "the available commands!"
)

@bot.event
async def on_message(message):
    """Greet a bare mention, then hand every message to the commands.

    Defining on_message replaces the default one, which is what dispatches
    prefix commands -- so process_commands has to be called by hand.
    """
    if isinstance(message.channel, discord.Thread):
        await enforce_match_thread(message)

    if not message.author.bot and bot.user is not None:
        # Only a mention on its own -- the prefix with no command after it.
        # A reply carries a mention too, and so does any message that happens
        # to name the bot, and neither of those is a greeting.
        if re.fullmatch(rf"<@!?{bot.user.id}>", message.content.strip()):
            await message.reply(MENTION_REPLY, mention_author=False)
            return

    await bot.process_commands(message)

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    original = getattr(error, "original", error)
    traceback.print_exception(type(original), original, original.__traceback__)
    message = f"Something broke running that command: `{type(original).__name__}: {original}`"
    # A deferred interaction has to be answered with a followup.
    if ctx.interaction is not None and ctx.interaction.response.is_done():
        await ctx.followup.send(message)
    else:
        await ctx.send(message)

async def send_cup_leaderboard(ctx, index, date_text, *, todays_map=None):
    """Post one cup's leaderboard, or explain why it isn't there: the image
    card, or the embed without Pillow."""
    if card_render is not None:
        view, error = await build_cup_leaderboard_card_view(
            index, date_text, todays_map=todays_map)
        if view is None:
            await ctx.send(error)
            return
        view.message = await ctx.send(view=view, files=view_files(view))
        return

    leaderboard, map_id = await asyncio.gather(
        fetch_board(f"DailyCup_{index}"),
        get_cup_map_id(index, todays_map or {}),
    )
    if not leaderboard:
        await ctx.send(f"No leaderboard found for `DailyCup_{index}` ({date_text}).")
        return

    embed = await build_leaderboard_embed(
        leaderboard,
        title=f"🏆 Leaderboard — {date_text}",
        subtitle=f"Daily Cup #{index}",
        show_medals=True,
        show_country=True,
    )
    if embed is None:
        await ctx.send("The leaderboard came back empty.")
        return

    if map_id is not None:
        entry_count = embed.footer.text
        map_footer = f"Map ID: {map_id}"
        embed.set_footer(
            text=f"{entry_count}  ·  {map_footer}" if entry_count else map_footer
        )

    await ctx.send(embed=embed)

class AccountLinkView(OwnedView, discord.ui.View):
    def __init__(self, account_id, code, expires_at):
        super().__init__(timeout=900)
        self.universe = current_universe()
        self.bind_owner()
        self.account_id = account_id
        self.code = code
        self.expires_at = expires_at

        self.add_item(discord.ui.Button(
            label="Join Verification Game",
            style=discord.ButtonStyle.link,
            url=VERIFICATION_GAME_URL,
            emoji="▶️",
        ))

    @discord.ui.button(
        label="Confirm Verification",
        style=discord.ButtonStyle.success,
        emoji="✅",
    )
    @keeps_context
    async def confirm(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        if interaction.user.id != self.account_id:
            await interaction.response.send_message(
                "Only the user who created this code can confirm it.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        link_status, user_id = await fetch_linked_account(
            self.account_id, attempts=3
        )
        if user_id is None:
            if link_status == "error":
                message = (
                    "Couldn't read the linked-account datastore right now. "
                    "Please try again in a moment."
                )
            else:
                message = (
                    "Verification has not completed for your Discord account "
                    f"(`{self.account_id}`) yet. Enter the code in the "
                    "verification game, then try again."
                )
            await interaction.followup.send(
                message,
                ephemeral=True,
            )
            return

        await cancel_link_code_expiry(self.code)
        username = await fetch_username(user_id)
        account = f"**{username}**" if username else f"Roblox user `{user_id}`"
        self.clear_items()
        await interaction.edit_original_response(
            content=f"✅ Account linked successfully to {account}.",
            view=self,
        )

    @discord.ui.button(
        label="Regenerate Code",
        style=discord.ButtonStyle.secondary,
        emoji="🔄",
    )
    async def regenerate(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        if interaction.user.id != self.account_id:
            await interaction.response.send_message(
                "Only the user who created this code can regenerate it.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        status, code, expires_at = await create_link_code(
            self.account_id, previous_code=self.code
        )
        if status == "pending":
            await interaction.followup.send(
                "That code is still active. Enter it in the verification game "
                "before generating another one.",
                ephemeral=True,
            )
            return
        if (
            status not in ("created", "active")
            or code is None
            or expires_at is None
        ):
            await interaction.followup.send(
                "Couldn't generate a new code. Try again in a moment.",
                ephemeral=True,
            )
            return

        old_code = self.code
        self.code = code
        self.expires_at = expires_at
        if old_code != code:
            await cancel_link_code_expiry(old_code)
        await interaction.edit_original_response(
            content=link_code_message(code, expires_at), view=self
        )

def link_code_message(code, expires_at):
    return (
        "## Link your Roblox account\n"
        "Join the verification game and enter this code:\n\n"
        f"# `{code}`\n\n"
        f"Expires <t:{expires_at}:R> (<t:{expires_at}:T>).\n"
        "The code can only be regenerated after it is consumed or expires."
    )

@bot.hybrid_command(name="link", description="Link your Discord and Roblox accounts")
async def link_command(ctx):
    slash = ctx.interaction is not None
    if not VERIFICATION_GAME_URL:
        await ctx.send(
            "The verification game URL has not been configured yet.",
            ephemeral=slash,
        )
        return

    if slash:
        await ctx.defer(ephemeral=True)
    else:
        await ctx.defer()
    status, code, expires_at = await create_link_code(ctx.author.id)
    if (
        status not in ("created", "active")
        or code is None
        or expires_at is None
    ):
        await ctx.send(
            "Couldn't generate a link code. Try again in a moment.",
            ephemeral=slash,
        )
        return

    message = link_code_message(code, expires_at)
    view = AccountLinkView(ctx.author.id, code, expires_at)

    # Only a slash reply can be ephemeral. Invoked as !link or "@Razz link"
    # in a server, the code would be posted for everyone to see -- and anyone
    # could redeem it -- so it goes to DMs instead. Already in a DM, the
    # channel is private enough on its own.
    if slash or ctx.guild is None:
        await ctx.send(message, view=view, ephemeral=slash)
        return

    mention_author = discord.AllowedMentions(users=True)
    try:
        await ctx.author.send(message, view=view)
    except discord.Forbidden:
        await ctx.send(
            f"{ctx.author.mention} I can't DM you. Turn on **Privacy "
            "Settings → Direct Messages** for this server, or run `/link` "
            "instead — that one replies privately.",
            allowed_mentions=mention_author,
        )
        return

    await ctx.send(
        f"{ctx.author.mention} check your DMs for your link code.",
        allowed_mentions=mention_author,
    )

@bot.hybrid_command(description="Show a daily cup leaderboard by date or index")
@app_commands.describe(
    date="Cup date as DD/MM/YYYY. Defaults to today.",
    index="Daily Cup index",
)
async def cup(ctx, date: str = None, index: int = None):
    # The Roblox lookups take longer than the 3s interaction deadline.
    await ctx.defer()

    todays_map = await fetch_entry("TodaysMap") or {}
    current_index = todays_map.get("Index")

    if date is not None and index is not None:
        await ctx.send("Choose either a date or an index, not both.")
        return

    # Keep prefix usage convenient: `!cup 123` means index 123, while slash
    # commands also expose a dedicated integer `index` option.
    if date is not None:
        try:
            index = int(date.strip())
        except ValueError:
            pass
        else:
            date = None

    if index is not None:
        if index < 0:
            await ctx.send("Cup index must be zero or greater.")
            return

        if isinstance(current_index, int):
            cup_date = cup_day_today() + timedelta(days=index - current_index)
            date_text = f"{cup_date:%d/%m/%Y}"
        else:
            date_text = f"Index {index}"

        await send_cup_leaderboard(
            ctx, index, date_text, todays_map=todays_map
        )
        return

    if date is not None:
        target = parse_cup_date(date)
        if target is None:
            await ctx.send("Date must look like `DD/MM/YYYY` — e.g. `10/08/2026`.")
            return
        if not isinstance(current_index, int):
            await ctx.send("Can't reach past cups: TodaysMap has no index.")
            return

        # The index advances by one per cup day, so counting days back from
        # today's index lands on that day's cup.
        days_back = (cup_day_today() - target).days
        if days_back < 0:
            await ctx.send(f"`{target:%d/%m/%Y}` is in the future.")
            return

        index = current_index - days_back
        if index < 0:
            await ctx.send(
                f"No cup on `{target:%d/%m/%Y}` — that's before the first one."
            )
            return

        await send_cup_leaderboard(
            ctx, index, f"{target:%d/%m/%Y}", todays_map=todays_map
        )
        return

    if current_index is None:
        await ctx.send("No daily cup index set, so there's no leaderboard to show.")
        return

    await send_cup_leaderboard(
        ctx, current_index, get_todays_date(), todays_map=todays_map
    )

@bot.hybrid_command(name="maps", description="Show a player's public community maps")
@app_commands.describe(username="Roblox username. Uses your linked account if omitted.")
async def maps_command(ctx, username: str = None):
    await ctx.defer()

    user_id, canonical = await resolve_command_user(ctx, username)
    if user_id is None:
        return

    include_hidden = shows_hidden_maps(ctx.channel)
    view = await build_created_maps_view(
        user_id, canonical, include_hidden=include_hidden
    )
    if view is None:
        await ctx.send(no_maps_message(canonical, include_hidden))
        return

    view.message = await ctx.send(view=view, files=view_files(view))

@bot.hybrid_command(name="medals", description="Show the daily cups a player earned medals in")
@app_commands.describe(username="Roblox username. Uses your linked account if omitted.")
async def medals_command(ctx, username: str = None):
    await ctx.defer()

    user_id, canonical = await resolve_command_user(ctx, username)
    if user_id is None:
        return

    view = await build_medals_view(user_id, canonical)
    if view is None:
        await ctx.send(f"**{canonical}** hasn't earned any daily cup medals.")
        return

    view.message = await ctx.send(view=view, files=view_files(view))

def achievement_leaderboard_rows(guild, rules):
    """Members ranked by how many configured achievement roles they hold.

    Counted from the roles rather than re-checked against Roblox: a badge
    condition costs one request per badge per player, which a whole server
    would multiply into thousands. /sync is what keeps the roles honest.
    """
    role_ids = {
        role_id for rule in rules
        if (role_id := rule_role_id(rule)) is not None
        and guild.get_role(role_id) is not None
    } - SYNC_CATEGORY_ROLE_IDS
    if not role_ids:
        return []

    rows = []
    for member in guild.members:
        if member.bot:
            continue
        earned = sum(1 for role in member.roles if role.id in role_ids)
        if earned:
            rows.append({
                # A mention rather than the name: Discord renders it as a
                # pill, and one inside an embed never notifies anyone.
                "Name": f"<@{member.id}>",
                "Value": earned,
                "Sort": member.display_name.lower(),
                # For the image card, which shows the name and avatar.
                "Member": member,
            })
    rows.sort(key=lambda row: (-row["Value"], row["Sort"]))
    return rows

async def build_leaderboard_reply(target, guild=None):
    """Resolve a leaderboard target to (embed, error text).

    Shared by the slash command and the prefix group so the two renderings
    of the same board can't drift apart.
    """
    target = drop_map_prefix(target)
    selected = target.strip().lower()

    if selected == "achievements":
        # The roles it counts exist in one server, so the board does too.
        if not in_home_guild(guild):
            return None, "The achievements leaderboard only exists in the home server."

        rules = visible_achievement_rules(await fetch_role_rules(guild.id))
        rows = achievement_leaderboard_rows(guild, rules)
        if not rows:
            return None, "Nobody has earned an achievement role yet."

        embed = await build_leaderboard_embed(
            rows,
            title="💎 Achievements Leaderboard",
            # One line per row rather than two inline fields: a mention pill
            # renders the whole display name and can't be shortened, so a long
            # one would wrap the Player column away from the values beside it.
            # On one line a wrap keeps the count attached to its player.
            style="list",
            subtitle=f"{guild.name}  ·  Achievements",
            show_medals=False,
            show_country=False,
            value_name="Achievements",
            value_formatter=format_number,
        )
        if embed is None:
            return None, "Nobody has earned an achievement role yet."
        return embed, None

    global_leaderboard = GLOBAL_LEADERBOARDS.get(selected)
    if global_leaderboard is not None:
        scope, title, value_name = global_leaderboard
        leaderboard = await fetch_ordered_leaderboard(
            datastore="Data", scope=scope, limit=MAX_LEADERBOARD_ROWS
        )
        embed = None
        if leaderboard:
            embed = await build_leaderboard_embed(
                leaderboard,
                title=f"🏆 {title} Leaderboard",
                subtitle=f"Data · {scope}",
                show_medals=False,
                show_country=False,
                value_name=value_name,
                value_formatter=format_number,
            )
        if embed is None:
            return None, f"No entries found for the **{title}** leaderboard."
        return embed, None

    if not clean_map_reference(selected).isdigit():
        return await build_official_leaderboard_reply(target)
    map_id = int(clean_map_reference(selected))

    maps_by_id = await get_community_maps()
    if not maps_by_id:
        return None, "Failed to fetch the community map list."

    entry = maps_by_id.get(map_id)
    if entry is None:
        return None, f"No community map with ID `{map_id}`."

    embed = await build_map_leaderboard_embed(
        map_id, entry.get("Name") or "Unnamed Map"
    )
    if embed is None:
        key = MAP_LEADERBOARD_KEY.format(id=map_id)
        return None, f"No leaderboard found for `{key}`."
    return embed, None

async def build_official_leaderboard_reply(target):
    """An official map's board, by name, as (embed, error text)."""
    resolved = await resolve_map_board(target)
    if resolved is None:
        return None, ("Choose a map ID or name, `wins`, `medals`, `creators`, "
                      "or `achievements`.")
    _, key, _, rows = resolved
    if not rows:
        return None, f"No leaderboard found for `{key}`."
    embed = await build_leaderboard_embed(
        rows, title=f"🏆 {key}", subtitle="Official map",
    )
    if embed is None:
        return None, f"No leaderboard found for `{key}`."
    return embed, None

async def build_official_leaderboard_card_reply(target):
    """The image version of build_official_leaderboard_reply."""
    resolved = await resolve_map_board(target)
    if resolved is None:
        return None, ("Choose a map ID or name, `wins`, `medals`, `creators`, "
                      "or `achievements`.")
    _, key, _, rows = resolved
    if not rows:
        return None, f"No leaderboard found for `{key}`."
    name = key
    view = await build_leaderboard_card_view(
        rows,
        title=name,
        subtitle="Official map · Leaderboard",
        footer=card_timestamp(),
        shown_title=f"{name} · Official map",
        medals=False,
    )
    if view is None:
        return None, f"No leaderboard found for `{key}`."
    return view, None

async def build_leaderboard_card_reply(target, guild=None):
    """The image version of build_leaderboard_reply: (view, error text)."""
    target = drop_map_prefix(target)
    selected = target.strip().lower()
    if selected == "achievements":
        return await build_achievement_leaderboard_card_view(guild)
    if selected in GLOBAL_LEADERBOARDS:
        return await build_global_leaderboard_card_view(selected)
    if not clean_map_reference(selected).isdigit():
        return await build_official_leaderboard_card_reply(target)
    map_id = int(clean_map_reference(selected))
    maps_by_id = await get_community_maps()
    if not maps_by_id:
        return None, "Failed to fetch the community map list."
    entry = maps_by_id.get(map_id)
    if entry is None:
        return None, f"No community map with ID `{map_id}`."
    view = await build_map_leaderboard_card_view(entry)
    if view is None:
        return None, f"No leaderboard found for `{MAP_LEADERBOARD_KEY.format(id=map_id)}`."
    return view, None

@bot.tree.command(
    name="leaderboard",
    description="Show a map, wins, medals, creators or achievements leaderboard",
)
@app_commands.describe(
    target="Community map ID, official map name, wins, medals, creators, or achievements"
)
async def leaderboard_slash_command(interaction: discord.Interaction, target: str):
    await interaction.response.defer()
    if card_render is not None:
        view, error = await build_leaderboard_card_reply(target, interaction.guild)
        if view is None:
            await interaction.followup.send(error)
            return
        view.message = await interaction.followup.send(
            view=view, files=view_files(view), wait=True)
        return
    embed, error = await build_leaderboard_reply(target, interaction.guild)
    if error:
        await interaction.followup.send(error)
        return
    await interaction.followup.send(embed=embed)

# Prefix-only, so the admin `remove` subcommand never reaches anyone's slash
# list. The slash command above stays a plain command, unchanged by the group.
@bot.group(name="leaderboard", invoke_without_command=True)
async def leaderboard_command(ctx, *, target: str):
    """Show a map, wins, medals, creators or achievements leaderboard."""
    if card_render is not None:
        async with ctx.typing():
            view, error = await build_leaderboard_card_reply(target, ctx.guild)
        if view is None:
            await ctx.send(error)
            return
        view.message = await ctx.send(view=view, files=view_files(view))
        return
    async with ctx.typing():
        embed, error = await build_leaderboard_reply(target, ctx.guild)
    if error:
        await ctx.send(error)
        return
    await ctx.send(embed=embed)

async def build_map_view(entry, parent=None, view_class=None):
    """The map image card, or the text card without Pillow. view_class is
    a MapView subclass for the text card."""
    if card_render is not None and view_class is None:
        return await build_map_card_view(entry, parent=parent)
    return await build_map_text_view(entry, parent=parent, view_class=view_class)

async def build_map_text_view(entry, parent=None, view_class=None):
    """Resolve a map's creator and wrap it in a card."""
    creator_id = entry.get("Creator")
    creator = await fetch_username(creator_id) if creator_id else None
    if creator:
        creator_text = f"@{creator}"
    elif creator_id:
        creator_text = f"User {creator_id}"
    else:
        creator_text = "Unknown"

    headshot = None
    if creator_id:
        headshot = (await fetch_headshots([creator_id])).get(creator_id)

    return (view_class or MapView)(
        entry, headshot=headshot, creator_text=creator_text,
        creator_id=creator_id, creator_name=creator, parent=parent,
        thumbnail=await fetch_map_thumbnail(entry),
    )

@bot.hybrid_command(
    name="map",
    description="Show a community map by ID, or search public maps by name",
)
@app_commands.describe(query="A map ID, or part of a map name")
async def map_command(ctx, *, query: str):
    await ctx.defer()

    maps_by_id = await get_community_maps()
    if not maps_by_id:
        await ctx.send("Failed to fetch the community map list.")
        return

    cleaned = query.strip()

    if cleaned.isdigit():
        entry = maps_by_id.get(int(cleaned))
        if entry is None:
            await ctx.send(f"No community map with ID `{cleaned}`.")
            return
        view = await build_map_view(entry)
        view.message = await ctx.send(view=view, files=view_files(view))
        return

    matches = search_public_maps(maps_by_id, cleaned)
    if not matches:
        await ctx.send(f"No public maps found for **{cleaned}**.")
        return

    if len(matches) == 1:
        view = await build_map_view(matches[0])
        view.message = await ctx.send(view=view, files=view_files(view))
        return

    view = await build_map_search_view(cleaned, matches)
    view.message = await ctx.send(view=view, files=view_files(view))

@bot.hybrid_command(name="profile", description="Show a player's profile")
@app_commands.describe(username="Roblox username. Uses your linked account if omitted.")
async def profile_command(ctx, username: str = None):
    await ctx.defer()

    user_id, canonical = await resolve_command_user(ctx, username)
    if user_id is None:
        return

    view = await build_profile_view(user_id, canonical, guild=ctx.guild)
    if view is None:
        await ctx.send(f"No game data saved for **{canonical}**.")
        return

    view.message = await ctx.send(view=view, files=view_files(view))

@bot.command(name="testprofile", hidden=True)
@commands.is_owner()
async def test_profile_card(ctx, username: str = None, effect: str = None):
    """Owner-only preview of the image profile card, before /profile uses it.

    `!testprofile [username|me] [effect|none]`. The effect is
    their equipped one unless named: any ezVisualz preset (RainbowStroke,
    GoldStroke, ...). `!testprofile me list` lists the presets.
    """
    if card_render is None:
        await ctx.send("Image cards need Pillow — run `!restart` to install it.")
        return
    if effect and effect.lower() == "list":
        await ctx.send("Presets: " + ", ".join(f"`{n}`" for n in username_effects.PRESET_NAMES))
        return
    if effect and effect.lower() != "none" and username_effects.resolve_effect(effect) is None:
        await ctx.send(f"No preset called `{effect}` — `!testprofile me list` shows them.")
        return

    async with ctx.typing():
        lookup = None if username in (None, "me") else username
        user_id, canonical = await resolve_command_user(ctx, lookup)
        if user_id is None:
            return

        view = await build_profile_card_view(
            user_id, canonical, guild=ctx.guild,
            # "none" can't match a preset, so it shows the still card.
            effect_name=effect,
        )
        if view is None:
            await ctx.send(f"No game data saved for **{canonical}**.")
            return

    view.message = await ctx.send(view=view, files=view.card_files())

CLEAR_BACKGROUND_WORDS = {"none", "clear", "reset", "off", "default"}
MAP_AUTOCOMPLETE_LIMIT = 25

def find_public_map(maps_by_id, query):
    """A public map by ID or best name match, or None."""
    cleaned = query.strip()
    if cleaned.isdigit():
        entry = maps_by_id.get(int(cleaned))
        return entry if entry and entry.get("Privacy") == "Public" else None
    matches = search_public_maps(maps_by_id, cleaned, limit=1)
    return matches[0] if matches else None

@bot.hybrid_command(
    name="background",
    description="Use a map's thumbnail as your profile card background",
)
@app_commands.describe(
    query="A public map's ID or name. Leave it out to go back to your chat color.",
)
@app_commands.rename(query="map")
async def background_command(ctx, *, query: str = None):
    """Set your profile card background to a public map's thumbnail.

    `!background <map>` to pick one, `!background` alone to go back to
    your Roblox chat colour.
    """
    await ctx.defer()

    user_id = await fetch_linked_user_id(ctx.author.id)
    if user_id is None:
        await ctx.send(
            "Link your Roblox account with `/link` first — the background "
            "belongs to your player profile."
        )
        return

    if not query or query.strip().lower() in CLEAR_BACKGROUND_WORDS:
        if not await clear_profile_background(user_id):
            await ctx.send("Couldn't reset your background right now. Try again in a bit.")
            return
        await ctx.send(view=simple_card(
            "Your profile card is back to your Roblox chat color.",
            heading="🎨 Background reset",
        ))
        return

    maps_by_id = await get_community_maps()
    if not maps_by_id:
        await ctx.send("Failed to fetch the community map list.")
        return

    entry = find_public_map(maps_by_id, query)
    if entry is None:
        await ctx.send(f"No public map found for **{discord.utils.escape_markdown(query.strip())}**.")
        return

    name = entry.get("Name") or f"Map {entry.get('Id')}"
    thumbnail = await fetch_map_thumbnail(entry)
    if not thumbnail:
        await ctx.send(f"**{name}** has no thumbnail to use as a background.")
        return

    if not await save_profile_background(user_id, entry["Id"]):
        await ctx.send("Couldn't save your background right now. Try again in a bit.")
        return

    view = discord.ui.LayoutView()
    container = discord.ui.Container(accent_colour=PROFILE_COLOR)
    container.add_item(discord.ui.TextDisplay(
        f"## 🖼️ Background set\n"
        f"Your profile card now uses **{name}** (`{entry['Id']}`).\n"
        f"-# Run `/background` with no map to go back to your chat color."
    ))
    gallery = discord.ui.MediaGallery()
    gallery.add_item(media=thumbnail, description=name)
    container.add_item(gallery)
    view.add_item(container)
    await ctx.send(view=view)

@background_command.autocomplete("query")
async def background_map_autocomplete(interaction, current: str):
    # Autocomplete has ~3s to answer, so it only reads an index that's
    # already loaded, and starts loading one for the next keystroke.
    cached = _maps_cache.get(current_universe())
    if not cached:
        asyncio.create_task(get_community_maps())
        return []
    current = current.strip()
    if not current:
        return []
    matches = search_public_maps(cached["by_id"], current, limit=MAP_AUTOCOMPLETE_LIMIT)
    return [
        app_commands.Choice(
            name=f"{entry.get('Name') or 'Unnamed'} · {entry['Id']}"[:100],
            value=str(entry["Id"]),
        )
        for entry in matches
    ]

def public_maps(maps_by_id):
    return [m for m in maps_by_id.values() if m.get("Privacy") == "Public"]

class RandomMapView(MapView):
    """A map card with a Reroll button that swaps in another random map."""

    def __init__(self, entry, **kwargs):
        super().__init__(entry, **kwargs)
        button = discord.ui.Button(
            label="Reroll", style=discord.ButtonStyle.primary, emoji="🎲",
        )
        button.callback = self.reroll

        container = self.children[0]
        rows = [c for c in container.children
                if isinstance(c, discord.ui.ActionRow)]
        if rows and len(rows[-1].children) < 5:
            rows[-1].add_item(button)
        else:
            row = discord.ui.ActionRow()
            row.add_item(button)
            container.add_item(row)

    @keeps_context
    async def reroll(self, interaction):
        await interaction.response.defer()
        view = await build_random_map_text_view(exclude=self.entry.get("Id"))
        if view is None:
            await interaction.followup.send(
                "There are no other public maps to roll.", ephemeral=True
            )
            return
        view.message = interaction.message
        await show_card(interaction, view)

async def build_random_map_view(exclude=None):
    """A card for one public map, every map equally likely: the image card
    with Reroll, or the text one without Pillow."""
    if card_render is not None:
        return await build_random_map_card_view(exclude=exclude)
    return await build_random_map_text_view(exclude=exclude)

async def build_random_map_text_view(exclude=None):
    """A card for one public map, every map equally likely."""
    maps_by_id = await get_community_maps()
    if not maps_by_id:
        return None
    pool = [m for m in public_maps(maps_by_id) if m.get("Id") != exclude]
    if not pool:
        return None
    entry = secrets.choice(pool)
    return await build_map_view(entry, view_class=RandomMapView)

class RandomMapCardView(MapCardView):
    """The image map card with RandomMapView's Reroll button.

    /randommap's card; RandomMapView is the fallback without Pillow.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        button = discord.ui.Button(
            label="Reroll", style=discord.ButtonStyle.primary, emoji="🎲",
        )
        button.callback = self.reroll

        last = self.children[-1] if self.children else None
        if isinstance(last, discord.ui.ActionRow) and len(last.children) < 5:
            last.add_item(button)
        else:
            row = discord.ui.ActionRow()
            row.add_item(button)
            self.add_item(row)

    @keeps_context
    async def reroll(self, interaction):
        await interaction.response.defer()
        view = await build_random_map_card_view(exclude=self.entry.get("Id"))
        if view is None:
            await interaction.followup.send(
                "There are no other public maps to roll.", ephemeral=True
            )
            return
        view.message = interaction.message
        await show_card(interaction, view)

async def build_random_map_card_view(exclude=None):
    """The image version of build_random_map_view."""
    maps_by_id = await get_community_maps()
    if not maps_by_id:
        return None
    pool = [m for m in public_maps(maps_by_id) if m.get("Id") != exclude]
    if not pool:
        return None
    return await build_map_card_view(secrets.choice(pool), view_class=RandomMapCardView)

@bot.hybrid_command(name="randommap", description="Show a random public community map")
async def randommap_command(ctx):
    await ctx.defer()
    view = await build_random_map_view()
    if view is None:
        await ctx.send("Failed to fetch the community map list.")
        return
    view.message = await ctx.send(view=view, files=view_files(view))

async def fetch_compare_stats(user_id):
    """The numbers /compare lines up, or None when there's no saved data."""
    entry, wins = await asyncio.gather(
        fetch_entry(str(user_id), datastore="Main_Data"),
        fetch_ordered_entry(str(user_id), datastore="Data", scope="Wins"),
    )
    if not entry:
        return None
    data = entry.get("Data") if isinstance(entry, dict) else None
    data = data if isinstance(data, dict) else {}

    stats = {
        "👑 Wins": wins,
        "⚡ Win streak": dig(data, "Stats", "WinStreak", default=0),
        "⭐ Stars": data.get("Stars") or 0,
        "🌟 All-time stars": dig(data, "Stats", "AllTimeStars", default=0),
    }
    for i, tier in enumerate(MEDAL_TIERS):
        medals = dig(data, "Medals", tier, default=[]) or []
        stats[f"{get_medal_emoji(i)} {tier} medals"] = len(medals)
    return stats

@bot.hybrid_command(name="compare", description="Compare two players' stats side by side")
@app_commands.describe(
    player1="Roblox username",
    player2="Roblox username. Uses your linked account if omitted.",
)
async def compare_command(ctx, player1: str, player2: str = None):
    await ctx.defer()

    first_id, first = await resolve_command_user(ctx, player1)
    if first_id is None:
        return
    second_id, second = await resolve_command_user(ctx, player2)
    if second_id is None:
        return
    if first_id == second_id:
        await ctx.send("Pick two different players to compare.")
        return

    if card_render is not None:
        view, missing = await build_compare_card_view(first_id, first, second_id, second)
        if view is None:
            await ctx.send(f"No game data saved for **{'** or **'.join(missing)}**.")
            return
        view.message = await ctx.send(view=view, files=view_files(view))
        return

    first_stats, second_stats = await asyncio.gather(
        fetch_compare_stats(first_id), fetch_compare_stats(second_id),
    )
    missing = [name for name, stats in ((first, first_stats),
                                        (second, second_stats))
               if stats is None]
    if missing:
        await ctx.send(f"No game data saved for **{'** or **'.join(missing)}**.")
        return

    first_leads = second_leads = 0
    lines = []
    for label, a in first_stats.items():
        b = second_stats[label]
        # Wins can be unreadable on its own; don't call that a loss.
        if a is None or b is None:
            a_text = format_number(a) if a is not None else "?"
            b_text = format_number(b) if b is not None else "?"
            lines.append(f"{label}\n-# {first}: {a_text}  ·  {second}: {b_text}")
            continue
        a_text, b_text = format_number(a), format_number(b)
        if a > b:
            first_leads += 1
            a_text = f"**{a_text}** 🏆"
        elif b > a:
            second_leads += 1
            b_text = f"**{b_text}** 🏆"
        lines.append(f"{label}\n-# {first}: {a_text}  ·  {second}: {b_text}")

    if first_leads > second_leads:
        verdict = f"**{first}** leads {first_leads}–{second_leads}"
    elif second_leads > first_leads:
        verdict = f"**{second}** leads {second_leads}–{first_leads}"
    else:
        verdict = f"Dead even, {first_leads}–{second_leads}"

    await ctx.send(view=simple_card(
        "\n".join(lines) + f"\n\n{verdict}",
        heading=f"⚔️ {first} vs {second}",
    ))

class CompareCardView(CardView):
    """Two players' stats side by side as a rendered versus card.

    /compare's card; the text card is the fallback without Pillow.
    """

    def __init__(self, card_image, *, extension, first, second, parent=None,
                 timeout=MAP_VIEW_TIMEOUT):
        super().__init__(parent=parent, timeout=timeout)
        self.card_image = card_image
        # png, or webp when a username effect plays.
        self.filename = f"versus.{extension}"
        gallery = discord.ui.MediaGallery()
        gallery.add_item(media=f"attachment://{self.filename}",
                         description=f"{first} vs {second}")
        self.add_item(gallery)
        back = self.make_back_button()
        if back is not None:
            row = discord.ui.ActionRow()
            row.add_item(back)
            self.add_item(row)

    def card_files(self):
        return [discord.File(io.BytesIO(self.card_image), filename=self.filename)]

async def compare_card_player(user_id, username, stats, effect_name=None):
    """render_versus_card's dict for one player: their compare stats in
    card order, and the profile card's avatar, background and effect."""
    avatar_png, background_png, equipped = await asyncio.gather(
        fetch_avatar_png(user_id), fetch_profile_background_png(user_id),
        fetch_equipped_username_effect(user_id),
    )
    return dict(
        username=username, avatar_png=avatar_png, background_png=background_png,
        # fetch_compare_stats lists them in the card's row order.
        stats=tuple(stats.values()),
        effect=username_effects.resolve_effect(effect_name or equipped),
    )

async def build_compare_card_view(first_id, first, second_id, second, *, effect_name=None):
    """The versus card for two players, or the names without saved data."""
    first_stats, second_stats = await asyncio.gather(
        fetch_compare_stats(first_id), fetch_compare_stats(second_id),
    )
    missing = [name for name, stats in ((first, first_stats), (second, second_stats))
               if stats is None]
    if missing:
        return None, missing
    left, right = await asyncio.gather(
        compare_card_player(first_id, first, first_stats, effect_name),
        compare_card_player(second_id, second, second_stats, effect_name),
    )
    image, extension = await asyncio.to_thread(card_render.render_versus_card,
                                               left=left, right=right)
    return CompareCardView(image, extension=extension, first=first, second=second), []

def describe_command(command, prefix):
    usage = f"{prefix}{command.qualified_name}"
    # usage="" hides arguments the slash form doesn't take, for commands whose
    # prefix half accepts more than the app command does.
    signature = command.usage if command.usage is not None else command.signature
    if signature:
        usage += f" {signature}"
    summary = command.description or command.short_doc or ""
    line = f"`{usage}`"
    if summary:
        line += f"\n-# {summary}"
    return line

def visible_commands(include_admin):
    """Everything worth listing, split into player and admin commands.

    The !dev_ twins are left out entirely -- they mirror commands already
    listed and only differ in which universe they hit.
    """
    players, admin = [], []
    for command in bot.commands:
        if command.name.startswith("dev_"):
            continue
        # Every admin command is registered hidden.
        (admin if command.hidden else players).append(command)

    players.sort(key=lambda c: c.qualified_name)
    admin.sort(key=lambda c: c.qualified_name)
    return players, (admin if include_admin else [])

def build_help_view(heading, subtitle, commands_list, prefix):
    container = discord.ui.Container(accent_colour=PROFILE_COLOR)
    container.add_item(discord.ui.TextDisplay(f"## {heading}\n-# {subtitle}"))
    container.add_item(discord.ui.Separator())
    container.add_item(discord.ui.TextDisplay(
        "\n".join(describe_command(c, prefix) for c in commands_list)
    ))

    note = dev_universe_note()
    if note:
        container.add_item(discord.ui.TextDisplay(note))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(container)
    return view

@bot.hybrid_command(name="help", description="List everything this bot can do")
async def help_command(ctx):
    players, admin = visible_commands(ctx.author.id == ADMIN_USER_ID)

    await ctx.send(view=build_help_view(
        "📖 Commands", f"{len(players)} available", players, "/",
    ))

    if not admin:
        return

    # The admin list goes out privately, so running /help in a public channel
    # never advertises it.
    admin_view = build_help_view(
        "🔧 Admin commands",
        "prefix only, and only you can run them",
        admin, "!",
    )
    if ctx.interaction is not None:
        await ctx.send(view=admin_view, ephemeral=True)
        return
    try:
        await ctx.author.send(view=admin_view)
    except discord.HTTPException:
        # DMs closed; better in-channel than not at all.
        await ctx.send(view=admin_view)

# /sync answers with a rendered "Profile synced" card: the linked accounts
# and the achievements the sync unlocked or took away. Off until the image
# cards go live; !testsync previews it without touching anyone's roles.
SYNC_RESULT_CARD = True
SYNC_CARD_FILENAME = "sync"

async def sync_achievement_items(guild, rules, roles):
    """The roles a sync changed as the badges card's items: a badge rule's
    role shows the badge (round), a map rule's the map (square), with the
    same names and art as on /achievements. A role with neither falls back
    to its own icon, or a placeholder in its colour."""
    if not roles:
        return []
    by_role = {}
    for rule in rules:
        role_id = rule_role_id(rule)
        if role_id is not None and rule.get("type") in ("badge", "map"):
            by_role.setdefault(role_id, rule)
    wants_badges = any(by_role.get(role.id, {}).get("type") == "badge" for role in roles)
    wants_maps = any(by_role.get(role.id, {}).get("type") == "map" for role in roles)
    badges, maps_by_id = await asyncio.gather(
        fetch_universe_badges() if wants_badges else asyncio.sleep(0, []),
        get_community_maps() if wants_maps else asyncio.sleep(0, {}),
    )
    badges_by_id = {badge["id"]: badge for badge in badges or ()}
    colors = card_render.BADGE_COLORS
    items = []
    for index, role in enumerate(roles):
        rule = by_role.get(role.id) or {}
        color = (f"#{role.colour.value:06X}" if role.colour.value
                 else colors[index % len(colors)])
        item = {"name": role.name, "color": color, "circle": True, "role": role}
        if rule.get("type") == "badge":
            badge = badges_by_id.get(rule.get("value"))
            item.update(kind="badge", key=rule.get("value"),
                        name=badge_display_name(badge) if badge else role.name)
        elif rule.get("type") == "map":
            try:
                map_id = int(rule.get("value"))
            except (TypeError, ValueError):
                map_id = None
            item.update(kind="map", key=map_id, circle=False,
                        entry=(maps_by_id or {}).get(map_id))
        else:
            item.update(kind="role", icon_png=None)
        items.append(item)
    await load_badge_card_icons([item for item in items if item["kind"] != "role"])

    async def role_icon(item):
        icon = item["role"].icon
        if item.get("icon_png") is None and icon is not None:
            try:
                item["icon_png"] = await icon.read()
            except discord.HTTPException:
                pass

    await asyncio.gather(*(role_icon(item) for item in items))
    for item in items:
        del item["role"]
    return items

class SyncCardView(CardView):
    """/sync's outcome as the rendered "Profile synced" card."""

    def __init__(self, card_image, *, extension="png", description, note=None):
        super().__init__(timeout=None)
        self.card_image = card_image
        # png, or webp when the Roblox name's username effect plays.
        self.filename = f"{SYNC_CARD_FILENAME}.{extension}"
        gallery = discord.ui.MediaGallery()
        gallery.add_item(media=f"attachment://{self.filename}", description=description)
        self.add_item(gallery)
        if note:
            self.add_item(discord.ui.TextDisplay(note))

    def card_files(self):
        return [discord.File(io.BytesIO(self.card_image), filename=self.filename)]

async def build_sync_card_view(member, roblox_id, rules, added, removed, blocked, *,
                               note=None, effect_name=None):
    """The sync card for what sync_member_roles returned, or None when it
    can't be drawn (the caller falls back to the text card). The Roblox
    name plays its equipped username effect; effect_name forces one, or
    "none" none, for previews."""
    try:
        (name, avatar_png, background_png, equipped, discord_avatar,
         unlocked, taken) = await asyncio.gather(
            fetch_username(roblox_id), fetch_avatar_png(roblox_id),
            fetch_profile_background_png(roblox_id),
            fetch_equipped_username_effect(roblox_id),
            member.display_avatar.replace(size=256, static_format="png").read(),
            sync_achievement_items(member.guild, rules, added),
            sync_achievement_items(member.guild, rules, removed),
        )
        image, extension = await asyncio.to_thread(
            card_render.render_sync_card,
            discord_name=member.name, discord_avatar_png=discord_avatar,
            roblox_name=name or str(roblox_id), roblox_avatar_png=avatar_png,
            background_png=background_png, unlocked=unlocked, removed=taken,
            effect=username_effects.resolve_effect(effect_name or equipped),
        )
    except Exception:
        print(f"sync card for {member.id} failed:")
        traceback.print_exc()
        return None
    lines = [note] if note else []
    if blocked:
        lines.append(f"-# ⚠️ {len(blocked)} role(s) I can't manage: "
                     + ", ".join(f"`{r}`" for r in blocked))
    extra = dev_universe_note()
    if extra:
        lines.append(extra)
    return SyncCardView(image, extension=extension,
                        description=f"{member.name} synced with {name or roblox_id}",
                        note="\n".join(lines) or None)

@bot.command(name="testsync", hidden=True)
@commands.is_owner()
async def test_sync_card(ctx, member: str = None, *options: str):
    """Owner-only preview of the sync card, here, pinging nobody and
    changing no roles. `!testsync [member|me] [demo] [effect|none]`: what a
    sync would do for them right now; with demo, as if it unlocked every
    achievement role they hold and took one away, to show the grid. Their
    Roblox name plays its equipped username effect unless one is named
    (or none), as !testprofile."""
    if card_render is None:
        await ctx.send("Image cards need Pillow — run `!restart` to install it.")
        return
    if ctx.guild is None:
        await ctx.send("This only works inside a server.")
        return
    demo = any(option.lower() == "demo" for option in options)
    effect = next((option for option in options if option.lower() != "demo"), None)
    if effect and effect.lower() != "none" and username_effects.resolve_effect(effect) is None:
        await ctx.send(f"No preset called `{effect}` — `!testprofile me list` shows them.")
        return
    async with ctx.typing():
        target = ctx.guild.get_member(ctx.author.id) or ctx.author
        if member not in (None, "me"):
            found = await find_discord_user(ctx, member)
            target = ctx.guild.get_member(found.id) if found is not None else None
            if target is None:
                await ctx.send(f"Couldn't find `{member}` in this server.")
                return
        roblox_id = await fetch_linked_user_id(target.id)
        if roblox_id is None:
            await ctx.send(f"**{target}** hasn't linked a Roblox account.")
            return
        rules = await fetch_role_rules(ctx.guild.id)
        if demo:
            governed = {rule_role_id(rule) for rule in rules
                        if rule.get("type") in ("badge", "map")}
            held = [role for role in target.roles
                    if role.id in governed and role.id not in SYNC_CATEGORY_ROLE_IDS]
            if not held:
                held = [role for role_id in governed
                        if role_id and (role := ctx.guild.get_role(role_id))][:3]
            added, removed, blocked = held[1:] or held, held[:1], []
            note = "-# Preview — made-up changes, no roles touched."
        else:
            added, removed, blocked = await sync_member_roles(
                target, roblox_id, rules, map_cache={}, apply=False)
            note = "-# Preview — what a sync would do, no roles touched."
        view = await build_sync_card_view(target, roblox_id, rules, added, removed,
                                          blocked, note=note, effect_name=effect)
        if view is None:
            await ctx.send("Couldn't render the sync card — the log has why.")
            return
    view.message = await ctx.send(view=view, files=view.card_files(),
                                  allowed_mentions=SILENT)

def summarize_sync(added, removed, blocked):
    lines = []
    if added:
        lines.append("➕ " + ", ".join(r.mention for r in added))
    if removed:
        lines.append("➖ " + ", ".join(r.mention for r in removed))
    if not lines:
        lines.append("-# Already up to date — nothing changed.")
    if blocked:
        lines.append(f"-# ⚠️ {len(blocked)} role(s) I can't manage: "
                     + ", ".join(f"`{r}`" for r in blocked))
    return "\n".join(lines)

async def sync_member_card(member, viewer_id, rules, map_cache=None):
    """Sync one member's roles and return the card describing the outcome."""
    roblox_id = await fetch_linked_user_id(member.id)
    if roblox_id is None:
        who = "You haven't" if member.id == viewer_id else f"**{member}** hasn't"
        return simple_card(
            f"{who} linked a Roblox account. Use `/link` first.",
            colour=discord.Color.greyple(),
        )

    try:
        added, removed, blocked = await sync_member_roles(
            member, roblox_id, rules,
            map_cache=map_cache if map_cache is not None else {},
        )
    except discord.Forbidden:
        return simple_card(
            "I don't have permission to edit those roles.",
            colour=discord.Color.red(),
        )

    if SYNC_RESULT_CARD and card_render is not None:
        view = await build_sync_card_view(member, roblox_id, rules, added, removed, blocked)
        if view is not None:
            return view

    name, headshots = await asyncio.gather(
        fetch_username(roblox_id), fetch_headshots([roblox_id])
    )
    heading = (f"## 🔄 Roles synced\n"
               f"{member.mention}  ·  🎮 **{name or roblox_id}**")

    container = discord.ui.Container(accent_colour=PROFILE_COLOR)
    headshot = headshots.get(roblox_id)
    if headshot:
        container.add_item(discord.ui.Section(
            discord.ui.TextDisplay(heading),
            accessory=discord.ui.Thumbnail(media=headshot),
        ))
    else:
        container.add_item(discord.ui.TextDisplay(heading))

    container.add_item(discord.ui.Separator())
    container.add_item(discord.ui.TextDisplay(
        summarize_sync(added, removed, blocked)
    ))

    note = dev_universe_note()
    if note:
        container.add_item(discord.ui.TextDisplay(note))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(container)
    return view

@bot.tree.command(
    name="sync", description="Update your roles from your Roblox progress"
)
async def sync_slash_command(interaction: discord.Interaction):
    """Always syncs the caller -- picking a target is prefix-only."""
    if interaction.guild is None:
        await interaction.response.send_message(view=simple_card(
            "This only works inside a server.", colour=discord.Color.red(),
        ))
        return

    await interaction.response.defer()
    rules = await fetch_role_rules(interaction.guild.id)
    member = (
        interaction.guild.get_member(interaction.user.id) or interaction.user
    )
    view = await sync_member_card(member, interaction.user.id, rules)
    files = view.card_files() if isinstance(view, CardView) else []
    await interaction.followup.send(view=view, allowed_mentions=SILENT,
                                    **({"files": files} if files else {}))

# Prefix-only, so the target stays available to admins without appearing as
# an option on the slash command everyone sees.
@bot.command(
    name="sync",
    description="Update your roles from your Roblox progress",
    usage="",
)
async def sync_command(ctx, *, target: str = None):
    """!sync [member|all] — a target is admin-only, except naming yourself."""
    if ctx.guild is None:
        await ctx.send(view=simple_card("This only works inside a server.",
                                        colour=discord.Color.red()))
        return

    await ctx.defer()

    is_admin_user = ctx.author.id == ADMIN_USER_ID
    wanted = target.strip() if target else ""

    rules = await fetch_role_rules(ctx.guild.id)
    map_cache = {}

    # Everyone linked, admin only.
    if wanted.lower() == "all":
        if not is_admin_user:
            await ctx.send(view=simple_card(
                "Only an admin can sync everyone.",
                colour=discord.Color.red(),
            ))
            return
        linked = await fetch_entry("Linked", datastore=ACCOUNT_LINK_DATASTORE)
        linked = linked if isinstance(linked, dict) else {}

        # A few members at a time: each one is a burst of badge requests
        # and role edits, so going wider would trip Roblox and Discord
        # rate limits.
        semaphore = asyncio.Semaphore(SYNC_ALL_CONCURRENCY)

        async def sync_one(account_id, roblox_id):
            member = ctx.guild.get_member(int(account_id))
            if member is None:
                return "skipped"
            async with semaphore:
                try:
                    added, removed, _ = await sync_member_roles(
                        member, int(roblox_id), rules, map_cache=map_cache
                    )
                except discord.HTTPException:
                    return "skipped"
            return "changed" if added or removed else "synced"

        outcomes = await asyncio.gather(*(
            sync_one(account_id, roblox_id)
            for account_id, roblox_id in linked.items()
        ))
        skipped = outcomes.count("skipped")
        changed = outcomes.count("changed")
        synced = len(outcomes) - skipped

        await ctx.send(view=simple_card(
            f"**{synced}** member(s) synced  ·  **{changed}** changed"
            + (f"\n-# {skipped} skipped — not in this server, or I couldn't "
               f"edit their roles." if skipped else ""),
            heading="🔄 Sync complete",
        ))
        return

    if wanted:
        member = await find_discord_user(ctx, wanted)
        if member is None or ctx.guild.get_member(member.id) is None:
            await ctx.send(view=simple_card(
                f"Couldn't find `{wanted}` in this server.",
                colour=discord.Color.red(),
            ))
            return
        member = ctx.guild.get_member(member.id)
        # Naming yourself is just the no-argument case spelled out.
        if member.id != ctx.author.id and not is_admin_user:
            await ctx.send(view=simple_card(
                "Only an admin can sync someone else.",
                colour=discord.Color.red(),
            ))
            return
    else:
        member = ctx.guild.get_member(ctx.author.id) or ctx.author

    view = await sync_member_card(
        member, ctx.author.id, rules, map_cache=map_cache
    )
    files = view.card_files() if isinstance(view, CardView) else []
    await ctx.send(view=view, allowed_mentions=SILENT,
                   **({"files": files} if files else {}))

@bot.hybrid_command(description="Check that the bot is alive")
async def ping(ctx):
    await ctx.send("i'm alive!!!!!!!!!!!")

@bot.hybrid_command(description="Get the Discord server invite")
async def invite(ctx):
    await ctx.send(DISCORD_INVITE_URL)

@bot.hybrid_command(description="Get the link to the game")
async def game(ctx):
    await ctx.send(GAME_URL)

STATS_COLOR = discord.Color(0x3BA55D)

async def fetch_game_stats(universe_id):
    """The game page's public numbers, read live -> dict, or None on failure.

    Three public endpoints, fetched together. Only the details call is
    required; votes and the icon are decoration and may come back empty.
    """
    details, votes, icons = await asyncio.gather(
        request_json(f"https://games.roblox.com/v1/games?universeIds={universe_id}",
                     label=f"Game details {universe_id}"),
        request_json(f"https://games.roblox.com/v1/games/votes?universeIds={universe_id}",
                     label=f"Game votes {universe_id}"),
        request_json(
            "https://thumbnails.roblox.com/v1/games/icons"
            f"?universeIds={universe_id}&size=512x512&format=Png&isCircular=false",
            label=f"Game icon {universe_id}",
        ),
    )
    game_data = next(iter(dig(details, "data", default=None) or []), None)
    if not isinstance(game_data, dict):
        return None
    vote_data = next(iter(dig(votes, "data", default=None) or []), None) or {}
    icon_data = next(iter(dig(icons, "data", default=None) or []), None) or {}
    return {
        **game_data,
        "upVotes": vote_data.get("upVotes"),
        "downVotes": vote_data.get("downVotes"),
        "iconUrl": (icon_data.get("imageUrl")
                    if icon_data.get("state") == "Completed" else None),
    }

def parse_roblox_time(text):
    """Roblox's ISO stamps ('2025-10-20T21:16:12.25Z') -> epoch seconds."""
    if not text:
        return None
    try:
        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None

class GameStatsView(CardView):
    """The live game page numbers, with a button to read them again."""

    def __init__(self, stats):
        super().__init__()
        self.build(stats)

    def build(self, stats):
        self.clear_items()
        container = discord.ui.Container(accent_colour=STATS_COLOR)

        name = (stats.get("name") or "").strip() or "The game"
        heading = f"## 📊 {name}\n-# Live stats from the game page"
        if stats.get("iconUrl"):
            container.add_item(discord.ui.Section(
                discord.ui.TextDisplay(heading),
                accessory=discord.ui.Thumbnail(media=stats["iconUrl"]),
            ))
        else:
            container.add_item(discord.ui.TextDisplay(heading))
        container.add_item(discord.ui.Separator())

        lines = [
            f"🟢 **Playing now:** {format_number(stats.get('playing'))}",
            f"👀 **Visits:** {format_number(stats.get('visits'))}",
            f"⭐ **Favorites:** {format_number(stats.get('favoritedCount'))}",
        ]
        up, down = stats.get("upVotes"), stats.get("downVotes")
        if isinstance(up, int) and isinstance(down, int):
            total = up + down
            rating = f" ({up / total:.0%} liked)" if total else ""
            lines.append(f"👍 **Likes:** {format_number(up)}  ·  "
                         f"👎 **Dislikes:** {format_number(down)}{rating}")
        if stats.get("maxPlayers"):
            lines.append(f"👥 **Server size:** {stats['maxPlayers']} players")
        container.add_item(discord.ui.TextDisplay("\n".join(lines)))

        footer = []
        created = parse_roblox_time(stats.get("created"))
        updated = parse_roblox_time(stats.get("updated"))
        if created:
            footer.append(f"created <t:{created}:D>")
        if updated:
            footer.append(f"updated <t:{updated}:R>")
        footer.append(f"fetched <t:{int(time.time())}:R>")
        container.add_item(discord.ui.TextDisplay("-# " + "  ·  ".join(footer)))

        note = dev_universe_note()
        if note:
            container.add_item(discord.ui.TextDisplay(note))

        path = stats.get("canonicalUrlPath")
        page_url = f"https://www.roblox.com{path}" if path else GAME_URL
        refresh = discord.ui.Button(
            label="Refresh", style=discord.ButtonStyle.secondary, emoji="🔄",
        )
        refresh.callback = self.refresh
        row = discord.ui.ActionRow()
        row.add_item(discord.ui.Button(
            label="Game page", style=discord.ButtonStyle.link, url=page_url,
        ))
        row.add_item(refresh)
        container.add_item(row)
        self.add_item(container)

    @keeps_context
    async def refresh(self, interaction):
        await interaction.response.defer()
        stats = await fetch_game_stats(current_universe())
        if stats is None:
            await interaction.followup.send(
                "Couldn't reach the game page right now. Try again in a bit.",
                ephemeral=True,
            )
            return
        self.build(stats)
        await interaction.edit_original_response(view=self)

@bot.hybrid_command(name="stats", description="Live game stats: players online, visits, likes and favorites")
async def stats_command(ctx):
    await ctx.defer()
    stats = await fetch_game_stats(current_universe())
    if stats is None:
        await ctx.send(view=simple_card(
            "Couldn't reach the game page right now. Try again in a bit.",
            colour=discord.Color.red(),
        ))
        return
    if card_render is not None:
        thumbnail_path = pick_stats_thumbnail()
        image = await render_game_stats_card(stats, thumbnail_path)
        view = GameStatsCardView(stats, image, thumbnail_path)
    else:
        view = GameStatsView(stats)
    view.message = await ctx.send(view=view, files=view_files(view))

# The stats card's banner picture; its colours also make the backdrop.
STATS_THUMBNAIL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "assets", "stats", "thumbnail.webp")

def pick_stats_thumbnail():
    """The banner picture's path, or None if it's missing (a sky stands in)."""
    return STATS_THUMBNAIL if os.path.exists(STATS_THUMBNAIL) else None

def read_file_bytes(path):
    with open(path, "rb") as file:
        return file.read()

async def render_game_stats_card(stats, thumbnail_path):
    """The /stats card's PNG bytes from fetch_game_stats' dict."""
    icon_url = stats.get("iconUrl")
    icon_png, maps, thumbnail_png = await asyncio.gather(
        download_bytes(icon_url, "stats icon") if icon_url else asyncio.sleep(0),
        get_community_maps(),
        asyncio.to_thread(read_file_bytes, thumbnail_path) if thumbnail_path
        else asyncio.sleep(0),
    )
    maps = maps or {}
    return await asyncio.to_thread(
        card_render.render_stats_card,
        name=stats.get("name"), icon_png=icon_png, thumbnail_png=thumbnail_png,
        playing=stats.get("playing"), visits=stats.get("visits"),
        favourites=stats.get("favoritedCount"), server_size=stats.get("maxPlayers"),
        total_maps=len(maps) if maps else None,
        # The card's public count takes in unlisted maps too.
        public_maps=(sum(1 for m in maps.values()
                         if m.get("Privacy") in ("Public", "Unlisted"))
                     if maps else None),
        likes=stats.get("upVotes"), dislikes=stats.get("downVotes"),
        created=parse_roblox_time(stats.get("created")),
        updated=parse_roblox_time(stats.get("updated")),
    )

class GameStatsCardView(CardView):
    """The live game numbers as a rendered card, with Game page and Refresh.

    /stats' card; GameStatsView is the fallback without Pillow. Refresh
    keeps the banner picture, so only the numbers change.
    """

    def __init__(self, stats, card_image, thumbnail_path):
        super().__init__()
        self.thumbnail_path = thumbnail_path
        self.build(stats, card_image)

    def build(self, stats, card_image):
        self.clear_items()
        self.stats = stats
        self.card_image = card_image
        gallery = discord.ui.MediaGallery()
        gallery.add_item(media="attachment://game.png",
                         description=(stats.get("name") or "The game") + " live stats")
        self.add_item(gallery)

        # Relative times stay current as Discord timestamps, not in the picture.
        footer = []
        updated = parse_roblox_time(stats.get("updated"))
        if updated:
            footer.append(f"updated <t:{updated}:R>")
        footer.append(f"fetched <t:{int(time.time())}:R>")
        text = "-# " + "  ·  ".join(footer)
        note = dev_universe_note()
        if note:
            text += "\n" + note
        self.add_item(discord.ui.TextDisplay(text))

        path = stats.get("canonicalUrlPath")
        refresh = discord.ui.Button(
            label="Refresh", style=discord.ButtonStyle.secondary, emoji="🔄",
        )
        refresh.callback = self.refresh
        row = discord.ui.ActionRow()
        row.add_item(discord.ui.Button(
            label="Game page", style=discord.ButtonStyle.link,
            url=f"https://www.roblox.com{path}" if path else GAME_URL,
        ))
        row.add_item(refresh)
        self.add_item(row)

    def card_files(self):
        return [discord.File(io.BytesIO(self.card_image), filename="game.png")]

    @keeps_context
    async def refresh(self, interaction):
        await interaction.response.defer()
        stats = await fetch_game_stats(current_universe())
        if stats is None:
            await interaction.followup.send(
                "Couldn't reach the game page right now. Try again in a bit.",
                ephemeral=True,
            )
            return
        self.build(stats, await render_game_stats_card(stats, self.thumbnail_path))
        await show_card(interaction, self)

@bot.hybrid_command(description="Get the link to the Roblox group")
async def group(ctx):
    await ctx.send(GROUP_URL)

async def admin_only_predicate(ctx):
    return ctx.author.id == ADMIN_USER_ID

def is_admin():
    """Prefix-command gate. Stays silent for everyone else."""
    return commands.check(admin_only_predicate)

BOT_DIR = os.path.dirname(os.path.abspath(__file__))
# Written just before !restart exits, read by on_ready to say we're back.
RESTART_NOTICE_PATH = os.path.join(BOT_DIR, ".restart_notice.json")

async def run_git(*args):
    """Run git in the bot's checkout -> (exit code, combined output)."""
    process = await asyncio.create_subprocess_exec(
        "git", "-C", BOT_DIR, *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=60)
    except asyncio.TimeoutError:
        process.kill()
        return 1, "git timed out after 60s"
    return process.returncode, output.decode(errors="replace").strip()

# The bot's own venv, so `pip` and `python` in !sh mean the bot's.
VENV_BIN = os.path.dirname(sys.executable)
SHELL_TIMEOUT = 120
PIP_TIMEOUT = 600
# Room for the code block and header inside Discord's 2000 characters.
SHELL_REPLY_LIMIT = 1800

async def run_process(*args, shell=False, timeout=60):
    """Run a command in the bot's folder -> (exit code, combined output).

    It gets its own process group, so a timeout kills whatever it spawned
    too, not just the outer shell.
    """
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0",
           "PATH": VENV_BIN + os.pathsep + os.environ.get("PATH", "")}
    options = dict(
        cwd=BOT_DIR, env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    if os.name == "posix":
        options["start_new_session"] = True
    if shell:
        process = await asyncio.create_subprocess_shell(args[0], **options)
    else:
        process = await asyncio.create_subprocess_exec(*args, **options)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
        await process.wait()
        return None, f"timed out after {timeout}s"
    return process.returncode, output.decode(errors="replace").strip()

async def install_requirements():
    """pip install the checkout's requirements into the bot's venv."""
    return await run_process(
        sys.executable, "-m", "pip", "install", "--quiet", "--no-cache-dir",
        "--disable-pip-version-check", "-r",
        os.path.join(BOT_DIR, "requirements.txt"),
        timeout=PIP_TIMEOUT,
    )

def strip_code_block(text):
    """Accept `cmd`, ```cmd``` or a ```sh fenced block as well as plain text."""
    text = text.strip()
    if text.startswith("```") and text.endswith("```") and len(text) >= 6:
        text = text[3:-3]
        first, _, rest = text.partition("\n")
        if rest and first.strip().isalnum():
            text = rest
    elif text.startswith("`") and text.endswith("`") and len(text) >= 2:
        text = text[1:-1]
    return text.strip()

@bot.command(name="sh", hidden=True)
@is_admin()
async def admin_shell(ctx, *, command: str):
    """Run a shell command on the VPS: `!sh git log -3`.

    Runs as the bot's own user in its folder, with the venv first on PATH.
    That user can't sudo and can only write to the bot's folder, so it's for
    pip, git, logs and looking around -- not system administration. Output
    over a message's worth comes back as a file.
    """
    command = strip_code_block(command)
    if not command:
        await ctx.send("Give it something to run: `!sh git status`.")
        return

    started = time.monotonic()
    async with ctx.typing():
        code, output = await run_process(command, shell=True, timeout=SHELL_TIMEOUT)
    elapsed = time.monotonic() - started

    status = "⏱️ timed out" if code is None else ("✅" if code == 0 else f"❌ exit {code}")
    header = f"{status} · {elapsed:.1f}s · `{command[:200]}`"
    if not output:
        await ctx.send(f"{header}\n-# no output")
        return
    if len(output) <= SHELL_REPLY_LIMIT:
        # A stray ``` in the output would close the block early.
        safe = output.replace("```", "`​``")
        await ctx.send(f"{header}\n```\n{safe}\n```")
        return
    await ctx.send(
        f"{header}\n-# {len(output.splitlines())} lines, attached",
        file=discord.File(io.BytesIO(output.encode("utf-8")), filename="output.txt"),
    )

@bot.command(name="restart", hidden=True)
@is_admin()
async def admin_restart(ctx):
    """Pull the latest main, install its requirements, and restart the bot."""
    async with ctx.typing():
        _, before = await run_git("rev-parse", "--short", "HEAD")
        code, output = await run_git("pull", "--ff-only", "origin", "main")
        if code != 0:
            await ctx.send(
                f"❌ `git pull` failed, not restarting.\n```\n{output[-1800:]}\n```"
            )
            return
        _, after = await run_git("rev-parse", "--short", "HEAD")

        if before == after:
            lines = [f"Already up to date on `{after}`."]
        else:
            _, log = await run_git(
                "log", "--format=- %h %s", f"{before}..{after}"
            )
            lines = [f"Pulled `{before}` → `{after}`:", log[-1500:]]
            _, changed = await run_git(
                "diff", "--name-only", f"{before}..{after}"
            )
            if "requirements.txt" in changed.splitlines():
                lines.append("📦 `requirements.txt` changed.")

        # Every time, not only when the file changed: a pull that happened
        # outside !restart (the boot-time updater) never installed anything.
        code, output = await install_requirements()
        if code != 0:
            lines.append(
                f"❌ `pip install` failed, not restarting.\n```\n{output[-1500:]}\n```"
            )
            await ctx.send("\n".join(lines))
            return

    try:
        with open(RESTART_NOTICE_PATH, "w") as f:
            json.dump({"channel_id": ctx.channel.id}, f)
    except OSError:
        traceback.print_exc()

    lines.append("🔄 Restarting...")
    await ctx.send("\n".join(lines))
    # systemd's Restart=always brings the process back up.
    await bot.close()

def _clear_owned_badges_cache(universe):
    for key in [k for k in _owned_badges_cache if k[0] == universe]:
        del _owned_badges_cache[key]
    _universe_badges_cache.pop(universe, None)

# Every in-memory cache !clearcache can drop, all scoped to one universe.
CACHE_CLEARERS = {
    "maps": lambda universe: _maps_cache.pop(universe, None),
    "badges": _clear_owned_badges_cache,
    "catalog": lambda universe: _reward_catalog_cache.pop(universe, None),
    "linked": lambda universe: _linked_cache.pop(universe, None),
    "effects": lambda universe: _username_customization_cache.pop(universe, None),
}

@bot.command(name="clearcache", hidden=True, usage="[maps|badges|catalog|linked|effects]")
@is_admin()
async def admin_clearcache(ctx, which: str = None):
    """Drop cached data so the next command fetches it fresh."""
    if which is None:
        names = list(CACHE_CLEARERS)
    elif which.lower() in CACHE_CLEARERS:
        names = [which.lower()]
    else:
        await ctx.send(
            f"Unknown cache `{which}`. Pick one of: "
            + ", ".join(f"`{name}`" for name in CACHE_CLEARERS)
            + ", or leave it empty for all."
        )
        return

    universe = current_universe()
    for name in names:
        CACHE_CLEARERS[name](universe)
    await ctx.send(f"🧹 Cleared: {', '.join(names)}")

def cache_status(label, ttl, stamps, unit=None):
    """One /cache entry from the monotonic times its data was stored.

    unit marks a cache of many entries, which is summed up rather than listed:
    /cache is public, and those are keyed by player and tournament. Entries
    past ttl can still be sitting there, so they are left out of the count.
    """
    now = time.monotonic()
    def timestamp(stamp):
        return f"<t:{int(time.time() + stamp - now)}:R>"

    refresh = f"{ttl // 60} min" if ttl >= 60 else f"{ttl}s"
    title = f"**{label}**\n-# Refreshes after {refresh}"
    if not stamps:
        return f"{title}\nNot cached yet"

    live = [stamp for stamp in stamps if now - stamp < ttl]
    if not live:
        return (f"{title}\nLast cached {timestamp(max(stamps))} · "
                "expired, next use fetches")

    status = (f"Last cached {timestamp(max(live))} · "
              f"next fetch {timestamp(min(live) + ttl)}")
    if unit:
        status = f"{len(live)} {unit}{'' if len(live) == 1 else 's'} · {status}"
    return f"{title}\n{status}"

@bot.hybrid_command(name="cache", description="See when the bot's data was last cached and when it fetches again")
async def cache_command(ctx):
    universe = current_universe()
    def stamp_of(entry):
        return [entry[0]] if entry else []

    maps = _maps_cache.get(universe)
    entries = [
        cache_status("Community maps", MAPS_CACHE_TTL,
                     [maps["at"]] if maps else []),
        cache_status("Game badge list", UNIVERSE_BADGES_CACHE_TTL,
                     stamp_of(_universe_badges_cache.get(universe))),
        cache_status("Reward catalog", REWARD_CATALOG_TTL,
                     stamp_of(_reward_catalog_cache.get(universe))),
        cache_status("Linked accounts", LINKED_CACHE_TTL,
                     stamp_of(_linked_cache.get(universe))),
        cache_status("Player badges", OWNED_BADGES_CACHE_TTL,
                     [entry[0] for key, entry in _owned_badges_cache.items()
                      if key[0] == universe],
                     unit="player"),
        cache_status("Tournament entries", TOURNAMENT_CACHE_SECONDS,
                     [entry["at"] for slot, entry in _tournament_cache.items()
                      if slot[0] == str(universe)],
                     unit="record"),
    ]
    await ctx.send(view=simple_card(
        "\n\n".join(entries)
        + "\n\n-# Nothing refetches on a timer: the first read of expired "
          "data fetches it. Tournament writes skip that and keep using the "
          "remembered record until the store refuses one. Someone missing "
          "from the linked accounts is always read fresh.",
        heading="🗄️ Cache",
    ))

async def announce_restart_done():
    """Tell the channel that ran !restart that the new process is up."""
    try:
        with open(RESTART_NOTICE_PATH) as f:
            channel_id = json.load(f)["channel_id"]
    except (OSError, ValueError, KeyError):
        return
    finally:
        try:
            os.remove(RESTART_NOTICE_PATH)
        except OSError:
            pass

    _, commit = await run_git("rev-parse", "--short", "HEAD")
    try:
        channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
        await channel.send(f"✅ Back online on `{commit}`.")
    except discord.HTTPException:
        traceback.print_exc()

async def resolve_admin_target(ctx, player):
    """Username or ID -> (user_id, name). Reports and returns None on miss."""
    cleaned = player.strip()
    if cleaned.isdigit():
        user_id = int(cleaned)
        return user_id, (await fetch_username(user_id)) or str(user_id)

    user_id, canonical = await fetch_user_id(cleaned)
    if user_id is None:
        await ctx.send(f"No Roblox user named `{cleaned}`.")
        return None, None
    return user_id, canonical

class BanPurgeView(OwnedView, discord.ui.View):
    """Retry buttons for the purges a permanent ban couldn't finish."""

    def __init__(self, notice, cleared, pending, *, timeout=MAP_VIEW_TIMEOUT):
        super().__init__(timeout=timeout)
        self.universe = current_universe()
        self.bind_owner()
        self.message = None
        self.notice = notice
        self.cleared = cleared
        self.pending = pending
        self.retry_failed = False
        self.refresh()

    def refresh(self):
        """One button per purge still outstanding."""
        self.clear_items()
        for target in self.pending:
            button = discord.ui.Button(
                label=f"Retry {target[0]}",
                style=discord.ButtonStyle.danger,
                emoji="🔁",
            )
            button.callback = self.make_retry(target)
            self.add_item(button)
        if not self.pending:
            # Nothing left to retry, so the view is done.
            self.stop()

    def render(self):
        lines = list(self.notice)
        lines.append(
            "-# Removed from: "
            + (", ".join(self.cleared) if self.cleared else "nothing")
        )
        if self.pending:
            missed = ", ".join(label for label, _ in self.pending)
            again = " — the retry failed again" if self.retry_failed else ""
            lines.append(f"-# ⚠️ Couldn't clear: {missed}{again}. Check the logs.")
        return "\n".join(lines)

    def make_retry(self, target):
        """A callback retrying exactly one failed purge."""
        label, action = target

        async def retry(interaction):
            universe = _active_universe.set(self.universe)
            invoker = _active_invoker.set(self.owner_id)
            try:
                await interaction.response.defer()
                if await action():
                    self.pending = [t for t in self.pending if t != target]
                    self.cleared.append(label)
                    self.retry_failed = False
                else:
                    self.retry_failed = True
                self.refresh()
                await interaction.edit_original_response(
                    content=self.render(), view=self
                )
            finally:
                _active_universe.reset(universe)
                _active_invoker.reset(invoker)

        return retry

@bot.command(name="ban", hidden=True)
@is_admin()
async def admin_ban(ctx, player: str, duration: str = "perm", *, reason: str = ""):
    """Ban a player. A permanent ban also clears their leaderboard entries."""
    async with ctx.typing():
        user_id, name = await resolve_admin_target(ctx, player)
        if user_id is None:
            return

        kind, seconds = parse_ban_duration(duration)
        if kind == "invalid":
            await ctx.send(
                f"Couldn't read `{duration}` as a duration. Use `7d`, `12h`, "
                f"`30m`, or `perm`."
            )
            return

        permanent = kind == "permanent"
        display_reason = reason or "Banned by an administrator."
        ok = await set_user_restriction(
            user_id,
            active=True,
            duration_seconds=None if permanent else seconds,
            display_reason=display_reason,
            private_reason=f"{display_reason} (by {ctx.author} / {ctx.author.id})",
        )
        if not ok:
            await ctx.send(
                f"Failed to ban **{name}**. Check the logs — the API key may be "
                f"missing `universe.user-restriction:write`."
            )
            return

        length = "permanently" if permanent else f"for {format_ban_duration(seconds)}"
        lines = [f"🔨 Banned **{name}** (`{user_id}`) {length}."]
        if reason:
            lines.append(f"-# {reason}")

        if not permanent:
            await ctx.send("\n".join(lines))
            return

        cleared, failed = await purge_player_from_leaderboards(user_id)
        view = BanPurgeView(lines, cleared, failed)
        if failed:
            view.message = await ctx.send(view.render(), view=view)
        else:
            await ctx.send(view.render())

@bot.command(name="linked", hidden=True)
@is_admin()
async def admin_linked(ctx):
    """Every Discord account linked to a Roblox one."""
    async with ctx.typing():
        view = await build_linked_view(ctx.guild)
    if view is None:
        await ctx.send(view=simple_card(
            "No linked accounts — or the link table couldn't be read. "
            "Check the logs.",
            colour=discord.Color.greyple(),
        ))
        return
    view.message = await ctx.send(view=view, allowed_mentions=SILENT)

@bot.command(name="unban", hidden=True)
@is_admin()
async def admin_unban(ctx, player: str):
    """Lift a player's ban."""
    async with ctx.typing():
        user_id, name = await resolve_admin_target(ctx, player)
        if user_id is None:
            return

        if await set_user_restriction(user_id, active=False):
            await ctx.send(f"✅ Unbanned **{name}** (`{user_id}`).")
        else:
            await ctx.send(f"Failed to unban **{name}**. Check the logs.")

def resolve_reward_type(text):
    """A typed reward name -> its canonical key, or None.

    Forgiving about punctuation and plurals, so chat_tag, chat-tag, chattags
    and tag all land on the same type.
    """
    return REWARD_TYPE_LOOKUP.get(re.sub(r"[^a-z]", "", (text or "").lower()))

def reward_type_label(kind):
    """chat_tag -> "Chat Tag", for reading back in a reply."""
    return kind.replace("_", " ").title()

def same_reward_value(left, right):
    """Whether two reward values name the same thing.

    Item names compare case-insensitively, so an admin's "ice explosion" still
    matches the "Ice Explosion" the profile stores. Badge IDs are numbers and
    compare as they are.
    """
    if isinstance(left, str) and isinstance(right, str):
        return left.strip().casefold() == right.strip().casefold()
    return left == right

def luau_asset_table():
    """REWARD_CATALOG_ASSETS as a Luau table literal."""
    return "{" + ", ".join(
        f"[{json.dumps(category)}] = {asset_id}"
        for category, asset_id in REWARD_CATALOG_ASSETS.items()
    ) + "}"

# The catalog assets belong to the group and are not public, so Open Cloud
# cannot download them -- assetdelivery answers 403 for anything that isn't.
# Inside the game they are reachable, so one task reads all six at once.
LUAU_READ_CATALOGS = """
local InsertService = game:GetService("InsertService")
local assets = %s

-- A table is an item when it carries anything that isn't a table -- a price,
-- an id, an animation. A table holding nothing but tables is a group to
-- descend into, which is how a catalog split by rarity or season is shaped.
local function looksLikeItem(value)
    if next(value) == nil then
        return true
    end
    for _, field in pairs(value) do
        if type(field) ~= "table" then
            return true
        end
    end
    return false
end

-- Harvest names out of whatever shape the module returns: an array of names,
-- an array of {Name = ...} records, or a table keyed by the name itself.
local function collect(source, names, seen, depth)
    for key, value in pairs(source) do
        -- A function is the module's API, never an item. Harvesting these is
        -- what turned the first read into a list of "Get" and "GetAll".
        if type(value) == "function" then
            -- skipped
        elseif type(value) == "table" and depth < 3 and not looksLikeItem(value) then
            collect(value, names, seen, depth + 1)
        else
            local name = nil
            if type(value) == "table" then
                name = value.Name or value.name or value.DisplayName
            end
            if name == nil and type(key) == "string" then
                name = key
            end
            if name == nil and type(value) == "string" then
                name = value
            end
            if type(name) == "string" and name ~= "" and not seen[name] then
                seen[name] = true
                table.insert(names, name)
            end
        end
    end
end

local function fromTable(source)
    local names, seen = {}, {}
    collect(source, names, seen, 1)
    return names
end

-- What the top level actually holds, so a bad read can be diagnosed from the
-- reply instead of another blind round trip.
local function describe(source)
    local parts, count = {}, 0
    for key, value in pairs(source) do
        count = count + 1
        if count <= 12 then
            table.insert(parts, tostring(key) .. ":" .. typeof(value))
        end
    end
    if count > 12 then
        table.insert(parts, "... " .. (count - 12) .. " more")
    end
    return table.concat(parts, ", ")
end

-- These modules keep their catalog in a local and expose an accessor, so the
-- table itself carries nothing but functions. Call the accessor instead.
local GETTERS = {"GetAll", "All", "GetItems", "GetList", "GetCatalog",
                 "GetEffects", "GetTags", "GetSkins", "Get"}
local FIELDS = {"Items", "List", "Catalog", "Data", "All", "Effects", "Tags",
                "Skins", "Emotes", "Stickers", "DeathEffects",
                "UsernameEffects", "ChatTags"}

local function fromModule(source)
    for _, getter in ipairs(GETTERS) do
        local fn = rawget(source, getter)
        if type(fn) == "function" then
            -- Plain call first, then the method form for a colon-defined one.
            local ok, result = pcall(fn)
            if not ok or type(result) ~= "table" then
                ok, result = pcall(fn, source)
            end
            if ok and type(result) == "table" then
                local names = fromTable(result)
                if #names > 0 then
                    return names, "module." .. getter .. "()"
                end
            end
        end
    end

    for _, field in ipairs(FIELDS) do
        local value = rawget(source, field)
        if type(value) == "table" then
            local names = fromTable(value)
            if #names > 0 then
                return names, "module." .. field
            end
        end
    end

    local names = fromTable(source)
    if #names > 0 then
        return names, "module"
    end
    return nil, "module"
end

local function readAsset(id)
    -- A module asset can just be required.
    local ok, module = pcall(require, id)
    if ok and type(module) == "table" then
        local names, source = fromModule(module)
        return names, source, describe(module)
    end

    local loaded, model = pcall(function()
        return InsertService:LoadAsset(id)
    end)
    if not loaded or typeof(model) ~= "Instance" then
        return nil, tostring(model), ""
    end

    for _, descendant in ipairs(model:GetDescendants()) do
        if descendant:IsA("ModuleScript") then
            local required, inner = pcall(require, descendant)
            if required and type(inner) == "table" then
                local names, source = fromModule(inner)
                return names, "model " .. source, describe(inner)
            end
        end
    end

    -- No module in there: the instances are the items themselves. Step past
    -- whatever wrapper the asset was published with to reach them.
    local root = model
    while true do
        local children = root:GetChildren()
        if #children ~= 1 or #children[1]:GetChildren() == 0 then
            break
        end
        root = children[1]
    end

    local names, seen, shape = {}, {}, {}
    for _, child in ipairs(root:GetChildren()) do
        if not seen[child.Name] then
            seen[child.Name] = true
            table.insert(names, child.Name)
            if #shape < 12 then
                table.insert(shape, child.Name .. ":" .. child.ClassName)
            end
        end
    end
    return names, "model " .. root.Name, table.concat(shape, ", ")
end

local catalogs = {}
for category, id in pairs(assets) do
    local names, source, shape = readAsset(id)
    catalogs[category] = {
        items = names or {},
        source = source,
        shape = shape or "",
    }
end

return { status = "ok", catalogs = catalogs }
"""

# Keyed by universe: a !dev_give must never answer from the live catalogs.
_reward_catalog_cache = {}
# One read at a time per universe, so simultaneous callers share a task.
_reward_catalog_locks = {}

async def fetch_reward_catalogs(*, refresh=False):
    """Every item the game defines, as {category: [names]}.

    Returns (status, catalogs) or ("error", reason). Reading the assets boots
    a server, which takes 10-30s, so the answer is cached until
    REWARD_CATALOG_TTL runs out or --refresh asks for it again.
    """
    universe = current_universe()
    cached = _reward_catalog_cache.get(universe)
    if cached and not refresh and time.monotonic() - cached[0] < REWARD_CATALOG_TTL:
        return "ok", cached[1]

    # /catalog is public, so a cold cache can be asked for by several people
    # at once. One task answers all of them rather than each booting a server.
    lock = _reward_catalog_locks.setdefault(universe, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        cached = _reward_catalog_cache.get(universe)
        if cached and not refresh and now - cached[0] < REWARD_CATALOG_TTL:
            return "ok", cached[1]
        return await _read_reward_catalogs(universe, now)

async def _read_reward_catalogs(universe, now):
    """The task itself. Only ever called with the universe's lock held."""
    state, result = await run_luau(LUAU_READ_CATALOGS % luau_asset_table())
    if state != "COMPLETE":
        return "error", f"the catalog task {state.lower()} — {result}"
    if luau_result_status(result) != "ok":
        return "error", "the catalog task returned nothing usable"

    catalogs, details = {}, {}
    for category in REWARD_CATALOG_ASSETS:
        items = dig(result, "catalogs", category, "items")
        catalogs[category] = (
            [item for item in items if isinstance(item, str)]
            if isinstance(items, list) else []
        )
        # Where the names came from, and what the asset's top level holds --
        # the difference between "no items" and "read the wrong thing".
        details[category] = {
            "source": dig(result, "catalogs", category, "source") or "?",
            "shape": dig(result, "catalogs", category, "shape") or "",
        }

    if not any(catalogs.values()):
        return "error", "none of the catalog assets could be read in game"

    _reward_catalog_cache[universe] = (now, catalogs, details)
    for category, items in catalogs.items():
        print(f"catalog {category}: {len(items)} via "
              f"{details[category]['source']} — top level: "
              f"{details[category]['shape'] or '(nothing)'}")
    return "ok", catalogs

def reward_catalog_details(category):
    """How the last read of one category went, for the admin listing."""
    cached = _reward_catalog_cache.get(current_universe())
    if not cached or len(cached) < 3:
        return {}
    return (cached[2] or {}).get(category) or {}

def match_catalog_value(names, value):
    """The catalog's own spelling of value, or None when it holds no such item."""
    for name in names:
        if same_reward_value(name, value):
            return name
    return None

def suggest_catalog_values(names, value, limit=5):
    """Catalog entries the typed value reads like, for a "did you mean"."""
    wanted = value.strip().casefold()
    return [name for name in names if wanted in name.casefold()][:limit]

async def fetch_profile_data(user_id):
    """(status, the player's Data table).

    "missing" is a player who has never saved, which is a real answer. It is
    kept apart from a failed read so a dead API call can't read as "owns
    nothing" and queue something they already have.
    """
    status, resource = await fetch_entry_resource(str(user_id), "Main_Data")
    if status != "ok":
        return status, {}
    data = dig(decode_entry_value((resource or {}).get("value")), "Data")
    return "ok", data if isinstance(data, dict) else {}

def owned_reward_values(data, category):
    """Every item the player already holds in one category.

    Owned is the list the game appends to. The equipped item is folded in as
    well: stickers equip into numbered slots, and an equipped entry naming
    something the Owned list has lost still means they have it.
    """
    values = [
        item for item in (dig(data, category, "Owned") or [])
        if isinstance(item, str)
    ]
    equipped = dig(data, category, "Equipped")
    if isinstance(equipped, str):
        values.append(equipped)
    elif isinstance(equipped, dict):
        values.extend(
            item for item in equipped.values() if isinstance(item, str)
        )
    return values

async def resolve_reward_badge(value):
    """A badge ID or name -> (badge_id, name), or (None, why not)."""
    badges = await fetch_universe_badges()
    if not badges:
        return None, "Couldn't read this game's badge list. Try again in a moment."

    wanted = value.strip()
    if wanted.isdigit():
        badge_id = int(wanted)
        for badge in badges:
            if badge.get("id") == badge_id:
                return badge_id, badge_display_name(badge)
        return None, (
            f"No badge `{badge_id}` in this game — "
            f"`!give <player> badge` lists them."
        )

    matches = [
        badge for badge in badges
        if same_reward_value(badge_display_name(badge), wanted)
    ]
    if len(matches) > 1:
        ids = ", ".join(f"`{badge.get('id')}`" for badge in matches[:5])
        return None, (
            f"{len(matches)} badges are called **{wanted}**. Give the ID "
            f"instead: {ids}."
        )
    if not matches:
        near = suggest_catalog_values(
            [badge_display_name(badge) for badge in badges], wanted
        )
        text = f"No badge named **{wanted}**."
        if near:
            text += " Did you mean " + ", ".join(f"**{n}**" for n in near) + "?"
        return None, text

    return matches[0].get("id"), badge_display_name(matches[0])

async def player_owns_badge(user_id, badge_id):
    """Whether the player has one badge, asked directly.

    Deliberately uncached, so a badge earned moments ago counts.
    """
    _, owned = await _badge_is_owned(user_id, badge_id, asyncio.Semaphore(1))
    return owned

async def queue_pending_reward(user_id, record):
    """Append one reward to the player's queue.

    Returns "ok", "duplicate", "unreadable", or an update_entry_with_retry
    status. The duplicate check runs inside the transform, so a reward that
    lands underneath us is still caught when the write is reapplied.
    """
    state = {"result": None}

    def transform(stored):
        if stored is None:
            stored = []
        if not isinstance(stored, list):
            state["result"] = "unreadable"
            return None
        for pending in stored:
            if (isinstance(pending, dict)
                    and pending.get("Type") == record["Type"]
                    and same_reward_value(pending.get("Value"), record["Value"])):
                state["result"] = "duplicate"
                return None
        return stored + [record]

    result = await update_entry_with_retry(
        str(user_id), PENDING_REWARDS_DATASTORE, transform, default=[],
    )
    return state["result"] or result

GIVE_USAGE = (
    "**`!give <player> <type> <value>`** — queue an item for a player\n"
    "**`!give <player> <type>`** — list what that catalog holds\n"
    "\n"
    "-# Types: " + ", ".join(f"`{name}`" for name in REWARD_TYPES) + ".\n"
    "-# `<player>` is a Roblox username or ID, `<value>` may contain spaces.\n"
    "-# A badge takes its ID or its name; every other type takes the item's "
    "name, matched against the game's own catalog.\n"
    "-# Refused if the player already owns the item, or already has it "
    "queued.\n"
    "-# `--refresh` re-reads the catalogs, `--force` queues a value the "
    "catalog doesn't list.\n"
    "-# `!dev_give` does the same against the test universe."
)

def split_reward_flags(text):
    """Pull --force and --refresh out of the value. Returns (flags, value)."""
    if not text:
        return set(), None
    words = text.split()
    flags = {word.lower() for word in words if word.startswith("--")}
    value = " ".join(word for word in words if not word.startswith("--"))
    return flags, value or None

async def reward_catalog_reply(ctx, kind, *, refresh=False, footer=None,
                               show_source=True):
    """Post everything one type can hold.

    Shared by `!give <player> <type>` and `/catalog`. The admin listing names
    the asset each catalog came out of; the public one has no use for it.
    """
    label = reward_type_label(kind)
    if kind == "badge":
        badges = await fetch_universe_badges()
        if not badges:
            await ctx.send(view=simple_card(
                "Couldn't read this game's badge list.",
                colour=discord.Color.red(),
            ))
            return
        badges.sort(key=badge_display_name)
        lines = [
            f"`{position:>3}.` **{badge_display_name(badge)}** · "
            f"`{badge.get('id')}`"
            for position, badge in enumerate(badges, 1)
        ]
        source = "the game's badge list"
    else:
        category = REWARD_TYPES[kind]
        asset_id = REWARD_CATALOG_ASSETS[category]
        status, catalogs = await fetch_reward_catalogs(refresh=refresh)
        if status != "ok":
            await ctx.send(view=simple_card(
                f"Couldn't read the catalogs — {catalogs}.",
                colour=discord.Color.red(),
            ))
            return

        names = catalogs.get(category) or []
        detail = reward_catalog_details(category)
        if not names:
            text = (f"The {label} catalog came back empty. Asset `{asset_id}` "
                    f"may not be readable in game.")
            if detail.get("shape"):
                text += (f"\n-# Read via `{detail.get('source')}`, whose top "
                         f"level holds: `{detail['shape']}`")
            await ctx.send(view=simple_card(text, colour=discord.Color.red()))
            return
        lines = [
            f"`{position:>3}.` **{name}**"
            for position, name in enumerate(names, 1)
        ]
        source = f"asset `{asset_id}` via `{detail.get('source', '?')}`"

    subtitle = f"{len(lines)} in {source}" if show_source else f"{len(lines)} total"
    view = PagedListView(
        f"🎁 {label}s",
        lines,
        subtitle=subtitle,
        footer=(footer if footer is not None
                else f"Queue one with `!give <player> {kind} <name>`."),
        per_page=REWARD_CATALOG_PER_PAGE,
    )
    view.message = await ctx.send(view=view)

# The public half of the same catalogs. Badges are left out: they are Roblox
# badges rather than a collection in the profile, and /achievements already
# shows them per player.
CATALOG_KINDS = tuple(kind for kind in REWARD_TYPES if kind != "badge")
CATALOG_CHOICES = [
    app_commands.Choice(name=f"{reward_type_label(kind)}s", value=f"{kind}s")
    for kind in CATALOG_KINDS
]

@bot.hybrid_command(
    name="catalog",
    description="Show every item the game has in one collection",
)
@app_commands.describe(category="Which collection to list")
@app_commands.choices(category=CATALOG_CHOICES)
async def catalog_command(ctx, category: str):
    await ctx.defer()

    kind = resolve_reward_type(category)
    if kind == "badge":
        await ctx.send(view=simple_card(
            "Badges aren't a collection in your profile — `/achievements` "
            "shows which of the game's badges a player has earned.",
            colour=discord.Color.greyple(),
        ))
        return
    if kind is None or kind not in CATALOG_KINDS:
        await ctx.send(view=simple_card(
            f"`{category}` isn't a collection. Pick one of: "
            + ", ".join(f"`{name}s`" for name in CATALOG_KINDS) + ".",
            colour=discord.Color.red(),
        ))
        return

    await reward_catalog_reply(
        ctx, kind,
        footer="Everything the game has — not what you own.",
        show_source=False,
    )

@bot.command(name="give", hidden=True, usage="<player> <type> <value>")
@is_admin()
async def admin_give(ctx, player: str = None, reward: str = None, *,
                     value: str = None):
    """Queue an item for a player to collect next time they play."""
    flags, value = split_reward_flags(value)
    if player is None or reward is None:
        await ctx.send(view=simple_card(GIVE_USAGE, heading="🎁 Give"))
        return

    kind = resolve_reward_type(reward)
    if kind is None:
        await ctx.send(view=simple_card(
            f"`{reward}` isn't a reward type. Use one of: "
            + ", ".join(f"`{name}`" for name in REWARD_TYPES) + ".",
            colour=discord.Color.red(),
        ))
        return

    category = REWARD_TYPES[kind]
    label = reward_type_label(kind)

    async with ctx.typing():
        if value is None:
            await reward_catalog_reply(ctx, kind, refresh="--refresh" in flags)
            return

        user_id, name = await resolve_admin_target(ctx, player)
        if user_id is None:
            return

        # Settle what the record will carry: a badge ID, or the catalog's own
        # spelling of the item's name.
        if kind == "badge":
            stored_value, badge_name = await resolve_reward_badge(value)
            if stored_value is None:
                # A miss puts the reason where the name would have been.
                await ctx.send(view=simple_card(
                    badge_name, colour=discord.Color.red()
                ))
                return
            item = f"{badge_name} (`{stored_value}`)"
        else:
            stored_value = value.strip()
            item = stored_value
            if "--force" not in flags:
                status, catalogs = await fetch_reward_catalogs(
                    refresh="--refresh" in flags
                )
                if status != "ok":
                    await ctx.send(view=simple_card(
                        f"Couldn't read the {label} catalog — {catalogs}.\n"
                        f"-# Add `--force` to queue **{stored_value}** without "
                        f"checking it.",
                        colour=discord.Color.red(),
                    ))
                    return

                names = catalogs.get(category) or []
                matched = match_catalog_value(names, stored_value)
                if matched is None:
                    if names:
                        text = f"No {label.lower()} named **{stored_value}**."
                        near = suggest_catalog_values(names, stored_value)
                        if near:
                            text += (" Did you mean "
                                     + ", ".join(f"**{n}**" for n in near) + "?")
                    else:
                        text = (f"The {label} catalog came back empty, so "
                                f"nothing can be checked against it.")
                    text += (f"\n-# `!give {player} {kind}` lists them, or add "
                             f"`--force` to queue it anyway.")
                    await ctx.send(view=simple_card(
                        text, colour=discord.Color.red()
                    ))
                    return
                # The game matches on its own spelling, not the admin's.
                stored_value = matched
                item = matched

        # Already owning it is the one thing that must never be queued.
        if kind == "badge":
            if await player_owns_badge(user_id, stored_value):
                await ctx.send(view=simple_card(
                    f"**{name}** already has the badge {item}.",
                    colour=discord.Color.greyple(),
                ))
                return
        else:
            status, data = await fetch_profile_data(user_id)
            if status not in ("ok", "missing"):
                await ctx.send(view=simple_card(
                    f"Couldn't read **{name}**'s saved data (`{status}`), so "
                    f"there's no telling whether they already have **{item}**. "
                    f"Nothing was queued — check the logs.",
                    colour=discord.Color.red(),
                ))
                return
            owned = owned_reward_values(data, category)
            if any(same_reward_value(held, stored_value) for held in owned):
                await ctx.send(view=simple_card(
                    f"**{name}** already has the {label.lower()} **{item}**.",
                    colour=discord.Color.greyple(),
                ))
                return

        record = {
            "Id": secrets.token_hex(3),
            "Type": category,
            "Value": stored_value,
            "GrantedBy": str(ctx.author.id),
            "GrantedAt": int(time.time()),
        }
        result = await queue_pending_reward(user_id, record)

    if result == "duplicate":
        await ctx.send(view=simple_card(
            f"**{item}** is already queued for **{name}** — they just haven't "
            f"collected it yet.",
            colour=discord.Color.greyple(),
        ))
        return
    if result == "unreadable":
        await ctx.send(view=simple_card(
            f"`{PENDING_REWARDS_DATASTORE}/{user_id}` holds something that "
            f"isn't a list of rewards. Nothing was written — read it with "
            f"`!datastore get {PENDING_REWARDS_DATASTORE} {user_id}`.",
            colour=discord.Color.red(),
        ))
        return
    if result == "buffer":
        await ctx.send(view=simple_card(
            f"`{PENDING_REWARDS_DATASTORE}/{user_id}` is stored as a Luau "
            f"buffer, which Open Cloud can read but never write. Nothing was "
            f"queued.",
            colour=discord.Color.red(),
        ))
        return
    if result != "ok":
        await ctx.send(view=simple_card(
            f"Couldn't queue **{item}** for **{name}** (`{result}`). Check the "
            f"logs.",
            colour=discord.Color.red(),
        ))
        return

    await ctx.send(view=simple_card(
        f"**{item}** — {label.lower()} for **{name}** (`{user_id}`)\n"
        f"-# Waiting in `{PENDING_REWARDS_DATASTORE}` as `{record['Id']}`; the "
        f"game hands it over next time they play.",
        heading="🎁 Queued",
    ))

_LUA_STRING = re.compile(r'(?:(\w+)\s*=\s*)?"((?:[^"\\]|\\.)*)"')
_LUA_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}

def unescape_lua(value):
    return re.sub(r"\\(.)", lambda m: _LUA_ESCAPES.get(m.group(1), m.group(1)), value)

def strip_code_fence(text):
    """The body of a fenced block, or the text unchanged when it isn't fenced."""
    match = re.search(r"```[a-zA-Z]*\n?(.*?)```", text, re.S)
    return match.group(1) if match else text

def split_lua_sections(body):
    """The tables nested directly inside the outer changelog table.

    Brace counting rather than a regex, since a section's strings can hold
    braces of their own.
    """
    start = body.find("{")
    if start == -1:
        return []

    sections = []
    depth = 0
    section_start = None
    in_string = False
    escape = False
    for position in range(start, len(body)):
        char = body[position]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
            if depth == 2:
                section_start = position + 1
        elif char == "}":
            if depth == 2 and section_start is not None:
                sections.append(body[section_start:position])
                section_start = None
            depth -= 1
            if depth == 0:
                break
    return sections

def parse_changelog(text):
    """A lua changelog table -> (date, [(title, [lines])]).

    Keyed strings name their field, bare ones are the coloured lines, so the
    order they were written in is the order they render in.
    """
    body = strip_code_fence(text).strip()

    date = None
    stamp = re.search(r'Date\s*=\s*"((?:[^"\\]|\\.)*)"', body)
    if stamp:
        date = unescape_lua(stamp.group(1))

    sections = []
    for chunk in split_lua_sections(body):
        title = None
        lines = []
        for key, value in _LUA_STRING.findall(chunk):
            value = unescape_lua(value)
            if key == "Title":
                title = value
            elif not key:
                lines.append(value)
        if title or lines:
            sections.append((title, lines))
    return date, sections

def render_changelog_lines(lines):
    """One ansi block, each line coloured by the prefix it was written with."""
    coloured = []
    # Discord wants the real ESC byte, so the literals below are control
    # characters rather than a backslash-u escape. Keep them intact.
    # The leading 1 is bold, which is what makes Discord render the bright
    # variant of each colour -- its ansi support has no 90-97 bright range.
    for line in lines:
        colour = CHANGELOG_LINE_COLORS.get(line[:1], CHANGELOG_DEFAULT_COLOR)
        # A stray fence in the text would end the block early.
        safe = line.replace("```", "`​``")
        coloured.append(f"[1;{colour}m{safe}[0m")
    return "```ansi\n" + "\n".join(coloured) + "\n```"

def changelog_blocks(date, sections, *, ping=False):
    """Every text block of the card, in order, so length can be checked."""
    blocks = []
    if ping:
        blocks.append(f"<@&{CHANGELOG_ROLE_ID}>")

    heading = "## 📋 Changelog"
    if date:
        heading += f"\n-# {date}"
    blocks.append(heading)

    for title, lines in sections:
        parts = []
        if title:
            parts.append(f"### {title}")
        if lines:
            parts.append(render_changelog_lines(lines))
        blocks.append("\n".join(parts))
    return blocks

def build_changelog_container(date, sections, *, ping=False):
    """The card itself. Rebuilt per message, since a component binds to one."""
    container = discord.ui.Container(accent_colour=CHANGELOG_COLOR)
    blocks = changelog_blocks(date, sections, ping=ping)
    for position, block in enumerate(blocks):
        # Separate the sections from the heading and from each other.
        if position > (1 if ping else 0):
            container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(block))
    return container

def build_changelog_card(date, sections, *, ping=False):
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(build_changelog_container(date, sections, ping=ping))
    return view

class ChangelogPreviewView(OwnedView, discord.ui.LayoutView):
    """The changelog as it will appear, with Post and Cancel under it."""

    def __init__(self, date, sections, channel, ping, *, timeout=MAP_VIEW_TIMEOUT):
        super().__init__(timeout=timeout)
        self.universe = current_universe()
        self.bind_owner()
        self.message = None
        self.date = date
        self.sections = sections
        self.channel = channel
        self.ping = ping
        self.render()

    def render(self, outcome=None, error=None):
        self.clear_items()
        # Previewed with the ping line in place, but sent silently below, so
        # what you approve is exactly what gets posted.
        container = build_changelog_container(
            self.date, self.sections, ping=self.ping
        )
        container.add_item(discord.ui.Separator())

        if outcome is not None:
            container.add_item(discord.ui.TextDisplay(outcome))
            self.add_item(container)
            return

        note = (
            f"-# Posting to {self.channel.mention}"
            + ("  ·  pinging the changelog role" if self.ping else "  ·  no ping")
        )
        if error:
            note += f"\n-# ⚠️ Couldn't post: {error}"
        container.add_item(discord.ui.TextDisplay(note))

        row = discord.ui.ActionRow()
        post = discord.ui.Button(
            label="Post", style=discord.ButtonStyle.success, emoji="📨"
        )
        post.callback = self.confirm_post
        row.add_item(post)

        cancel = discord.ui.Button(
            label="Cancel", style=discord.ButtonStyle.secondary
        )
        cancel.callback = self.cancel_post
        row.add_item(cancel)
        container.add_item(row)

        self.add_item(container)

    @keeps_context
    async def confirm_post(self, interaction):
        await interaction.response.defer()
        try:
            posted = await self.channel.send(
                view=build_changelog_card(self.date, self.sections, ping=self.ping),
                allowed_mentions=(
                    discord.AllowedMentions(roles=True) if self.ping else SILENT
                ),
            )
        except discord.HTTPException as error:
            # Left retryable: the Post button stays for a transient failure.
            print(f"changelog post to {self.channel.id} failed: {error}")
            self.render(error=error)
        else:
            self.render(outcome=f"-# ✅ Posted to {self.channel.mention} — {posted.jump_url}")
            self.stop()
        await interaction.edit_original_response(view=self)

    @keeps_context
    async def cancel_post(self, interaction):
        await interaction.response.defer()
        self.render(outcome="-# Cancelled. Nothing was posted.")
        self.stop()
        await interaction.edit_original_response(view=self)

@bot.command(name="changelog", hidden=True)
@is_admin()
async def admin_changelog(ctx, channel: discord.TextChannel, ping: bool, *, body: str):
    """!changelog <#channel> <true|false> <lua code block>"""
    date, sections = parse_changelog(body)
    if not sections:
        await ctx.send(view=simple_card(
            "Couldn't read any sections out of that block. Each entry needs "
            "its own table:\n"
            '```lua\n{ Title = "text", "+ green", "- red", "= blue", "white" }\n```',
            colour=discord.Color.red(),
        ))
        return

    me = ctx.guild.me if ctx.guild else None
    if me is not None and not channel.permissions_for(me).send_messages:
        await ctx.send(view=simple_card(
            f"I can't send messages in {channel.mention}.",
            colour=discord.Color.red(),
        ), allowed_mentions=SILENT)
        return

    length = sum(len(block) for block in changelog_blocks(date, sections, ping=ping))
    if length > CHANGELOG_CHARACTER_BUDGET:
        await ctx.send(view=simple_card(
            f"That changelog is {length} characters; Discord caps a card at "
            f"{CHANGELOG_CHARACTER_BUDGET}. Split it across two posts.",
            colour=discord.Color.red(),
        ))
        return

    view = ChangelogPreviewView(date, sections, channel, ping)
    view.message = await ctx.send(view=view, allowed_mentions=SILENT)

async def resolve_cup_reference(ctx, reference):
    """A cup index, a DD/MM/YYYY date, or nothing for the live cup."""
    current_index, _ = await resolve_current_cup(await fetch_entry("TodaysMap") or {})

    if reference is None:
        if current_index is None:
            await ctx.send("No daily cup index set, so there's no board to edit.")
            return None
        return current_index

    cleaned = reference.strip()
    if cleaned.isdigit():
        return int(cleaned)

    target = parse_cup_date(cleaned)
    if target is None:
        await ctx.send("Give a cup index or a date like `10/08/2026`.")
        return None
    if current_index is None:
        await ctx.send("Can't reach past cups: TodaysMap has no index.")
        return None

    # The index advances by one per cup day, so counting days back from
    # today's index lands on that day's cup.
    days_back = (cup_day_today() - target).days
    if days_back < 0:
        await ctx.send(f"`{target:%d/%m/%Y}` is in the future.")
        return None
    index = current_index - days_back
    if index < 0:
        await ctx.send(f"No cup on `{target:%d/%m/%Y}` — that's before the first one.")
        return None
    return index

async def resolve_removal_board(ctx, user_id, board, reference):
    """A removal target as (label, remove action, standing lookup).

    Returns None once it has reported why the board couldn't be resolved.
    """
    selected = board.strip().lower()

    global_board = GLOBAL_LEADERBOARDS.get(selected)
    if global_board is not None:
        scope, title, value_name = global_board
        return (
            f"the {title} leaderboard",
            functools.partial(
                delete_ordered_entry, str(user_id), datastore="Data", scope=scope
            ),
            functools.partial(
                find_player_on_ordered_board, user_id, scope, value_name
            ),
        )

    if selected == "map":
        resolved = await resolve_map_board(reference)
        if resolved is None:
            await ctx.send(
                "Give the map: `!leaderboard remove <player> map <id|name>`."
            )
            return None
        label, key, _, rows = resolved
        if rows is None and not clean_map_reference(reference).isdigit():
            # A misspelt official map would otherwise "succeed" on nothing.
            await ctx.send(f"There's no board stored for {label}.")
            return None
        return (
            label,
            functools.partial(purge_player_from_board, user_id, key),
            functools.partial(find_player_on_board, user_id, key, format_time),
        )

    if selected == "cup":
        index = await resolve_cup_reference(ctx, reference)
        if index is None:
            return None
        key = f"DailyCup_{index}"
        return (
            f"Daily Cup #{index}",
            functools.partial(purge_player_from_board, user_id, key),
            functools.partial(find_player_on_board, user_id, key, format_time),
        )

    await ctx.send(
        "Board must be `wins`, `medals`, `creators`, `map <id|name>`, or "
        "`cup [index|DD/MM/YYYY]`."
    )
    return None

class LeaderboardRemoveView(OwnedView, discord.ui.View):
    """Confirm dropping one player from one board, then report the outcome."""

    def __init__(self, notice, label, action, *, timeout=MAP_VIEW_TIMEOUT):
        super().__init__(timeout=timeout)
        self.universe = current_universe()
        self.bind_owner()
        self.message = None
        self.notice = notice
        self.label = label
        self.action = action
        self.outcome = None

        confirm = discord.ui.Button(
            label="Remove", style=discord.ButtonStyle.danger, emoji="🗑️"
        )
        confirm.callback = self.confirm_remove
        self.add_item(confirm)

        cancel = discord.ui.Button(
            label="Cancel", style=discord.ButtonStyle.secondary
        )
        cancel.callback = self.cancel_remove
        self.add_item(cancel)

    def render(self):
        return "\n".join(self.outcome or self.notice)

    @keeps_context
    async def confirm_remove(self, interaction):
        await interaction.response.defer()
        # Board edits boot a server through Luau Execution, so this sits for
        # 10-30s. Say so rather than leaving the card looking stuck.
        self.outcome = [f"⏳ Removing from {self.label}…"]
        self.clear_items()
        await interaction.edit_original_response(content=self.render(), view=self)

        if await self.action():
            self.outcome = [f"🗑️ Removed from {self.label}."]
            self.clear_items()
            # Nothing left to do, so the view is done.
            self.stop()
        else:
            self.outcome = [
                f"⚠️ Couldn't remove from {self.label}. Check the logs — if "
                f"the game saved that board as a buffer, it can only be "
                f"edited from Luau."
            ]
            self.clear_items()
            retry = discord.ui.Button(
                label="Retry", style=discord.ButtonStyle.danger, emoji="🔁"
            )
            retry.callback = self.confirm_remove
            self.add_item(retry)
        await interaction.edit_original_response(content=self.render(), view=self)

    @keeps_context
    async def cancel_remove(self, interaction):
        await interaction.response.defer()
        self.outcome = ["Cancelled. Nothing was removed."]
        self.clear_items()
        self.stop()
        await interaction.edit_original_response(content=self.render(), view=self)

async def resolve_board_key(ctx, board, reference):
    """A map or cup board as (label, datastore key), or None once reported."""
    selected = board.strip().lower()

    if selected == "map":
        resolved = await resolve_map_board(reference)
        if resolved is None:
            await ctx.send(
                f"Give the map: `!{ctx.command.qualified_name} map <id|name>`."
            )
            return None
        label, key, _, _ = resolved
        return label, key

    if selected == "cup":
        index = await resolve_cup_reference(ctx, reference)
        if index is None:
            return None
        return f"Daily Cup #{index}", f"DailyCup_{index}"

    await ctx.send(
        "Board must be `map <id|name>` or `cup [index|DD/MM/YYYY]`."
    )
    return None

@leaderboard_command.command(name="restore")
@is_admin()
async def leaderboard_restore(ctx, board: str, *, reference: str = None):
    """!leaderboard restore <map|cup> [id|name] — rewrite a board as a buffer"""
    async with ctx.typing():
        target = await resolve_board_key(ctx, board, reference)
        if target is None:
            return
        label, key = target
        status, rows, _ = await read_board_rows(key)

        if status != "ok":
            notes = {
                "missing": f"There's no board stored for {label}.",
                "unreadable": (
                    f"Couldn't read {label} — what's stored doesn't decode to "
                    f"a list of rows. Check it with tools/inspect_entry.py."
                ),
            }
            await ctx.send(view=simple_card(
                notes.get(status, f"Couldn't read {label} (`{status}`)."),
                colour=discord.Color.red(),
            ))
            return

        # Always rewritten, never skipped on the strength of the layer count:
        # a plain table holding {t = "buffer", zbase64 = ...} is indis-
        # tinguishable from a real buffer over Open Cloud, and that is exactly
        # what a broken board looks like. Luau reports what it really was.
        written, detail = await write_board_rows(key, rows)

    if not written:
        await ctx.send(view=simple_card(
            f"Couldn't rewrite {label}.\n-# {detail}",
            colour=discord.Color.red(),
        ))
        return

    was = detail.get("was") if isinstance(detail, dict) else None
    note = (
        "it was already a buffer, and has been rewritten anyway"
        if was == "buffer"
        else f"the game was seeing a **{was}** there"
    )
    await ctx.send(view=simple_card(
        f"🔧 Rewrote {label} as a buffer — {len(rows)} row(s) intact.\n"
        f"-# Before the write {note}.",
        colour=discord.Color.green(),
    ))

RAW_LEADERBOARD_ROWS = 25

def build_raw_leaderboard_view(label, board, limit=RAW_LEADERBOARD_ROWS):
    """A map or cup board as a Components V2 card with each time exactly as
    stored, so sub-millisecond differences between players show."""
    lines = []
    for pos, entry in enumerate(board[:limit]):
        if not isinstance(entry, dict):
            lines.append(f"{format_position(pos)} -- unreadable row --")
            continue
        user_id = entry.get("UserId")
        name = discord.utils.escape_markdown(
            " ".join(str(entry.get("Name") or f"User {user_id}").split())
        )
        flag = country_code_to_emoji(entry.get("Country"))
        value = entry.get("Value")
        # repr gives the shortest string that round-trips the float, so
        # every digit the game stored is there and none are invented.
        shown = repr(value) if isinstance(value, (int, float)) else "--"
        parts = [format_position(pos)]
        if flag:
            parts.append(flag)
        parts.append(f"**{name}**")
        lines.append(f"{' '.join(parts)} — `{shown}`")

    container = discord.ui.Container(accent_colour=MAP_COLOR)
    container.add_item(discord.ui.TextDisplay(
        f"## Raw times\n-# {label} · top {min(len(board), limit)} of "
        f"{len(board)} · seconds, unformatted"
    ))
    container.add_item(discord.ui.Separator())
    container.add_item(discord.ui.TextDisplay("\n".join(lines) or "No rows."))

    note = dev_universe_note()
    if note:
        container.add_item(discord.ui.TextDisplay(note))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(container)
    return view

@leaderboard_command.command(name="raw")
@is_admin()
async def leaderboard_raw(ctx, board: str, *, reference: str = None):
    """!leaderboard raw <map|cup> [id|name] — times as stored, unformatted"""
    async with ctx.typing():
        target = await resolve_board_key(ctx, board, reference)
        if target is None:
            return
        label, key = target
        rows = await fetch_board(key)

    if not rows:
        await ctx.send(view=simple_card(
            f"There's no board stored for {label}.",
            colour=discord.Color.red(),
        ))
        return

    # Names the game didn't store come from one batched lookup.
    shown = [e for e in rows[:RAW_LEADERBOARD_ROWS] if isinstance(e, dict)]
    names = await fetch_usernames([
        normalize_user_id(e.get("UserId")) for e in shown if not e.get("Name")
    ])
    for e in shown:
        if not e.get("Name"):
            name = names.get(normalize_user_id(e.get("UserId")))
            if name:
                e["Name"] = name

    await ctx.send(view=build_raw_leaderboard_view(label, rows),
                   allowed_mentions=SILENT)

@bot.command(name="communitymaps", hidden=True)
@is_admin()
async def community_maps_admin(ctx, action: str = None):
    """!communitymaps restore — rewrite Community Maps/Ids as a buffer."""
    if not action or action.strip().lower() != "restore":
        await ctx.send("Use `!communitymaps restore`.")
        return

    async with ctx.typing():
        status, entries, _ = await read_community_map_ids()
        if status != "ok":
            notes = {
                "missing": "There's no `Community Maps/Ids` entry to restore.",
                "unreadable": (
                    "Couldn't read `Community Maps/Ids` — what's stored doesn't "
                    "decode to a list of maps. Check it with "
                    "`tools/inspect_entry.py`."
                ),
            }
            await ctx.send(view=simple_card(
                notes.get(
                    status,
                    f"Couldn't read `Community Maps/Ids` (`{status}`).",
                ),
                colour=discord.Color.red(),
            ))
            return

        # Open Cloud cannot distinguish a real buffer from a plain table that
        # contains its envelope. Always rewrite; Luau reports the actual type.
        written, detail = await write_buffer_value(
            "Community Maps", "Ids", entries
        )

    if not written:
        await ctx.send(view=simple_card(
            f"Couldn't rewrite `Community Maps/Ids`.\n-# {detail}",
            colour=discord.Color.red(),
        ))
        return

    invalidate_maps_cache()
    was = detail.get("was") if isinstance(detail, dict) else None
    note = (
        "it was already a buffer, and has been rewritten anyway"
        if was == "buffer"
        else f"the game was seeing a **{was}** there"
    )
    lines = [
        f"🔧 Rewrote `Community Maps/Ids` as a buffer — "
        f"{len(entries)} map(s) intact.",
        f"-# Before the write {note}.",
    ]
    universe_note = dev_universe_note()
    if universe_note:
        lines.append(universe_note)
    await ctx.send(view=simple_card(
        "\n".join(lines), colour=discord.Color.green()
    ))

@leaderboard_command.command(name="remove")
@is_admin()
async def leaderboard_remove(ctx, player: str, board: str, *, reference: str = None):
    """!leaderboard remove <player> <wins|medals|creators|map|cup> [id|name]"""
    async with ctx.typing():
        user_id, name = await resolve_admin_target(ctx, player)
        if user_id is None:
            return

        target = await resolve_removal_board(ctx, user_id, board, reference)
        if target is None:
            return
        label, remove, find_standing = target
        standing = await find_standing()

    lines = [f"⚠️ Remove **{name}** (`{user_id}`) from {label}?"]
    lines.append(
        f"-# {standing}" if standing
        else "-# They aren't on that board right now."
    )
    lines.append("-# This deletes their entry. There is no undo.")
    note = dev_universe_note()
    if note:
        lines.append(note)

    view = LeaderboardRemoveView(lines, label, remove)
    view.message = await ctx.send(view.render(), view=view)

async def set_map_featured(ctx, map_id, featured):
    """Flip Featured on one map inside the Community Maps index."""
    state = {"name": None, "found": False, "already": False}

    def transform(entries):
        if not isinstance(entries, list):
            return None
        for entry in entries:
            if isinstance(entry, dict) and entry.get("Id") == map_id:
                state["found"] = True
                state["name"] = entry.get("Name") or "Unnamed Map"
                if bool(entry.get("Featured")) == featured:
                    state["already"] = True
                    return None
                entry["Featured"] = featured
                return entries
        return None

    async with ctx.typing():
        result = await update_community_map_ids(transform)

    word = "featured" if featured else "unfeatured"
    if not state["found"]:
        await ctx.send(f"No community map with ID `{map_id}`.")
        return
    if state["already"]:
        await ctx.send(f"**{state['name']}** (`{map_id}`) is already {word}.")
        return
    if result != "ok":
        await ctx.send(
            f"Failed to update `{map_id}` ({result}). The map list was left "
            f"untouched — check the logs."
        )
        return

    invalidate_maps_cache()
    icon = "🌟" if featured else "☆"
    lines = [f"{icon} **{state['name']}** (`{map_id}`) is now {word}."]
    note = dev_universe_note()
    if note:
        lines.append(note)
    await ctx.send("\n".join(lines))

@bot.command(name="feature", hidden=True)
@is_admin()
async def admin_feature(ctx, map_id: int):
    """Mark a community map as featured."""
    await set_map_featured(ctx, map_id, True)

@bot.command(name="unfeature", hidden=True)
@is_admin()
async def admin_unfeature(ctx, map_id: int):
    """Take the featured mark off a community map."""
    await set_map_featured(ctx, map_id, False)

def map_delete_targets(map_id):
    """Everything keyed to a map, as (label, datastore, key) for retrying."""
    return [
        ("map entry", "Community Maps", str(map_id)),
        ("leaderboard", "Leaderboards", MAP_LEADERBOARD_KEY.format(id=map_id)),
    ]

async def perform_map_delete(map_id):
    """Drop a map from the index, then delete everything keyed to it.

    Returns (status, name, leftovers), leftovers being the delete targets
    that failed, so each can be retried on its own. The index write goes
    first, so a failure there can't leave the map half-deleted.
    """
    state = {"name": None, "found": False}

    def transform(entries):
        if not isinstance(entries, list):
            return None
        for position, entry in enumerate(entries):
            if isinstance(entry, dict) and entry.get("Id") == map_id:
                state["found"] = True
                state["name"] = entry.get("Name") or "Unnamed Map"
                return entries[:position] + entries[position + 1:]
        return None

    result = await update_community_map_ids(transform)
    if not state["found"]:
        return "missing", None, []
    if result != "ok":
        return result, state["name"], []

    invalidate_maps_cache()

    # The map's own entry and its leaderboard are both keyed by the map ID.
    targets = map_delete_targets(map_id)
    outcomes = await asyncio.gather(*(
        delete_entry_resource(key, datastore) for _, datastore, key in targets
    ))
    leftovers = [t for t, deleted in zip(targets, outcomes) if not deleted]
    return "ok", state["name"], leftovers

class DeleteMapView(CardView):
    """The map about to be deleted, with the confirmation on it."""

    def __init__(self, entry, *, headshot=None, creator_text="Unknown",
                 thumbnail=None, timeout=MAP_VIEW_TIMEOUT):
        super().__init__(timeout=timeout)
        self.entry = entry
        self.pending = []

        map_id = entry.get("Id")
        container = build_map_container(
            entry,
            headshot=headshot,
            creator_text=creator_text,
            thumbnail=thumbnail,
            accent_colour=discord.Color.red(),
            banner=("### ⚠️ Delete this map?\n"
                    "-# Removes it from the index of ~85k maps and deletes its "
                    "entry. There is no undo."),
        )

        row = discord.ui.ActionRow()
        confirm = discord.ui.Button(
            label="Delete", style=discord.ButtonStyle.danger, emoji="🗑️"
        )
        confirm.callback = self.confirm_delete
        row.add_item(confirm)

        cancel = discord.ui.Button(
            label="Cancel", style=discord.ButtonStyle.secondary
        )
        cancel.callback = self.cancel_delete
        row.add_item(cancel)
        container.add_item(row)

        note = dev_universe_note()
        if note:
            container.add_item(discord.ui.TextDisplay(note))

        self.add_item(container)

    def finish(self, text, colour, *, retries=None, retry_all=False):
        """Replace the card with an outcome, plus buttons for what failed."""
        self.clear_items()
        container = discord.ui.Container(accent_colour=colour)
        container.add_item(discord.ui.TextDisplay(text))

        row = discord.ui.ActionRow()
        for target in retries or []:
            button = discord.ui.Button(
                label=f"Retry {target[0]}",
                style=discord.ButtonStyle.danger,
                emoji="🔁",
            )
            button.callback = self.make_retry(target)
            row.add_item(button)
        if retry_all:
            button = discord.ui.Button(
                label="Retry", style=discord.ButtonStyle.danger, emoji="🔁"
            )
            button.callback = self.confirm_delete
            row.add_item(button)
        if row.children:
            container.add_item(row)
        else:
            # Nothing left to retry, so the view is done.
            self.stop()

        note = dev_universe_note()
        if note:
            container.add_item(discord.ui.TextDisplay(note))
        self.add_item(container)

    def report_partial(self, name, map_id, leftovers):
        self.pending = leftovers
        if not leftovers:
            self.finish(
                f"🗑️ Deleted **{name}** (`{map_id}`).\n"
                f"-# Removed from the index, along with its entry and leaderboard.",
                discord.Color.red(),
            )
            return
        missed = " and ".join(f"its {label}" for label, _, _ in leftovers)
        self.finish(
            f"🗑️ Deleted **{name}** (`{map_id}`).\n"
            f"-# ⚠️ Index updated, but couldn't delete {missed}.",
            discord.Color.orange(),
            retries=leftovers,
        )

    def make_retry(self, target):
        """A callback retrying exactly one failed deletion."""
        label, datastore, key = target

        async def retry(interaction):
            universe = _active_universe.set(self.universe)
            invoker = _active_invoker.set(self.owner_id)
            try:
                await interaction.response.defer()
                if await delete_entry_resource(key, datastore):
                    self.pending = [t for t in self.pending if t != target]
                    self.report_partial(
                        self.entry.get("Name") or "Unnamed Map",
                        self.entry.get("Id"), self.pending,
                    )
                else:
                    missed = " and ".join(f"its {l}" for l, _, _ in self.pending)
                    self.finish(
                        f"🔁 Retrying **{label}** failed again.\n"
                        f"-# Still undeleted: {missed}. Check the logs.",
                        discord.Color.orange(),
                        retries=self.pending,
                    )
                await interaction.edit_original_response(view=self)
            finally:
                _active_universe.reset(universe)
                _active_invoker.reset(invoker)

        return retry

    @keeps_context
    async def confirm_delete(self, interaction):
        await interaction.response.defer()
        map_id = self.entry.get("Id")
        name = self.entry.get("Name") or "Unnamed Map"

        status, deleted_name, leftovers = await perform_map_delete(map_id)
        if status == "missing":
            self.finish(f"No community map with ID `{map_id}`.",
                        discord.Color.red())
        elif status != "ok":
            self.finish(
                f"Failed to remove **{name}** (`{map_id}`) from the index "
                f"({status}). Nothing was deleted — check the logs.",
                discord.Color.orange(),
                retry_all=True,
            )
        else:
            self.report_partial(deleted_name, map_id, leftovers)

        await interaction.edit_original_response(view=self)

    @keeps_context
    async def cancel_delete(self, interaction):
        await interaction.response.defer()
        name = self.entry.get("Name") or "Unnamed Map"
        self.finish(f"Cancelled. **{name}** was not touched.",
                    discord.Color.greyple())
        await interaction.edit_original_response(view=self)

@bot.command(name="deletemap", hidden=True)
@is_admin()
async def admin_delete_map(ctx, map_id: int):
    """Remove a map from the index and delete its entry. Irreversible."""
    async with ctx.typing():
        maps_by_id = await get_community_maps()
        if not maps_by_id:
            await ctx.send("Failed to fetch the community map list.")
            return

        entry = maps_by_id.get(map_id)
        if entry is None:
            await ctx.send(f"No community map with ID `{map_id}`.")
            return

        creator_id = entry.get("Creator")
        creator = await fetch_username(creator_id) if creator_id else None
        creator_text = (f"@{creator}" if creator
                        else f"User {creator_id}" if creator_id else "Unknown")
        headshot = None
        if creator_id:
            headshot = (await fetch_headshots([creator_id])).get(creator_id)
        thumbnail = await fetch_map_thumbnail(entry)

    view = DeleteMapView(entry, headshot=headshot, creator_text=creator_text,
                         thumbnail=thumbnail)
    view.message = await ctx.send(view=view)

async def find_discord_user(ctx, query):
    """Resolve a Discord mention, ID, or username to a user."""
    cleaned = query.strip()
    mention = re.fullmatch(r"<@!?(\d+)>", cleaned)
    if mention:
        cleaned = mention.group(1)

    if cleaned.isdigit():
        user = bot.get_user(int(cleaned))
        if user is not None:
            return user
        try:
            return await bot.fetch_user(int(cleaned))
        except discord.HTTPException:
            return None

    name = cleaned.lstrip("@").lower()
    if ctx.guild is not None:
        # query_members goes over the gateway, so it works without the
        # privileged members intent.
        try:
            found = await ctx.guild.query_members(query=name, limit=10)
        except (discord.HTTPException, asyncio.TimeoutError):
            found = []
        for member in found:
            if name in (member.name.lower(), member.display_name.lower()):
                return member
        if found:
            return found[0]

    return discord.utils.find(lambda u: u.name.lower() == name, bot.users)

async def resolve_lookup(ctx, query):
    """Work out who a query refers to, on either side of a link.

    Returns (roblox_id, roblox_name, discord_user, source) where source
    names how the query was read.
    """
    linked = await fetch_entry("Linked", datastore=ACCOUNT_LINK_DATASTORE)
    linked = linked if isinstance(linked, dict) else {}

    # Linked maps Discord account -> Roblox user, so invert it for the
    # other direction.
    by_roblox = {}
    for account_id, user_id in linked.items():
        try:
            by_roblox[int(user_id)] = int(account_id)
        except (TypeError, ValueError):
            continue

    cleaned = query.strip()
    roblox_id = roblox_name = None
    account_id = None
    source = None

    if cleaned.isdigit():
        number = int(cleaned)
        if cleaned in linked:
            account_id, source = number, "Discord ID"
            roblox_id = int(linked[cleaned])
        elif number in by_roblox:
            roblox_id, source = number, "Roblox ID"
            account_id = by_roblox[number]
        else:
            # Unlinked: decide which side it is by asking Roblox first.
            roblox_name = await fetch_username(number)
            if roblox_name:
                roblox_id, source = number, "Roblox ID"
            else:
                account_id, source = number, "Discord ID"
    else:
        roblox_id, roblox_name = await fetch_user_id(cleaned.lstrip("@"))
        if roblox_id is not None:
            source = "Roblox username"
            account_id = by_roblox.get(int(roblox_id))
        else:
            discord_user = await find_discord_user(ctx, cleaned)
            if discord_user is None:
                return None, None, None, None
            account_id, source = discord_user.id, "Discord username"
            raw = linked.get(str(discord_user.id))
            roblox_id = int(raw) if raw is not None else None

    if roblox_id is not None and not roblox_name:
        roblox_name = await fetch_username(roblox_id)

    discord_user = None
    if account_id is not None:
        discord_user = bot.get_user(account_id)
        if discord_user is None:
            try:
                discord_user = await bot.fetch_user(account_id)
            except discord.HTTPException:
                discord_user = None

    return roblox_id, roblox_name, discord_user or account_id, source

@bot.command(name="lookup", hidden=True)
@is_admin()
async def admin_lookup(ctx, *, query: str):
    """Find the linked Roblox and Discord accounts behind any ID or username."""
    async with ctx.typing():
        roblox_id, roblox_name, discord_side, source = await resolve_lookup(ctx, query)

        if roblox_id is None and discord_side is None:
            await ctx.send(f"Couldn't find anyone matching `{query.strip()}`.")
            return

        headshot = None
        if roblox_id is not None:
            headshot = (await fetch_headshots([roblox_id])).get(roblox_id)

    if isinstance(discord_side, int):
        discord_line = f"`{discord_side}`\n-# account not reachable"
        account_id = discord_side
    elif discord_side is not None:
        discord_line = f"{discord_side.mention} · **{discord_side}**\n-# `{discord_side.id}`"
        account_id = discord_side.id
    else:
        discord_line = "-# not linked"
        account_id = None

    if roblox_id is not None:
        roblox_line = f"**{roblox_name or 'Unknown'}**\n-# `{roblox_id}`"
    else:
        roblox_line = "-# not linked"

    linked_both = roblox_id is not None and account_id is not None
    heading = ("## 🔗 Linked accounts" if linked_both
               else "## 🔎 Lookup\n-# these accounts are not linked")

    container = discord.ui.Container(
        accent_colour=PROFILE_COLOR if linked_both else discord.Color.greyple()
    )
    body = discord.ui.TextDisplay(
        f"{heading}\n\n"
        f"🎮 **Roblox**\n{roblox_line}\n\n"
        f"💬 **Discord**\n{discord_line}"
    )
    if headshot:
        container.add_item(discord.ui.Section(
            body, accessory=discord.ui.Thumbnail(media=headshot)
        ))
    else:
        container.add_item(body)

    container.add_item(discord.ui.TextDisplay(f"-# matched by {source}"))
    note = dev_universe_note()
    if note:
        container.add_item(discord.ui.TextDisplay(note))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(container)
    await ctx.send(view=view)

def datastore_debug_json_default(value):
    """Keep diagnostic output JSON-serializable without discarding bytes."""
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        return {
            "pythonType": type(value).__name__,
            "utf8": text,
            "base64": base64.b64encode(raw).decode("ascii"),
        }
    return {
        "pythonType": type(value).__name__,
        "repr": repr(value),
    }

@bot.command(name="debuglinked", hidden=True)
@is_admin()
async def admin_debug_linked(ctx):
    """Attach the raw and decoded AccountLinking/Linked datastore value."""
    async with ctx.typing():
        status, resource = await fetch_entry_resource(
            "Linked", ACCOUNT_LINK_DATASTORE, fresh=True
        )
        raw_value = resource.get("value") if isinstance(resource, dict) else None
        report = {
            "universeId": current_universe(),
            "dataStore": ACCOUNT_LINK_DATASTORE,
            "entry": "Linked",
            "fetchStatus": status,
            "resource": resource,
            "rawValuePythonType": type(raw_value).__name__,
            "rawValueKeys": (
                [str(key) for key in raw_value.keys()]
                if isinstance(raw_value, dict) else None
            ),
            "rawValueFieldTypes": (
                {
                    str(key): type(value).__name__
                    for key, value in raw_value.items()
                }
                if isinstance(raw_value, dict) else None
            ),
        }

        try:
            decoded = decode_json_value(raw_value)
        except Exception as error:
            report["decodeError"] = {
                "type": type(error).__name__,
                "message": str(error),
                "traceback": traceback.format_exc(),
            }
        else:
            report["decodedPythonType"] = type(decoded).__name__
            report["decodedValue"] = decoded

        payload = json.dumps(
            report,
            indent=2,
            ensure_ascii=False,
            default=datastore_debug_json_default,
        ).encode("utf-8")

    await ctx.send(
        "Fresh `AccountLinking/Linked` diagnostic:",
        file=discord.File(
            io.BytesIO(payload), filename="account-linking-linked-debug.json"
        ),
    )

class PagedListView(CardView):
    """Any long list of preformatted lines, paged."""

    def __init__(self, heading, lines, *, subtitle=None, footer=None,
                 colour=PROFILE_COLOR, per_page=DATASTORE_PER_PAGE,
                 parent=None):
        super().__init__(parent=parent)
        self.heading = heading
        self.lines = lines
        self.subtitle = subtitle
        self.footer = footer
        self.colour = colour
        self.per_page = per_page
        self.page = 0
        self.render()

    @property
    def page_count(self):
        return max(1, -(-len(self.lines) // self.per_page))

    def render(self):
        self.clear_items()
        container = discord.ui.Container(accent_colour=self.colour)

        heading = f"## {self.heading}"
        if self.subtitle:
            heading += f"\n-# {self.subtitle}"
        if self.page_count > 1:
            heading += f" · page {self.page + 1}/{self.page_count}"
        container.add_item(discord.ui.TextDisplay(heading))
        container.add_item(discord.ui.Separator())

        start = self.page * self.per_page
        container.add_item(discord.ui.TextDisplay(
            "\n".join(self.lines[start:start + self.per_page])
        ))

        if self.footer:
            container.add_item(discord.ui.TextDisplay(f"-# {self.footer}"))
        note = dev_universe_note()
        if note:
            container.add_item(discord.ui.TextDisplay(note))

        row = discord.ui.ActionRow()
        if self.page_count > 1:
            previous = discord.ui.Button(
                label="Previous", style=discord.ButtonStyle.secondary, emoji="◀️",
                disabled=self.page == 0,
            )
            previous.callback = self.previous_page
            row.add_item(previous)

            following = discord.ui.Button(
                label="Next", style=discord.ButtonStyle.secondary, emoji="▶️",
                disabled=self.page >= self.page_count - 1,
            )
            following.callback = self.next_page
            row.add_item(following)

        back = self.make_back_button()
        if back is not None:
            row.add_item(back)
        if row.children:
            container.add_item(row)

        self.add_item(container)

    async def show_page(self, interaction, page):
        self.page = max(0, min(page, self.page_count - 1))
        self.render()
        await interaction.response.edit_message(view=self)

    @keeps_context
    async def previous_page(self, interaction):
        await self.show_page(interaction, self.page - 1)

    @keeps_context
    async def next_page(self, interaction):
        await self.show_page(interaction, self.page + 1)

DATASTORE_USAGE = (
    "**`!datastore list`** — every data store in the universe\n"
    "**`!datastore list <store> [prefix]`** — the keys in one store\n"
    "**`!datastore get <store> <key> [--raw]`** — one entry, buffers decoded\n"
    "**`!datastore find <text>`** — every store with a key starting with it\n"
    "\n"
    "-# `--no-digits` on `list` hides names made only of digits — the "
    "per-player keys — to show what else a store holds.\n"
    "-# `find <user id>` shows every store with an entry for that player.\n"
    "\n"
    "-# A store whose name has spaces needs quoting: "
    "`!datastore list \"Daily Cup Submissions\"`.\n"
    "-# `--raw` shows the stored envelope and its ETag instead of the "
    "decoded value.\n"
    "-# Ordered stores are a separate API — see `!o_datastore`.\n"
    "-# `!dev_datastore` does the same against the test universe."
)

ORDERED_DATASTORE_USAGE = (
    "**`!o_datastore list`** — the ordered stores this bot reads\n"
    "**`!o_datastore list <store> <scope>`** — top entries of one scope\n"
    "**`!o_datastore get <store> <scope> <key>`** — one entry\n"
    "\n"
    "-# Ordered stores are always scoped: `!o_datastore list Data Wins`.\n"
    "-# Open Cloud has no endpoint that enumerates ordered stores or their "
    "scopes, so the bare `list` reports what this bot is configured to use.\n"
    "-# `!dev_o_datastore` does the same against the test universe."
)

def datastore_failure_text(status, *, store=None, key=None, listing=True):
    """Why a read failed, in terms of what the admin can do about it."""
    if status == "forbidden":
        scope = (
            "`universe-datastores.control:list` and "
            "`universe-datastores.objects:list`" if listing
            else "`universe-datastores.objects:read`"
        )
        return (
            f"The API key isn't allowed to do that — it needs {scope} on this "
            f"universe."
        )
    if status == "missing":
        if key is not None:
            return f"No entry `{key}` in `{store}`."
        if store is not None:
            return (
                f"No data store named `{store}` — or it holds nothing. Run "
                f"`!datastore list` for the names."
            )
        return "Nothing came back."
    if status == "rejected":
        return "Roblox rejected that request. Check the logs for the reason."
    return f"Couldn't read that (`{status}`). Check the logs."

def datastore_value_text(value):
    """A decoded value as text, with the code-block language to show it in."""
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        try:
            return raw.decode("utf-8"), ""
        except UnicodeDecodeError:
            return f"{len(raw)} bytes, not UTF-8:\n{raw[:512].hex(' ')}", ""
    return json.dumps(
        value, indent=2, ensure_ascii=False, default=datastore_debug_json_default
    ), "json"

def describe_entry_storage(layers, raw_value):
    """How the entry is stored, in the terms tools/inspect_entry.py uses."""
    if not layers:
        return (
            "📄 stored as a **plain table**, not a buffer — which only matters "
            "where the game reads it back with `buffer.tostring`"
        )
    if layers > 1:
        return (
            f"⚠️ **{layers} buffer layers**, one inside the next — the game "
            f"unwraps one and finds an envelope where the rows should be"
        )
    return f"🧊 stored as a **Luau buffer** (`{buffer_encoding_field(raw_value)}`)"

def entry_revision_note(resource):
    """A one-line revision/ETag footer, or None when Roblox sent neither."""
    if not isinstance(resource, dict):
        return None
    bits = []
    revision = resource.get("revisionId")
    if revision:
        bits.append(f"revision `{revision}`")

    stamp = resource.get("revisionCreateTime") or resource.get("createTime")
    if isinstance(stamp, str):
        try:
            moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            bits.append(f"written <t:{int(moment.timestamp())}:R>")
        except ValueError:
            pass

    etag = resource.get("etag")
    if etag:
        bits.append(f"etag `{str(etag)[:32]}`")
    return " · ".join(bits) if bits else None

def datastore_filename(*parts):
    """A filename Discord accepts, built from store and key names."""
    cleaned = [
        re.sub(r"[^A-Za-z0-9._-]+", "-", str(part)).strip("-") or "entry"
        for part in parts
    ]
    return ("-".join(cleaned))[:80] + ".json"

async def send_datastore_value(ctx, title, text, language, notes, *, name_parts):
    """The value in a card, or attached whole once it outgrows one."""
    lines = [title, *[note for note in notes if note]]

    if len(text) <= DATASTORE_VALUE_BUDGET:
        # A value holding a fence of its own would end the block early.
        fenced = text.replace("```", "``​`")
        # simple_card adds the dev-universe note itself.
        await ctx.send(view=simple_card(
            "\n".join(lines) + f"\n```{language}\n{fenced}\n```"
        ))
        return

    lines.append(f"-# {len(text)} characters — attached rather than inlined.")
    note = dev_universe_note()
    if note:
        lines.append(note)
    await ctx.send(
        "\n".join(lines),
        file=discord.File(io.BytesIO(text.encode("utf-8")),
                          filename=datastore_filename(*name_parts)),
    )

async def datastore_list_reply(ctx, arguments, *, hide_digits=False):
    """!datastore list [store] [prefix] [--no-digits]"""
    store = arguments[0] if arguments else None
    prefix = " ".join(arguments[1:]) or None

    async with ctx.typing():
        if store is None:
            status, names, truncated = await list_data_stores()
        elif hide_digits and not prefix:
            status, names, truncated = await list_data_store_named_keys(store)
        else:
            status, names, truncated = await list_data_store_keys(store, prefix)
    if hide_digits:
        names = [name for name in names if not str(name).isdigit()]

    if status != "ok":
        await ctx.send(view=simple_card(
            datastore_failure_text(status, store=store),
            colour=discord.Color.red(),
        ))
        return

    if not names:
        if hide_digits:
            empty = (f"Every key in `{store}` is all digits."
                     if store is not None else "Every store name is all digits.")
        elif store is None:
            empty = "This universe has no data stores the key can see."
        elif prefix:
            empty = f"No keys in `{store}` starting with `{prefix}`."
        else:
            empty = f"`{store}` holds no keys."
        await ctx.send(view=simple_card(empty, colour=discord.Color.greyple()))
        return

    lines = [
        f"`{position:>3}.` `{name}`"
        for position, name in enumerate(names, 1)
    ]
    counted = f"{len(names)} {'key' if store is not None else 'store'}"
    if len(names) != 1:
        counted += "s"

    if store is None:
        heading = "🗄️ Data stores"
        subtitle = counted
        footer = (
            "Ordered stores (Wins, Medals, Creator Points) aren't listed here "
            "— they're a separate API. Use `!o_datastore`."
        )
    else:
        heading = f"🔑 `{store}`"
        subtitle = counted + (f" starting with `{prefix}`" if prefix else "")
        if hide_digits:
            subtitle += " · all-digit keys hidden"
        footer = "Read one with `!datastore get`."

    if truncated:
        footer = (
            f"Stopped at {DATASTORE_LIST_LIMIT} — there are more. "
            f"Narrow it with a prefix: `!datastore list <store> <prefix>`."
        )

    view = PagedListView(heading, lines, subtitle=subtitle, footer=footer)
    view.message = await ctx.send(view=view)

# Keys shown per store in !datastore find.
DATASTORE_FIND_KEYS = 5

async def datastore_find_reply(ctx, text):
    """!datastore find <text>: every store holding a key that starts with it."""
    text = text.strip()
    if not text:
        await ctx.send(view=simple_card(
            "Give it the start of a key: `!datastore find 114213348`.",
            colour=discord.Color.red(),
        ))
        return

    async with ctx.typing():
        status, stores, _ = await list_data_stores()
        if status != "ok":
            await ctx.send(view=simple_card(
                datastore_failure_text(status), colour=discord.Color.red(),
            ))
            return

        semaphore = asyncio.Semaphore(DATASTORE_WALK_CONCURRENCY)

        async def search(store):
            async with semaphore:
                return store, await list_data_store_keys(
                    store, text, limit=DATASTORE_FIND_KEYS + 1
                )

        results = await asyncio.gather(*(search(store) for store in stores))

    found, unreadable = [], []
    for store, (status, keys, more) in results:
        if status != "ok":
            unreadable.append(store)
        elif keys:
            shown = ", ".join(f"`{key}`" for key in keys[:DATASTORE_FIND_KEYS])
            if more or len(keys) > DATASTORE_FIND_KEYS:
                shown += ", …"
            found.append(f"**`{store}`** — {shown}")

    lines = found or [f"No store has a key starting with `{text}`."]
    footer = f"Searched {len(stores)} stores. Read one with `!datastore get <store> <key>`."
    if unreadable:
        footer += f" Couldn't read {len(unreadable)}: " + ", ".join(
            f"`{store}`" for store in unreadable[:10])
    view = PagedListView(
        f"🔎 Keys starting with `{text}`", lines,
        subtitle=f"{len(found)} store{'s' if len(found) != 1 else ''}",
        footer=footer,
    )
    view.message = await ctx.send(view=view)

async def datastore_get_reply(ctx, arguments, *, raw):
    """!datastore get <store> <key> [--raw]"""
    if len(arguments) < 2:
        await ctx.send(view=simple_card(
            "Give a store and a key: `!datastore get <store> <key>`.",
            colour=discord.Color.red(),
        ))
        return

    store = arguments[0]
    # Everything after the store is the key, so an unquoted key with spaces
    # still resolves.
    key = " ".join(arguments[1:])

    async with ctx.typing():
        status, resource = await fetch_entry_resource(key, store, fresh=True)

    if status != "ok":
        await ctx.send(view=simple_card(
            datastore_failure_text(status, store=store, key=key, listing=False),
            colour=discord.Color.red(),
        ))
        return

    stored = resource.get("value") if isinstance(resource, dict) else None
    decoded, layers = unwrap_entry_value(stored)
    title = f"🗄️ `{store}` / `{key}`"

    if raw:
        text, language = json.dumps(
            resource, indent=2, ensure_ascii=False,
            default=datastore_debug_json_default,
        ), "json"
    else:
        text, language = datastore_value_text(decoded)

    notes = [describe_entry_storage(layers, stored)]
    revision = entry_revision_note(resource)
    if revision:
        notes.append(f"-# {revision}")
    if isinstance(decoded, list):
        notes.append(f"-# {len(decoded)} row(s)")
    if raw:
        notes.append("-# `--raw`: the stored envelope, not the decoded value.")

    await send_datastore_value(
        ctx, title, text, language, notes, name_parts=(store, key)
    )

@bot.command(name="datastore", hidden=True)
@is_admin()
async def admin_datastore(ctx, action: str = None, *arguments: str):
    """!datastore list [store] [prefix] [--no-digits] · get <store> <key> · find <text>"""
    verb = (action or "").strip().lower()
    flags = {argument for argument in arguments if argument.startswith("--")}
    rest = [argument for argument in arguments if argument not in flags]

    if verb == "list":
        await datastore_list_reply(ctx, rest, hide_digits="--no-digits" in flags)
    elif verb == "get":
        await datastore_get_reply(ctx, rest, raw="--raw" in flags)
    elif verb == "find":
        await datastore_find_reply(ctx, " ".join(rest))
    else:
        await ctx.send(view=simple_card(DATASTORE_USAGE, heading="🗄️ Data stores"))

async def ordered_datastore_list_reply(ctx, arguments):
    """!o_datastore list [store] [scope]"""
    if not arguments:
        # Nothing enumerates ordered stores, so report what the bot reads.
        lines = [
            f"`{position:>3}.` `Data` / `{scope}`  ·  {title}"
            for position, (scope, title, _)
            in enumerate(GLOBAL_LEADERBOARDS.values(), 1)
        ]
        await ctx.send(view=simple_card(
            "\n".join(lines)
            + "\n\n-# Open Cloud can't enumerate ordered stores or scopes, so "
              "this is what the bot is configured to read — there may be "
              "others.\n-# List one with `!o_datastore list Data Wins`.",
            heading="📊 Ordered stores",
        ))
        return

    store = arguments[0]
    scope = " ".join(arguments[1:])
    if not scope:
        await ctx.send(view=simple_card(
            "Ordered stores are always scoped: "
            "`!o_datastore list <store> <scope>`.",
            colour=discord.Color.red(),
        ))
        return

    async with ctx.typing():
        status, rows, more = await list_ordered_entries(store, scope)

    if status != "ok":
        await ctx.send(view=simple_card(
            datastore_failure_text(status, store=f"{store}/{scope}"),
            colour=discord.Color.red(),
        ))
        return

    if not rows:
        await ctx.send(view=simple_card(
            f"No entries in `{store}` / `{scope}`.",
            colour=discord.Color.greyple(),
        ))
        return

    lines = [
        f"`{position:>3}.` `{identifier}` — **{value}**"
        for position, (identifier, value) in enumerate(rows, 1)
    ]
    footer = "Read one with `!o_datastore get`."
    if more:
        footer = (
            f"Top {len(rows)} by value — there are more below them. "
            f"Read one with `!o_datastore get`."
        )

    view = PagedListView(
        f"📊 `{store}` / `{scope}`",
        lines,
        subtitle=f"{len(rows)} entr{'y' if len(rows) == 1 else 'ies'}, "
                 f"highest value first",
        footer=footer,
        colour=LEADERBOARD_COLOR,
    )
    view.message = await ctx.send(view=view)

async def ordered_datastore_get_reply(ctx, arguments):
    """!o_datastore get <store> <scope> <key>"""
    if len(arguments) < 3:
        await ctx.send(view=simple_card(
            "Give a store, a scope and a key: "
            "`!o_datastore get <store> <scope> <key>`.",
            colour=discord.Color.red(),
        ))
        return

    store = arguments[0]
    # An ordered key is a user ID, never spaced -- so the last word is the
    # key and everything between is the scope, quoted or not.
    key = arguments[-1]
    scope = " ".join(arguments[1:-1])

    async with ctx.typing():
        status, resource = await fetch_ordered_entry_resource(key, store, scope)

    if status != "ok":
        await ctx.send(view=simple_card(
            datastore_failure_text(
                status, store=f"{store}/{scope}", key=key, listing=False
            ),
            colour=discord.Color.red(),
        ))
        return

    text = json.dumps(resource, indent=2, ensure_ascii=False,
                      default=datastore_debug_json_default)
    value = resource.get("value") if isinstance(resource, dict) else None

    await send_datastore_value(
        ctx,
        f"📊 `{store}` / `{scope}` / `{key}`",
        text,
        "json",
        [f"📊 value: **{value}**"],
        name_parts=(store, scope, key),
    )

def reviews_submissions(user):
    """Map reviewers, plus the admin. Everyone else is turned away."""
    if getattr(user, "id", None) == ADMIN_USER_ID:
        return True
    return any(
        role.id == SUBMISSIONS_ROLE_ID
        for role in getattr(user, "roles", None) or []
    )

def submission_line(position, submission, maps_by_id):
    """One submission as a row: name, ID, creator, when it came in."""
    map_id = submission.get("Id")
    try:
        entry = maps_by_id.get(int(map_id)) if maps_by_id else None
    except (TypeError, ValueError):
        entry = None

    name = (entry or {}).get("Name") or "Unnamed Map"
    creator = (entry or {}).get("Creator")
    row = f"`{position:>3}.` **{name}** · `{map_id}`"
    if creator:
        row += f" · by {creator}"

    stamp = submission.get("Timestamp")
    if isinstance(stamp, (int, float)) and stamp > 0:
        row += f"\n-# submitted <t:{int(stamp)}:d>"
    return row

@bot.command(name="submissions", hidden=True)
async def submissions_command(ctx, status: str = None):
    """!submissions <accepted|pending|rejected> — the map review queue"""
    if not reviews_submissions(ctx.author):
        await ctx.send(view=simple_card(
            "That command is for map reviewers.",
            colour=discord.Color.red(),
        ))
        return

    async with ctx.typing():
        submissions = await fetch_submissions()
        if submissions is None:
            await ctx.send(view=simple_card(
                "Couldn't read `Daily Cup Submissions` / `Submissions`. "
                "Check the logs.",
                colour=discord.Color.red(),
            ))
            return

        buckets = submissions_by_status(submissions)
        wanted = (status or "").strip().lower()

        # No status asked for: report what's in each of them.
        if not wanted:
            counts = "\n".join(
                f"**{len(entries)}** {label.lower()}"
                for label, entries in sorted(
                    buckets.items(), key=lambda item: -len(item[1])
                )
            ) or "There are no submissions at all."
            remaining, total = await current_rotation_runway()
            runway = ""
            if remaining is not None:
                runway = (
                    f"\n\n🗺️ **{remaining}** accepted map"
                    f"{'s' if remaining != 1 else ''} left before the rotation "
                    f"wraps and starts replaying."
                )
            await ctx.send(view=simple_card(
                f"{counts}{runway}\n\n"
                f"-# `!submissions <accepted|pending|rejected>` lists one.",
                heading="📥 Submissions",
            ))
            return

        matched = [
            entries for label, entries in buckets.items()
            if label.lower() == wanted
        ]
        if not matched:
            known = ", ".join(f"`{label.lower()}`" for label in buckets) or "none"
            await ctx.send(view=simple_card(
                f"No submissions are marked `{wanted}`.\n"
                f"-# Statuses in use right now: {known}.",
                colour=discord.Color.greyple(),
            ))
            return

        entries = [entry for group in matched for entry in group]
        maps_by_id = await get_community_maps()

    lines = [
        submission_line(position, submission, maps_by_id)
        for position, submission in enumerate(entries, 1)
    ]
    label = wanted.capitalize()
    footer = None
    if wanted == "accepted":
        remaining, _ = accepted_rotation_runway(
            submissions, await resolve_current_map_id()
        )
        if remaining is not None:
            footer = (
                f"In rotation order. {remaining} left after today's map before "
                f"it wraps and replays from the top."
            )

    view = PagedListView(
        f"📥 {label} submissions",
        lines,
        subtitle=f"{len(entries)} map{'s' if len(entries) != 1 else ''}",
        footer=footer,
        per_page=SUBMISSIONS_PER_PAGE,
    )
    view.message = await ctx.send(view=view, allowed_mentions=SILENT)

@bot.command(name="o_datastore", hidden=True)
@is_admin()
async def admin_ordered_datastore(ctx, action: str = None, *arguments: str):
    """!o_datastore list [store] [scope] · !o_datastore get <store> <scope> <key>"""
    verb = (action or "").strip().lower()
    rest = list(arguments)

    if verb == "list":
        await ordered_datastore_list_reply(ctx, rest)
    elif verb == "get":
        await ordered_datastore_get_reply(ctx, rest)
    else:
        await ctx.send(view=simple_card(
            ORDERED_DATASTORE_USAGE, heading="📊 Ordered stores"
        ))

def simple_card(text, *, colour=PROFILE_COLOR, heading=None):
    """A one-block Components V2 card, for short replies."""
    container = discord.ui.Container(accent_colour=colour)
    if heading:
        container.add_item(discord.ui.TextDisplay(f"## {heading}"))
        container.add_item(discord.ui.Separator())
    container.add_item(discord.ui.TextDisplay(text))

    note = dev_universe_note()
    if note:
        container.add_item(discord.ui.TextDisplay(note))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(container)
    return view

# Role mentions render inside a card, so keep them from pinging.
SILENT = discord.AllowedMentions.none()

async def role_rule_badge_names(rules):
    """Resolve badge rule values to their Roblox display names."""
    wanted = {
        int(rule["value"])
        for rule in rules
        if rule.get("type") == "badge"
        and str(rule.get("value", "")).isdigit()
    }
    if not wanted:
        return {}

    badges = await fetch_universe_badges()
    names = {}
    for badge in badges:
        badge_id = badge.get("id") if isinstance(badge, dict) else None
        try:
            badge_id = int(badge_id)
        except (TypeError, ValueError):
            continue
        if badge_id not in wanted:
            continue
        names[badge_id] = (
            badge.get("displayName") or badge.get("name") or "Unknown badge"
        )
    return names


def visible_achievement_rules(rules):
    """Only conditions this build knows how to describe."""
    return [rule for rule in rules if rule.get("type") in ROLE_CONDITIONS]


def read_difficulty(names):
    """Difficulty words -> ("High Hard", None), or (None, error text): one
    difficulty, and optionally one of Low and High."""
    known = {name.lower(): name for name in MAP_DIFFICULTIES + DIFFICULTY_MODIFIERS}
    levels, modifiers = [], []
    for word in names:
        name = known.get(word.strip().lower())
        if name is None:
            return None, (f"`{word}` isn't a difficulty. Use one of: "
                          f"{', '.join(MAP_DIFFICULTIES)}, with Low or High "
                          f"before it if needed.")
        group = modifiers if name in DIFFICULTY_MODIFIERS else levels
        if name not in group:
            group.append(name)
    if len(levels) > 1:
        return None, (f"A map has one difficulty, not {' and '.join(levels)}. "
                      f"Use Low or High for in-between ones.")
    if len(modifiers) > 1:
        return None, "A difficulty can't be both Low and High."
    if not levels:
        return None, (f"{modifiers[0]} needs a difficulty with it."
                      if modifiers else "No difficulty given.")
    return " ".join(modifiers + levels), None

def parse_difficulty(text):
    """"high hard" as typed in a command -> read_difficulty."""
    return read_difficulty(re.findall(r"[^\s,/&+-]+", text))

def rule_difficulty(rule):
    """The rule's stored difficulty, or None when there's none.

    The first version stored a list. One name in it still reads; two don't
    say which side of the line the map is on, so they count as not set."""
    stored = rule.get("difficulty")
    if isinstance(stored, str):
        return parse_difficulty(stored)[0]
    if isinstance(stored, list):
        return read_difficulty([str(name) for name in stored])[0]
    return None

def difficulty_level(difficulty):
    """Where a stored difficulty sits, 0 (Low Easy) upwards."""
    *modifier, name = difficulty.split()
    step = {"Low": 0, "High": 2}[modifier[0]] if modifier else 1
    return 3 * MAP_DIFFICULTIES.index(name) + step

def difficulty_tag_names(tags):
    """The difficulty tags, Low and High included, among a post's tags."""
    known = {name.lower() for name in MAP_DIFFICULTIES + DIFFICULTY_MODIFIERS}
    return [tag.name for tag in tags if tag.name.strip().lower() in known]

def is_difficulty_post(channel):
    return (isinstance(channel, discord.Thread)
            and channel.parent_id == ACHIEVEMENT_FORUM_ID)

async def difficulty_posts(guild):
    """Every post in the achievement forum, open or archived, newest first."""
    forum = guild.get_channel(ACHIEVEMENT_FORUM_ID)
    if not isinstance(forum, discord.ForumChannel):
        print(f"Achievement forum {ACHIEVEMENT_FORUM_ID} not found in {guild.id}")
        return []
    posts = {thread.id: thread for thread in forum.threads}
    try:
        async for thread in forum.archived_threads(limit=None):
            posts.setdefault(thread.id, thread)
    except discord.HTTPException as error:
        print(f"Couldn't read archived posts in forum {forum.id}: {error}")
    return sorted(posts.values(), key=lambda post: post.id, reverse=True)

async def post_map_id(post):
    """The map ID a request post names ("ID: 90150"), or None."""
    message = post.starter_message
    if message is None:
        try:
            # A forum post's first message shares the post's ID.
            message = await post.fetch_message(post.id)
        except discord.HTTPException:
            return None
    found = re.search(r"\bID\b\W*(\d+)", message.content, re.IGNORECASE)
    return int(found.group(1)) if found else None

async def find_map_post(posts, map_id, map_name):
    """The request post for a map, or None. The title has to name the map;
    the ID in the post then settles maps that share a name."""
    wanted = " ".join((map_name or "").split()).casefold()
    matches = []
    for post in posts:
        title = " ".join(post.name.split()).casefold()
        exact = bool(wanted) and title == wanted
        has_id = re.search(rf"(?<!\d){map_id}(?!\d)", title) is not None
        if not (exact or has_id or (wanted and wanted in title)):
            continue
        if not has_id:
            posted_id = await post_map_id(post)
            if posted_id != map_id and not (exact and posted_id is None):
                continue
        matches.append(post)
    # A map asked for twice: the accepted post is the one that counts.
    accepted = [post for post in matches
                if any("accepted" in tag.name.lower() for tag in post.applied_tags)]
    return next(iter(accepted or matches), None)

async def post_difficulty(guild, map_id, map_name, *, channel=None, posts=None):
    """A map's difficulty from its request post: (difficulty, error text).
    The post the command was sent in is used unless it's for another map."""
    post = None
    if channel is not None and is_difficulty_post(channel):
        if await post_map_id(channel) in (None, map_id):
            post = channel
    if post is None:
        if posts is None:
            posts = await difficulty_posts(guild)
        post = await find_map_post(posts, map_id, map_name)
    if post is None:
        return None, f"I couldn't find a request post for map `{map_id}`."
    names = difficulty_tag_names(post.applied_tags)
    if not names:
        return None, f"{post.mention} has no difficulty tag."
    difficulty, error = read_difficulty(names)
    return difficulty, f"{post.mention}: {error}" if error else None

def achievement_role_ranks(rules):
    """{role ID: rank}, lowest rank nearest the top of the role list: badges
    0, then maps hardest first. None is a map with no difficulty stored."""
    ranks = {}
    for rule in visible_achievement_rules(rules):
        role_id = rule_role_id(rule)
        if role_id is None or role_id in SYNC_CATEGORY_ROLE_IDS:
            continue
        if rule["type"] == "badge":
            rank = 0
        else:
            difficulty = rule_difficulty(rule)
            rank = (3 * len(MAP_DIFFICULTIES) - difficulty_level(difficulty)
                    if difficulty else None)
        # A role several rules grant goes where its highest one puts it.
        known = [r for r in (rank, ranks.get(role_id)) if r is not None]
        ranks[role_id] = min(known) if known else None
    return ranks

def arrange_achievement_roles(order, ranks, *, only=None):
    """`order` (roles, top first) with the achievement roles put in place.

    `only` moves that one role ID and leaves the rest as they are; without
    it they are all gathered under the achievements header, maps without a
    difficulty last. Returns None when there's nothing to place them by.
    """
    header = next((index for index, role in enumerate(order)
                   if role.id in SYNC_CATEGORY_ROLE_IDS
                   and "achievement" in role.name.lower()), None)
    header_id = order[header].id if header is not None else None

    if only is not None:
        moving = [role for role in order if role.id == only]
        rest = [role for role in order if role.id != only]
        rank = ranks.get(only)
        placed = [(index, ranks[role.id]) for index, role in enumerate(rest)
                  if role.id in ranks]
        last = float("inf")
        rank = last if rank is None else rank
        above = [i for i, r in placed if (last if r is None else r) <= rank]
        below = [i for i, r in placed if (last if r is None else r) > rank]
        if above:
            at = above[-1] + 1
        elif below:
            at = below[0]
        else:
            at = None
    else:
        moving = sorted(
            (role for role in order if role.id in ranks),
            key=lambda role: (ranks[role.id] is None, ranks[role.id] or 0),
        )
        rest = [role for role in order if role.id not in ranks]
        # Without a header the block starts where its top role already is.
        at = next((index for index, role in enumerate(order)
                   if role.id in ranks), None)

    if header_id is not None and (only is None or at is None):
        at = next(i for i, role in enumerate(rest) if role.id == header_id) + 1
    if at is None or not moving:
        return None
    return rest[:at] + moving + rest[at:]

async def order_achievement_roles(guild, rules, *, only=None):
    """Apply arrange_achievement_roles in Discord. Returns a problem, or None."""
    # Read fresh: creating a role shifts the others and the cache lags.
    try:
        fetched = await guild.fetch_roles()
    except discord.HTTPException as error:
        return f"Couldn't order the roles — {error}."
    order = sorted((role for role in fetched if not role.is_default()),
                   key=lambda role: (role.position, role.id), reverse=True)
    arranged = arrange_achievement_roles(
        order, achievement_role_ranks(rules), only=only)
    if arranged is None:
        return ("There's no achievements header or other achievement role to "
                "place it by, so I left it where it was.")
    moved = [index for index, role in enumerate(order)
             if arranged[index].id != role.id]
    if not moved:
        return None
    top_id = guild.me.top_role.id
    mine = next((i for i, role in enumerate(order) if role.id == top_id), None)
    if mine is None or moved[0] <= mine:
        return ("The achievement roles reach above my own role, so I couldn't "
                "order them. Move my role up and run `!achievements sort`.")
    # Only from the highest role that changes place; those above stay put.
    current = {role.id: role.position for role in fetched}
    positions = {}
    for index in range(moved[0], len(arranged)):
        role, position = arranged[index], len(arranged) - index
        if current[role.id] != position:
            positions[role] = position
    if not positions:
        return None
    try:
        await guild.edit_role_positions(positions=positions,
                                        reason="Achievement role order")
    except discord.HTTPException as error:
        return f"Couldn't order the roles — {error}."
    return None


def badge_link_parts(name):
    """Keep emoji beside, but outside, a Components V2 Markdown link."""
    name = " ".join(str(name).split())
    label, emoji = [], []
    for character in name:
        codepoint = ord(character)
        is_emoji = (
            0x1F000 <= codepoint <= 0x1FAFF
            or 0x2600 <= codepoint <= 0x27BF
            or codepoint in (0x200D, 0x20E3, 0xFE0E, 0xFE0F)
        )
        (emoji if is_emoji else label).append(character)

    label_text = " ".join("".join(label).split()) or "View badge"
    label_text = (
        label_text.replace("\\", "\\\\")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )
    emoji_text = "".join(emoji).strip()
    return label_text, emoji_text

def describe_rule(rule, guild, *, admin=False, badge_names=None):
    role_id = rule_role_id(rule)
    role = guild.get_role(role_id) if guild and role_id is not None else None
    if role is not None:
        role_text = role.mention
    elif role_id is not None:
        role_text = "⚠️ **Role unavailable**"
        if admin:
            role_text += f" — it no longer exists in this server (`{role_id}`)"
    else:
        role_text = "⚠️ **Role unavailable**"
        if admin:
            role_text += (
                " — its ID was saved using the old number format and lost "
                "precision. Remove and recreate this rule."
            )

    if rule.get("type") == "badge":
        try:
            badge_id = int(rule.get("value"))
        except (TypeError, ValueError):
            badge_id = None
        badge_name = (badge_names or {}).get(badge_id)
        if badge_name and badge_id is not None:
            link_text, emoji_text = badge_link_parts(badge_name)
            badge_url = f"https://www.roblox.com/badges/{badge_id}/Badge"
            emoji_suffix = f" {emoji_text}" if emoji_text else ""
            condition = (
                f"Own badge **[{link_text}]({badge_url}){emoji_suffix}**"
            )
        else:
            condition = "Own badge **Unknown badge**"
    elif rule.get("type") == "map":
        map_id = rule.get("value")
        if map_id is not None:
            play_url = PLAY_URL_TEMPLATE.format(id=map_id)
            condition = f"Complete **[map #{map_id}]({play_url})**"
        else:
            condition = "Complete **Unknown map**"
        difficulty = rule_difficulty(rule)
        if difficulty:
            condition += f"\n**Difficulty:** {difficulty}"
        elif admin:
            condition += "\n**Difficulty:** not set"
    else:
        condition = "⚠️ Unknown requirement"
    lines = []
    if admin:
        lines.append(f"**Rule `{rule.get('id', '?')}`**")
    lines.extend((f"**Role:** {role_text}", f"**Requirement:** {condition}"))
    return "\n".join(lines)

ACHIEVEMENTS_ADD_USAGE = "!achievements add [@Role] <map|badge> <ID> [difficulty]"

# Discord allows 4,000 characters of text in one card.
ROLE_RULES_PER_PAGE = 10

def build_role_rules_view(rules, guild, *, admin=False, badge_names=None):
    """The server's achievement roles and what earns each."""
    if not rules:
        text = "No achievement roles are configured yet."
        if admin:
            text += (
                f"\n-# Add: `{ACHIEVEMENTS_ADD_USAGE}`"
            )
        return simple_card(
            text,
            heading="💎 Achievement Roles",
            colour=discord.Color.greyple(),
        )

    if admin:
        # PagedListView makes the footer's first line small text.
        footer = (
            "Remove: `!achievements remove <rule ID>`\n"
            f"-# Add: `{ACHIEVEMENTS_ADD_USAGE}`\n"
            "-# Set a map's difficulty: `!achievements difficulty <map ID> [difficulty]`\n"
            "-# Fill in difficulties and order the roles: `!achievements sort`"
        )
    else:
        footer = "Use `/sync` to update your roles."
    return PagedListView(
        "💎 Achievement Roles",
        [describe_rule(rule, guild, admin=admin, badge_names=badge_names) + "\n"
         for rule in rules],
        subtitle=f"{len(rules)} available",
        footer=footer,
        per_page=ROLE_RULES_PER_PAGE,
    )

async def achievements_card_for(ctx, username):
    """The badges and achievements card for a Roblox username, or the
    caller's linked account without one: the view, or None once
    resolve_command_user or the card has said why not. `ctx` only needs
    .author and .send."""
    user_id, canonical = await resolve_command_user(ctx, username)
    if user_id is None:
        return None
    view, error = await build_achievements_card(user_id, canonical)
    if view is None:
        await ctx.send(error)
    return view

def achievement_search_key(name):
    """A name down to its letters and digits, so case, punctuation and
    emoji don't have to be typed."""
    return "".join(c for c in str(name).casefold() if c.isalnum())

async def list_achievements():
    """Everything !achievement can open: each game badge, then each map
    achievement. `names` are what it can be found by, its own name first."""
    badges, roles, maps_by_id = await asyncio.gather(
        fetch_universe_badges(), home_achievement_roles(), get_community_maps(),
    )
    found = {}
    for badge in badges:
        found["badge", badge["id"]] = {
            "kind": "badge", "id": badge["id"], "badge": badge,
            "names": [badge_display_name(badge)],
        }
    for role, rule in roles:
        key = rule["type"], rule.get("value")
        if key in found:
            found[key]["names"].append(role.name)
        elif rule["type"] == "map":
            entry = (maps_by_id or {}).get(rule.get("value"))
            names = [role.name] + ([entry["Name"]] if (entry or {}).get("Name") else [])
            found[key] = {"kind": "map", "id": rule.get("value"), "entry": entry,
                          "rule": rule, "names": names}
    return list(found.values())

def match_achievements(achievements, query):
    """The achievements a query names: by ID, else by exact name, else by
    part of a name."""
    wanted = clean_map_reference(query)
    if wanted.isdigit():
        by_id = [item for item in achievements if str(item["id"]) == wanted]
        if by_id:
            return by_id
    key = achievement_search_key(wanted)
    if not key:
        return []
    keyed = [(item, [achievement_search_key(name) for name in item["names"]])
             for item in achievements]
    return ([item for item, names in keyed if key in names]
            or [item for item, names in keyed if any(key in name for name in names)])

async def fetch_badge_award(user_id, badge_id):
    """(owned, "Nov 18, 2026" or None) for one player and badge.

    The date comes from Open Cloud's inventory: badges.roblox.com stopped
    giving award dates without a login in March 2026. A private inventory
    has none to read, so ownership then falls back to is-owned.
    """
    data = await request_json(
        f"https://apis.roblox.com/cloud/v2/users/{user_id}/inventory-items"
        f"?maxPageSize=1&filter=badgeIds={badge_id}",
        headers={"x-api-key": API_KEY}, label="fetch_badge_award")
    award = next(iter((data or {}).get("inventoryItems") or []), None)
    if award is None:
        return await player_owns_badge(user_id, badge_id), None
    try:
        day = datetime.strptime(str(award.get("addTime"))[:10], "%Y-%m-%d")
    except ValueError:
        return True, None
    return True, f"{day:%b} {day.day}, {day.year}"

async def fetch_badge_art(badge):
    """One badge's art, large: its image asset, or the 150px icon."""
    asset_id = badge.get("displayIconImageId") or badge.get("iconImageId")
    if asset_id:
        # fetch_map_thumbnails is any image asset's thumbnail, really.
        art = await fetch_map_thumbnail_png({"Id": badge["id"], "ThumbnailId": asset_id})
        if art is not None:
            return art
    url = (await fetch_badge_icons([badge["id"]])).get(badge["id"])
    return await download_bytes(url, "fetch_badge_art") if url else None

def badge_rarity(statistics):
    """Roblox's own rarity figure: the share of the last day's players who
    earned the badge, as "4.2%", or None."""
    rate = statistics.get("winRatePercentage")
    if not isinstance(rate, (int, float)):
        return None
    # Despite the name, it's a fraction.
    percent = rate * 100
    if 0 < percent < 0.1:
        return "<0.1%"
    return f"{percent:.1f}".removesuffix(".0") + "%"

async def badge_achievement_fields(item, user_id):
    """The card's fields for a badge; user_id None leaves out whether it's
    owned."""
    badge, name = item["badge"], item["names"][0]
    statistics = badge.get("statistics") or {}
    # "500 wins" is the one kind of badge whose progress the bot can read.
    goal = re.fullmatch(r"\W*(\d[\d,]*) wins?\W*", name, re.IGNORECASE)
    (owned, date), icon_png = await asyncio.gather(
        fetch_badge_award(user_id, item["id"]) if user_id is not None
        else asyncio.sleep(0, (None, None)),
        fetch_badge_art(badge))
    progress = None
    if goal and owned is False:
        target = int(goal.group(1).replace(",", ""))
        wins = await fetch_ordered_entry(str(user_id), datastore="Data", scope="Wins")
        if wins is not None and target:
            progress = min(int(wins), target), target
    return {
        "name": name,
        "description": badge.get("displayDescription") or badge.get("description") or "",
        "category": "Wins" if goal else None, "unlocked": owned,
        "unlocked_date": date, "icon_png": icon_png, "progress": progress,
        "rarity": badge_rarity(statistics), "owners": statistics.get("awardedCount"),
    }

async def map_achievement_fields(item):
    board, thumbnail_png = await asyncio.gather(
        fetch_board(MAP_LEADERBOARD_KEY.format(id=item["id"])),
        fetch_map_thumbnail_png(item["entry"]),
    )
    map_name = (item["entry"] or {}).get("Name") or f"#{item['id']}"
    return {
        "name": item["names"][0], "description": f"Complete the map {map_name}.",
        "is_map": True, "thumbnail_png": thumbnail_png,
        "difficulty": rule_difficulty(item["rule"]),
        "completions": len(board) if board is not None else None,
    }

class AchievementCardView(CardView):
    """One achievement's image card."""

    def __init__(self, card_image, name):
        super().__init__()
        self.card_image = card_image
        gallery = discord.ui.MediaGallery()
        gallery.add_item(media="attachment://achievement.png",
                         description=f"The {name} achievement"[:256])
        self.add_item(gallery)
        note = dev_universe_note()
        if note:
            self.add_item(discord.ui.TextDisplay(note))

    def card_files(self):
        return [discord.File(io.BytesIO(self.card_image), filename="achievement.png")]

@bot.hybrid_command(name="achievement", description="Show one achievement's info")
@app_commands.describe(name="A badge or map achievement's name, or part of it")
async def achievement_command(ctx, *, name: str):
    await ctx.defer()
    if card_render is None:
        await ctx.send("Image cards need Pillow — run `!restart` to install it.")
        return
    achievements = await list_achievements()
    if not achievements:
        await ctx.send("Couldn't fetch the achievements. Try again in a moment.")
        return

    matches = match_achievements(achievements, name)
    if not matches:
        text = f"No achievement named **{discord.utils.escape_markdown(name[:100])}**."
        by_key = {achievement_search_key(known): item["names"][0]
                  for item in achievements for known in item["names"]}
        close = difflib.get_close_matches(achievement_search_key(name), by_key, n=3)
        near = list(dict.fromkeys(by_key[key] for key in close))
        if near:
            text += " Did you mean " + ", ".join(f"**{n}**" for n in near) + "?"
        await ctx.send(text, allowed_mentions=SILENT)
        return
    if len(matches) > 1:
        lines = [f"- **{item['names'][0]}** ({item['kind']} `{item['id']}`)"
                 for item in matches[:15]]
        if len(matches) > len(lines):
            lines.append(f"- and {len(matches) - len(lines)} more")
        await ctx.send(f"{len(matches)} achievements match. Use a full name or an ID:\n"
                       + "\n".join(lines), allowed_mentions=SILENT)
        return

    # Without a linked account the card is just about the achievement.
    user_id = await fetch_linked_user_id(ctx.author.id)
    username = await fetch_username(user_id) if user_id is not None else None
    if username is None:
        user_id = None
    item = matches[0]
    fields, avatar_png, background_png = await asyncio.gather(
        badge_achievement_fields(item, user_id) if item["kind"] == "badge"
        else map_achievement_fields(item),
        fetch_avatar_png(user_id) if user_id is not None else asyncio.sleep(0),
        fetch_profile_background_png(user_id) if user_id is not None
        else asyncio.sleep(0),
    )
    image = await asyncio.to_thread(
        card_render.render_achievement_card,
        username=username, avatar_png=avatar_png,
        background_png=background_png, **fields)
    view = AchievementCardView(image, fields["name"])
    view.message = await ctx.send(view=view, files=view.card_files())

class InteractionReplies:
    """Just enough of a Context for resolve_command_user: who ran a slash
    command and a way to answer its deferred response."""

    def __init__(self, interaction):
        self.author = interaction.user
        self._followup = interaction.followup

    async def send(self, content=None, **kwargs):
        return await self._followup.send(content, **kwargs)

@bot.tree.command(
    name="achievements", description="See which badges and achievements a player has earned"
)
@app_commands.describe(username="Roblox username. Uses your linked account if omitted.")
async def achievements_slash_command(
    interaction: discord.Interaction, username: str = None
):
    """The game's badges and the map achievements in one image card."""
    await interaction.response.defer()
    # Tree commands skip before_invoke, which tags the card's buttons with
    # who may press them.
    _active_invoker.set(interaction.user.id)
    view = await achievements_card_for(InteractionReplies(interaction), username)
    if view is not None:
        view.message = await interaction.followup.send(
            view=view, files=view.card_files(), wait=True
        )

# Listed in /help (the slash command is tree-only, so this is its entry);
# everything that changes the roles is admin-only.
@bot.group(name="achievements", invoke_without_command=True,
           description="See which badges and achievements a player has earned")
async def admin_achievements(ctx, username: str = None):
    """!achievements [username]: the badges and achievements card, as
    /achievements. `rules`, `add`, `remove`, `difficulty`
    and `sort` manage the roles."""
    async with ctx.typing():
        view = await achievements_card_for(ctx, username)
    if view is not None:
        view.message = await ctx.send(view=view, files=view.card_files())

@admin_achievements.command(name="rules")
async def admin_achievements_rules(ctx):
    """!achievements rules: the server's achievement roles and what earns each."""
    if ctx.guild is None:
        await ctx.send("This command only works inside a server.")
        return
    async with ctx.typing():
        rules = visible_achievement_rules(await fetch_role_rules(ctx.guild.id))
        badge_names = await role_rule_badge_names(rules)
    view = build_role_rules_view(
        rules, ctx.guild, admin=ctx.author.id == ADMIN_USER_ID,
        badge_names=badge_names,
    )
    message = await ctx.send(view=view, allowed_mentions=SILENT)
    if isinstance(view, PagedListView):
        view.message = message

async def achievement_error(ctx, text):
    await ctx.send(view=simple_card(text, colour=discord.Color.red()),
                   allowed_mentions=SILENT)

@admin_achievements.command(name="add")
@is_admin()
async def admin_achievements_add(ctx, role: Optional[discord.Role],
                                 condition: str, value: str, *,
                                 difficulty: str = None):
    """!achievements add [@role] <badge|map> <id> [difficulty]

    Without a role, one is created with the map's or badge's name. Without a
    difficulty, a map's comes from the tags on its request post.
    """
    kind = condition.strip().lower()
    if kind not in ROLE_CONDITIONS:
        await achievement_error(
            ctx, f"Condition must be one of: {', '.join(ROLE_CONDITIONS)}.\n"
                 f"-# `{ACHIEVEMENTS_ADD_USAGE}`")
        return
    if not (value.isascii() and value.isdigit()):
        await achievement_error(
            ctx, f"`{value}` isn't a {kind} ID.\n-# `{ACHIEVEMENTS_ADD_USAGE}`")
        return
    if kind == "badge" and difficulty:
        await achievement_error(ctx, "Only maps have a difficulty.")
        return
    if ctx.guild is None:
        await achievement_error(ctx, "This command only works inside a server.")
        return
    if role is not None and manageable_role(ctx.guild, role.id) is None:
        await achievement_error(
            ctx, f"I can't manage {role.mention} — it's above me in the role "
                 f"list, or I'm missing Manage Roles.")
        return
    if role is None and not ctx.guild.me.guild_permissions.manage_roles:
        await achievement_error(ctx, "I need **Manage Roles** to create the role.")
        return

    async with ctx.typing():
        await add_achievement(ctx, role, kind, int(value), difficulty)

async def add_achievement(ctx, role, kind, value, difficulty):
    """The rest of !achievements add, once its arguments make sense."""
    guild = ctx.guild
    name = None
    if kind == "map":
        name = ((await get_community_maps() or {}).get(value) or {}).get("Name")
    elif role is None:
        name = next((badge_display_name(badge)
                     for badge in await fetch_universe_badges()
                     if badge.get("id") == value), None)
    name = " ".join(str(name or "").split())[:100]

    if role is None:
        if not name:
            await achievement_error(
                ctx, f"I couldn't find {kind} `{value}`, so I have no name for "
                     f"its role. Check the ID, or pass a role.")
            return
        same = next((r for r in guild.roles
                     if r.name.casefold() == name.casefold()), None)
        if same is not None:
            await achievement_error(
                ctx, f"There's already a role called {same.mention}. To use it: "
                     f"`!achievements add {same.id} {kind} {value}`")
            return

    if kind == "map":
        if difficulty:
            difficulty, error = parse_difficulty(difficulty)
        else:
            difficulty, error = await post_difficulty(
                guild, value, name, channel=ctx.channel)
            if error:
                error += ("\n-# Fix the post, run this inside it, or put the "
                          "difficulty at the end of the command.")
        if error:
            await achievement_error(ctx, error)
            return

    created = role is None
    if created:
        try:
            role = await guild.create_role(
                name=name, reason=f"Achievement for {kind} {value}")
        except discord.HTTPException as error:
            await achievement_error(ctx, f"Couldn't create the role — {error}.")
            return

    state = {"duplicate": None, "rule": None, "rules": []}

    def mutate(rules):
        state["duplicate"] = None
        for existing in rules:
            # A new role for something that already has one is a duplicate too,
            # unless that one was deleted.
            existing_id = rule_role_id(existing)
            if (existing.get("type") == kind and existing.get("value") == value
                    and (existing_id == role.id
                         or created and existing_id is not None
                         and guild.get_role(existing_id) is not None)):
                state["duplicate"] = existing
                return None
        rule = {
            "id": secrets.token_hex(3),
            # Snowflakes must be strings: JSON numbers cannot represent all
            # 19 digits exactly and Roblox otherwise returns scientific notation.
            "role": str(role.id),
            "type": kind,
            "value": value,
        }
        if difficulty:
            rule["difficulty"] = difficulty
        state["rule"] = rule
        state["rules"] = rules + [rule]
        return state["rules"]

    result = await save_role_rules(guild.id, mutate)

    if state["duplicate"] is not None or result != "ok":
        if created:
            try:
                await role.delete(reason="Its achievement wasn't saved")
            except discord.HTTPException as error:
                print(f"Couldn't delete unused role {role.id}: {error}")
        if state["duplicate"] is not None:
            await ctx.send(view=simple_card(
                "That achievement already exists.\n\n"
                + describe_rule(state["duplicate"], guild, admin=True),
                colour=discord.Color.greyple()), allowed_mentions=SILENT)
        else:
            await achievement_error(
                ctx, f"Couldn't save the rule ({result}). Check the logs.")
        return

    problem = await order_achievement_roles(guild, state["rules"], only=role.id)
    badge_names = await role_rule_badge_names([state["rule"]])
    text = describe_rule(state["rule"], guild, admin=True, badge_names=badge_names)
    if problem:
        text += f"\n\n⚠️ {problem}"
    if None in achievement_role_ranks(state["rules"]).values():
        text += ("\n-# Some maps have no difficulty yet, so the order may be "
                 "off. `!achievements sort` fills them in.")
    await ctx.send(view=simple_card(
        text, heading="✅ Role created and rule added" if created else "✅ Rule added",
    ), allowed_mentions=SILENT)

async def save_difficulties(guild_id, found):
    """Store {map ID: difficulty}. Returns (result, the guild's rules)."""
    state = {"rules": []}

    def mutate(rules):
        state["rules"] = [
            {**rule, "difficulty": found[rule["value"]]}
            if rule.get("type") == "map" and rule.get("value") in found else rule
            for rule in rules
        ]
        return state["rules"]

    return await save_role_rules(guild_id, mutate), state["rules"]

@admin_achievements.command(name="difficulty")
@is_admin()
async def admin_achievements_difficulty(ctx, map_id: int, *, difficulty: str = None):
    """!achievements difficulty <map id> [difficulty]: from its post if omitted"""
    if ctx.guild is None:
        await achievement_error(ctx, "This command only works inside a server.")
        return
    async with ctx.typing():
        rules = await fetch_role_rules(ctx.guild.id)
        mine = [rule for rule in rules
                if rule.get("type") == "map" and rule.get("value") == map_id]
        if not mine:
            await achievement_error(ctx, f"Map `{map_id}` isn't an achievement.")
            return
        if difficulty:
            difficulty, error = parse_difficulty(difficulty)
        else:
            entry = (await get_community_maps() or {}).get(map_id) or {}
            difficulty, error = await post_difficulty(
                ctx.guild, map_id, entry.get("Name"), channel=ctx.channel)
        if error:
            await achievement_error(ctx, error)
            return
        result, rules = await save_difficulties(ctx.guild.id, {map_id: difficulty})
        if result != "ok":
            await achievement_error(
                ctx, f"Couldn't save the change ({result}). Check the logs.")
            return
        problems = []
        for role_id in {rule_role_id(rule) for rule in mine} - {None}:
            if ctx.guild.get_role(role_id) is not None:
                problems.append(await order_achievement_roles(
                    ctx.guild, rules, only=role_id))
    text = f"Map `{map_id}` is now **{difficulty}**."
    text += "".join(f"\n\n⚠️ {problem}" for problem in problems if problem)
    await ctx.send(view=simple_card(text, heading="✅ Difficulty saved"),
                   allowed_mentions=SILENT)

@admin_achievements.command(name="sort")
@is_admin()
async def admin_achievements_sort(ctx):
    """!achievements sort: fill in missing difficulties and order every role"""
    if ctx.guild is None:
        await achievement_error(ctx, "This command only works inside a server.")
        return
    async with ctx.typing():
        rules = await fetch_role_rules(ctx.guild.id)
        missing = {rule["value"] for rule in rules
                   if rule.get("type") == "map" and rule.get("value") is not None
                   and not rule_difficulty(rule)}
        found, errors = {}, []
        if missing:
            maps_by_id = await get_community_maps() or {}
            posts = await difficulty_posts(ctx.guild)
            for map_id in sorted(missing):
                name = (maps_by_id.get(map_id) or {}).get("Name")
                difficulty, error = await post_difficulty(
                    ctx.guild, map_id, name, posts=posts)
                if error:
                    errors.append(f"- **{name or 'Unnamed'}** (`{map_id}`): {error}")
                else:
                    found[map_id] = difficulty
        if found:
            result, rules = await save_difficulties(ctx.guild.id, found)
            if result != "ok":
                await achievement_error(
                    ctx, f"Couldn't save the difficulties ({result}). Check the logs.")
                return
        problem = await order_achievement_roles(ctx.guild, rules)

    lines = [f"⚠️ {problem}" if problem else
             "The roles are in order: badges, then maps from hardest to easiest."]
    if found:
        lines.append(f"Filled in {len(found)} difficult"
                     f"{'y' if len(found) == 1 else 'ies'} from the forum.")
    if errors:
        shown = errors[:15]
        if len(errors) > len(shown):
            shown.append(f"- and {len(errors) - len(shown)} more")
        lines.append("Still without a difficulty, so placed last:\n"
                     + "\n".join(shown)
                     + "\n-# Set one with `!achievements difficulty <map ID> <difficulty>`.")
    await ctx.send(view=simple_card(
        "\n\n".join(lines), heading="↕️ Achievement roles",
        colour=discord.Color.orange() if problem or errors else PROFILE_COLOR,
    ), allowed_mentions=SILENT)

@admin_achievements.command(name="remove")
@is_admin()
async def admin_achievements_remove(ctx, rule_id: str):
    """!achievements remove <rule_id>"""
    wanted = rule_id.strip().lower()
    state = {"rule": None}

    def mutate(rules):
        for rule in rules:
            if rule.get("id") == wanted:
                state["rule"] = rule
                return [r for r in rules if r.get("id") != wanted]
        return None

    async with ctx.typing():
        result = await save_role_rules(ctx.guild.id, mutate)

    if state["rule"] is None:
        await ctx.send(view=simple_card(f"No rule with ID `{wanted}`.",
                                        colour=discord.Color.red()))
        return
    if result != "ok":
        await ctx.send(view=simple_card(
            f"Couldn't save the change ({result}). Check the logs.",
            colour=discord.Color.red(),
        ))
        return
    badge_names = await role_rule_badge_names([state["rule"]])
    await ctx.send(view=simple_card(
        describe_rule(
            state["rule"], ctx.guild, admin=True, badge_names=badge_names
        ),
        heading="🗑️ Rule removed",
        colour=discord.Color.orange(),
    ), allowed_mentions=SILENT)

@bot.command(name="testcup", hidden=True)
@commands.is_owner()
async def test_cup_announcement(
    ctx, channel: Optional[discord.TextChannel] = None, publish: bool = False
):
    """Owner-only run of the scheduled Daily Cup messages.

    Goes to DAILY_CUP_CHANNEL_ID by default, so it exercises the real path.
    Name a channel to post somewhere else: `!testcup #scratch`.
    Pass true to crosspost as well: `!testcup true` -- that reaches every
    server following an announcement channel for real, so it defaults to off.
    Always posts the image cards, whatever DAILY_CUP_IMAGE_CARDS says.
    """
    async with ctx.typing():
        posted = await publish_daily_cup_announcement(
            channel, crosspost=publish, cards=True
        )
    if not posted:
        await ctx.send(
            "Couldn't build the Daily Cup announcement. Check the bot logs "
            "for the missing Roblox data or the configured channel."
        )
        return

    if posted.id != ctx.channel.id:
        await ctx.send(f"Posted to {posted.mention}.", allowed_mentions=SILENT)

@bot.command(name="testsubmissions", hidden=True)
@commands.is_owner()
async def test_submissions_warning(
    ctx, channel: Optional[discord.TextChannel] = None, ping: bool = False
):
    """Owner-only run of the low-rotation warning, whatever the runway is.

    Goes to SUBMISSIONS_CHANNEL_ID by default, so it exercises the real
    path. Name a channel to post elsewhere: `!testsubmissions #scratch`.
    Pass true to mention the reviewer role for real: `!testsubmissions true`
    -- that pings everyone who has it, so it defaults to off.
    """
    async with ctx.typing():
        posted = await announce_low_submissions(channel, force=True, ping=ping)

    if not posted:
        await ctx.send(
            "Couldn't work out the rotation runway — today's map may not be "
            "among the accepted submissions, or Submissions wouldn't read. "
            "Check the bot logs."
        )
        return

    if posted.id != ctx.channel.id:
        await ctx.send(f"Posted to {posted.mention}.", allowed_mentions=SILENT)

# --- Tournaments -----------------------------------------------------------
# Three owners, and only the middle one lives here: Challonge holds the
# bracket, the game runs the matches, and the bot covers everything in
# between -- registration, check-in, the map veto, and the handoff into a
# match. Nothing here tries to seed or advance a bracket itself.

TOURNAMENTS_DATASTORE = "Tournaments"
# One small summary per tournament, so the scheduler can tell what is due
# without loading every record it has ever written.
TOURNAMENT_INDEX_KEY = "Index"
# Maps in a pool. Both formats spend exactly four bans, so one always
# survives: 1v1 is two players banning twice, duos are four banning once.
TOURNAMENT_POOL_SIZE = 5
# draft        -- created, nothing announced yet
# registration -- signups open
# checkin      -- registration closed, check-in open, pool revealed
# live         -- bracket started, matches running
TOURNAMENT_PHASES = ("draft", "registration", "checkin", "live",
                     "done", "cancelled")
# Phases the scheduler still has work to do in.
TOURNAMENT_OPEN_PHASES = ("draft", "registration", "checkin", "live")
TOURNAMENT_DEFAULTS = {
    "Format": "single",
    "BestOf": 3,
    # No entry cap by default; a number caps registration.
    "Cap": None,
    # Below this at check-in close the bracket is cancelled rather than built.
    # An unattended tournament that quietly makes a three-person bracket is a
    # worse outcome than one that says it fell through.
    "MinPlayers": 4,
    # Minutes before matches_start that registration closes and check-in
    # opens. This is also when the map pool is revealed.
    "CheckinMinutes": 60,
    # Minutes each player gets to check in once their match is ready.
    "MatchCheckinMinutes": 10,
}
# Stand-alone flags: they take no value, so they must not eat the next token.
TOURNAMENT_BOOL_FLAGS = ("--private", "--public")
TOURNAMENT_FLAG_FIELDS = {
    "--format": "Format",
    "--bo": "BestOf",
    "--cap": "Cap",
    "--min": "MinPlayers",
    "--checkin": "CheckinMinutes",
    "--match-checkin": "MatchCheckinMinutes",
}
TOURNAMENT_COLOR = discord.Color(0xE67E22)


TOURNAMENT_USAGE = (
    '**`!tournament create "Name" <register_start> <matches_start>`**\n'
    "-# Times take a Discord timestamp, an epoch, a UTC date, or an offset:\n"
    "-# `1790877600` · `<t:1790877600:F>` · `03/10/2026 20:00` · `+2h`\n"
    "-# Public by default — `--private` hides the channels from everyone "
    "but you.\n"
    "-# Everything else defaults: `--format single|double` · `--bo 3` · "
    "`--cap 32` · `--min 4` · `--checkin 60`\n\n"
    "**`!tournament`** — where the active one stands\n"
    "**`!tournament pool <5 map ids>`** — set the veto pool\n"
    "**`!tournament pool`** — show it, in DMs\n"
    "**`!tournament pool swap <old> <new>`** — replace one map\n"
    "**`!tournament edit <field> <value>`** — change a date, cap or name\n"
    "**`!tournament seed`** — the order as it stands · "
    "`seed <player> <n>` pins one\n"
    "**`!tournament add|drop <player>`** — register or remove someone\n"
    "**`!tournament result <match> <a>-<b>`** — enter a score, higher seed "
    "first as the thread shows it\n"
    "**`!tournament ff <match> <player>`** — that player forfeits\n"
    "**`!tournament reopen <match>`** — undo a finished match and replay it\n"
    "**`!tournament cancel`** — call it off, deleting its channels "
    "(`--keep` to spare them)\n"
    "**`!tournament cleanup [id]`** — delete a finished one's channels "
    "and roles"
)

def tournament_key(tournament_id):
    return f"Tournament_{tournament_id}"

# Every way a tournament time can be written. Epoch seconds are the point:
# Discord's own timestamp pickers hand one over, so the host picks a time in
# their own zone and pastes the result instead of converting to UTC by hand.
TOURNAMENT_TIME_HELP = (
    "`1790877600` · `<t:1790877600:F>` · `03/10/2026 20:00` (UTC) · "
    "`03/10/2026` (midnight UTC) · `+2h`"
)
# Anything outside these is a typo rather than a date. The usual culprit is
# epoch milliseconds, which land a thousand times too far out.
EPOCH_FLOOR = 1_577_836_800     # 01/01/2020
EPOCH_CEILING = 4_102_444_800   # 01/01/2100
# `<t:1790877600:F>`, as pasted straight out of Discord.
DISCORD_TIMESTAMP = re.compile(r"^<t:(\d+)(?::[a-zA-Z])?>$")
# `+90m`, `+2h`, `+3d` -- mostly for exercising a whole tournament on !dev_.
RELATIVE_TIME = re.compile(r"^\+(\d+)([mhd])$", re.IGNORECASE)
RELATIVE_UNITS = {"m": 60, "h": 3600, "d": 86400}

def parse_tournament_time(text):
    """`DD/MM/YYYY HH:MM` read as UTC -> epoch seconds, or None.

    UTC because the daily cup already runs on it, and because every time the
    bot prints goes back out as a Discord timestamp, which each viewer sees
    in their own zone regardless.
    """
    try:
        moment = datetime.strptime(text.strip(), "%d/%m/%Y %H:%M")
    except (ValueError, AttributeError):
        return None
    return int(moment.replace(tzinfo=timezone.utc).timestamp())

def parse_epoch_token(text):
    """A one-token time: epoch seconds, a pasted `<t:…>`, `+2h`, or a date."""
    text = text.strip()

    pasted = DISCORD_TIMESTAMP.match(text)
    if pasted:
        text = pasted.group(1)

    relative = RELATIVE_TIME.match(text)
    if relative:
        unit = RELATIVE_UNITS[relative.group(2).lower()]
        return now_epoch() + int(relative.group(1)) * unit

    if text.isdigit():
        value = int(text)
        return value if EPOCH_FLOOR <= value <= EPOCH_CEILING else None

    # A bare date means midnight UTC that day.
    day = parse_cup_date(text)
    if day is None:
        return None
    return int(datetime(day.year, day.month, day.day,
                        tzinfo=timezone.utc).timestamp())

def take_time(tokens, index):
    """Read one time argument. Returns (epoch or None, tokens consumed).

    Times are variable width -- an epoch is one token, `DD/MM/YYYY HH:MM` is
    two -- so arguments are taken greedily rather than counted up front. The
    two-token form is tried first, otherwise `01/10/2026 18:00` would read as
    midnight with a stray `18:00` left over.
    """
    if index >= len(tokens):
        return None, 0
    if index + 1 < len(tokens):
        paired = parse_tournament_time(f"{tokens[index]} {tokens[index + 1]}")
        if paired is not None:
            return paired, 2
    return parse_epoch_token(tokens[index]), 1

def looks_like_milliseconds(text):
    return text.strip().isdigit() and int(text.strip()) > EPOCH_CEILING

def now_epoch():
    return int(datetime.now(timezone.utc).timestamp())

def when(epoch, style="F"):
    """A Discord timestamp, so nobody has to convert a timezone by hand."""
    return f"<t:{int(epoch)}:{style}>"

def slugify_tournament(name):
    """A Challonge URL slug. Must be unique per account, so it gets a tail."""
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:24]
    return f"{base or 'tournament'}_{secrets.token_hex(2)}"

def checkin_opens_at(record):
    """When registration closes, check-in opens and the pool is revealed."""
    return record["MatchesStart"] - record["CheckinMinutes"] * 60

# --- Tournament storage ----------------------------------------------------
# The index is a list of small summaries; each tournament's full record lives
# under its own key. One tournament's players and matches never have to be
# read to find out whether another one is due.
#
# Two things about the v2 datastore API shape this, and both only bite the
# first write to a store that has never existed:
#   * PATCH cannot create. Against a missing data store it answers 400 "Value
#     cannot be null. (Parameter 'value')", which blames the payload when the
#     store is what's absent -- the 404 "Data store not found" on the read
#     beside it is the honest half. Creation goes through POST instead.
#   * A bare JSON object as an entry value is rejected even once the store
#     exists (https://devforum.roblox.com/t/4734632), while an array of those
#     same objects is accepted -- PendingRewards writes exactly that and has
#     always worked. So a record is stored as a one-element list.

# Open Cloud cannot bring a data store into existence -- neither PATCH with
# allowMissing nor the create endpoint will do it, and both report the
# attempt as 400 "Value cannot be null. (Parameter 'value')" rather than
# saying so. Only the game can register a store, so the first write bootstraps
# it through Luau and then retries over the ordinary v2 path. This costs
# 10-30s exactly once per universe; every write after it is a normal API call.
LUAU_CREATE_DATASTORE = """
local DataStoreService = game:GetService("DataStoreService")
local store = DataStoreService:GetDataStore(%s)
local key = %s

store:SetAsync(key, os.time())
return { status = "ok", stored = store:GetAsync(key) }
"""
# The marker key the bootstrap writes. Nothing reads it; its existence is the
# point, since a store with no keys is a store that doesn't exist.
TOURNAMENT_READY_KEY = "__created"
_tournament_store_ready = set()

async def ensure_tournament_store():
    """Make sure the data store exists. Returns (ok, reason)."""
    universe = current_universe()
    if universe in _tournament_store_ready:
        return True, None

    print(f"bootstrapping the {TOURNAMENTS_DATASTORE} data store on universe "
          f"{universe} through Luau")
    state, result = await run_luau(LUAU_CREATE_DATASTORE % (
        json.dumps(TOURNAMENTS_DATASTORE), json.dumps(TOURNAMENT_READY_KEY),
    ))
    if state != "COMPLETE":
        return False, f"{state}: {result}"
    if luau_result_status(result) != "ok":
        return False, f"the task returned {result!r}"

    _tournament_store_ready.add(universe)
    return True, None

def encode_tournament_value(value):
    """Serialise for storage. See decode_tournament_value for why."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

def decode_tournament_value(stored):
    """Read a stored value back, tolerating one written structured.

    v2 will not take a structured value at all: an object or an array in the
    entry body comes back as 400 "Value cannot be null. (Parameter 'value')",
    confirmed against a data store that definitely exists, and matching
    https://devforum.roblox.com/t/4734632 . A JSON string it accepts.

    The cost of storing text is that Luau reads a string rather than a table,
    which is free here -- nothing in the game reads these records, only the
    bot does. Anything the game must read (match records, later) has to be
    written through Luau instead, where a real table survives.
    """
    if isinstance(stored, str):
        try:
            return json.loads(stored)
        except ValueError:
            return None
    return stored

# Tournament entries in memory. The bot is the only writer of tournament
# records and the index -- the game only writes Result_ keys, which are always
# read fresh -- so each entry is kept with its ETag:
#   * a read within TOURNAMENT_CACHE_SECONDS is answered from memory;
#   * a write skips the read and PATCHes with the remembered ETag. If anything
#     else wrote the entry meanwhile, the ETag no longer matches, the write is
#     refused, and the entry is re-read and the change reapplied.
# Writes to one entry are serialized by a lock, so matches acting at the same
# moment queue for a few hundred milliseconds instead of colliding on the ETag
# and backing off for seconds.
TOURNAMENT_CACHE_SECONDS = 30
_tournament_cache = {}
_tournament_locks = {}

def tournament_slot(key):
    """Entries are per universe: a !dev_ tournament never shares a slot."""
    return (str(current_universe()), key)

def tournament_lock(key):
    slot = tournament_slot(key)
    lock = _tournament_locks.get(slot)
    if lock is None:
        lock = _tournament_locks[slot] = asyncio.Lock()
    return lock

def remember_tournament_entry(key, value, etag):
    _tournament_cache[tournament_slot(key)] = {
        "value": copy.deepcopy(value), "etag": etag, "at": time.monotonic(),
    }

def forget_tournament_entry(key):
    _tournament_cache.pop(tournament_slot(key), None)

async def fetch_tournament_entry(key):
    """(status, value, etag) straight from the store, remembered on success."""
    status, resource = await fetch_entry_resource(key, TOURNAMENTS_DATASTORE)
    if status == "missing":
        forget_tournament_entry(key)
        return "missing", None, None
    if status != "ok":
        return status, None, None
    raw = resource.get("value")
    value = decode_tournament_value(decode_entry_value(raw)) if raw else None
    remember_tournament_entry(key, value, resource.get("etag"))
    return "ok", value, resource.get("etag")

async def read_tournament_entry(key):
    """The entry's value (a copy the caller may change), or None."""
    cached = _tournament_cache.get(tournament_slot(key))
    if (cached is not None
            and time.monotonic() - cached["at"] < TOURNAMENT_CACHE_SECONDS):
        return copy.deepcopy(cached["value"])
    _status, value, _etag = await fetch_tournament_entry(key)
    return copy.deepcopy(value)

async def update_tournament_entry(key, transform, *, attempts=4):
    """Read-modify-write one entry in the tournament store.

    Same contract as update_entry_with_retry -- ok / skipped / conflict /
    error, with the ETag guarding the write -- but it creates the entry, and
    the store, when they aren't there yet. The read comes from memory when
    the entry is remembered (see above).
    """
    async with tournament_lock(key):
        return await _update_tournament_entry(key, transform, attempts)

async def _update_tournament_entry(key, transform, attempts):
    bootstrapped = False
    for attempt in range(1, attempts + 1):
        cached = _tournament_cache.get(tournament_slot(key))
        if cached is not None and cached["etag"]:
            status, current, etag = ("ok", copy.deepcopy(cached["value"]),
                                     cached["etag"])
        else:
            status, current, etag = await fetch_tournament_entry(key)
        if status not in ("ok", "missing"):
            return status, None

        if status == "missing":
            new_value = transform(None)
            if new_value is None:
                return "skipped", None
            result = await create_entry_resource(
                key, TOURNAMENTS_DATASTORE,
                encode_tournament_value(new_value),
            )
            # A create that fails on a store Open Cloud has never seen is the
            # store's absence, not the payload's fault. Register it from the
            # game and take one more run at the same write.
            if result == "error" and not bootstrapped:
                bootstrapped = True
                ready, reason = await ensure_tournament_store()
                if not ready:
                    print(f"couldn't bootstrap {TOURNAMENTS_DATASTORE}: "
                          f"{reason}")
                    return "bootstrap", None
                result = await create_entry_resource(
                    key, TOURNAMENTS_DATASTORE,
                    encode_tournament_value(new_value),
                )
        else:
            new_value = transform(current)
            if new_value is None:
                return "skipped", None
            written = {}
            result = await update_entry_resource(
                key, TOURNAMENTS_DATASTORE,
                encode_tournament_value(new_value),
                etag=etag, out=written,
            )

        if result == "ok":
            # A create, or a reply without a body, leaves no ETag: reads still
            # come from memory, and the next write fetches one first.
            new_etag = (written.get("resource") or {}).get("etag") \
                if status == "ok" else None
            remember_tournament_entry(key, new_value, new_etag)
            return "ok", new_value
        # Whatever is in memory can't be trusted after a refused write.
        forget_tournament_entry(key)
        if result != "conflict":
            return result, None

        # Written underneath us -- re-read and reapply.
        print(f"update_tournament_entry({key}) conflict on attempt {attempt}")
        await asyncio.sleep(0.5 * attempt)
    return "conflict", None

async def read_tournament_index():
    stored = await read_tournament_entry(TOURNAMENT_INDEX_KEY)
    return stored if isinstance(stored, list) else []

async def update_tournament_index(record):
    """Bring the record's index summary into step -- unless it already is.

    The summary only changes with the name, phase or start time, so most
    record writes leave the index alone and skip two requests.
    """
    if index_summary(record) in await read_tournament_index():
        return "ok"
    status, _index = await update_tournament_entry(
        TOURNAMENT_INDEX_KEY, lambda stored: merge_index(stored, record),
    )
    return status

def index_summary(record):
    """The slice of a tournament the scheduler needs before loading it."""
    return {
        "Id": record["Id"],
        "Name": record["Name"],
        "Phase": record["Phase"],
        "MatchesStart": record["MatchesStart"],
    }

def merge_index(stored, record):
    entries = stored if isinstance(stored, list) else []
    summary = index_summary(record)
    for position, entry in enumerate(entries):
        if isinstance(entry, dict) and entry.get("Id") == record["Id"]:
            entries[position] = summary
            return entries
    return entries + [summary]

# Lua has one table type, so an empty dict written here can come back from
# the datastore as an empty list. Every collection on a record gets coerced
# back to the shape the code expects rather than guarded at each use.
TOURNAMENT_LIST_FIELDS = ("Pool", "Players", "CheckedIn", "Fired",
                          "Seeded", "Standings")
TOURNAMENT_DICT_FIELDS = ("Matches", "Discord", "SeedOverrides")

def normalize_tournament(record):
    for field in TOURNAMENT_LIST_FIELDS:
        if not isinstance(record.get(field), list):
            record[field] = []
    for field in TOURNAMENT_DICT_FIELDS:
        if not isinstance(record.get(field), dict):
            record[field] = {}
    for field, fallback in TOURNAMENT_DEFAULTS.items():
        record.setdefault(field, fallback)
    return record

async def read_tournament(tournament_id):
    record = await read_tournament_entry(tournament_key(tournament_id))
    if not isinstance(record, dict):
        return None
    return normalize_tournament(record)

async def save_tournament(record):
    """Write the record, then bring its index summary into step.

    The index is a cache of the records, so it is always written second: a
    crash between the two leaves a stale summary, which the next phase change
    corrects, rather than an index pointing at a record that isn't there.
    """
    status, _saved = await update_tournament_entry(
        tournament_key(record["Id"]), lambda _stored: record,
    )
    if status != "ok":
        return status

    return await update_tournament_index(record)

def save_failure_text(status):
    """Why a save failed, in terms the host can act on."""
    if status == "bootstrap":
        where = ("`DEV_LUAU_PLACE_ID`" if on_dev_universe()
                 else "`LUAU_PLACE_ID`")
        return (
            f"The `{TOURNAMENTS_DATASTORE}` data store doesn't exist yet, and "
            f"Open Cloud can't create one — only the game can. I tried to do "
            f"that through Luau and couldn't.\n"
            f"-# Check {where} is set and that the API key carries "
            f"`universe.place.luau-execution-session:write` for it. The bot "
            f"log has the reason."
        )
    return f"Couldn't save the tournament (`{status}`)."

async def update_tournament(tournament_id, transform):
    """Read-modify-write one tournament under its ETag.

    save_tournament overwrites wholesale, which is fine for a host command
    but not for a button two people can press in the same second. Anything
    driven by a player goes through here so a registration can't land on top
    of another one.
    """
    outcome = {"record": None}

    def apply(stored):
        if not isinstance(stored, dict):
            return None
        changed = transform(normalize_tournament(stored))
        if changed is None:
            return None
        outcome["record"] = changed
        return changed

    status, _saved = await update_tournament_entry(
        tournament_key(tournament_id), apply
    )
    if status == "ok" and outcome["record"] is not None:
        await update_tournament_index(outcome["record"])
    return status, outcome["record"]

def tournament_universes():
    """Every universe a tournament can live in, the active one first.

    A !dev_ command has already set its universe, so searching that one
    first keeps a dev tournament from being answered with the live one.
    """
    universes = [current_universe()]
    for candidate in (UNIVERSE_ID, DEV_UNIVERSE_ID):
        if candidate and str(candidate) not in {str(u) for u in universes}:
            universes.append(candidate)
    return universes

async def bound_tournament(*, channel_id=None, match_id=None):
    """The running tournament, with the universe switched to the one it is
    stored in. None when there isn't one.

    Buttons and the schedulers carry no universe of their own -- a component
    callback runs in a fresh task long after the command returned -- so both
    are searched. With a live and a dev tournament running at once, the one
    whose match or whose channels the click came from wins, and otherwise
    the first found.

    The ContextVar is deliberately left set: each interaction and command
    runs in its own task, whose context dies with it.
    """
    fallback = None
    for universe in tournament_universes():
        token = _active_universe.set(universe)
        record = await active_tournament()
        if record is None:
            _active_universe.reset(token)
            continue

        if match_id is not None and match_id in record["Matches"]:
            return record
        space = tournament_space(record)
        if channel_id is not None and str(channel_id) in {
            space.get("InfoChannelId"), space.get("RegistrationChannelId"),
            space.get("ChatChannelId"),
        }:
            return record

        if fallback is None:
            fallback = (record, universe)
        _active_universe.reset(token)

    if fallback is None:
        return None
    _active_universe.set(fallback[1])
    return fallback[0]

async def active_tournament():
    """The one tournament still running, or None.

    Only one runs at a time on purpose -- check-in, the veto and the match
    pipeline all address "your match" without qualification, and two live
    tournaments would make that ambiguous in every DM the bot sends.
    """
    for entry in reversed(await read_tournament_index()):
        if (isinstance(entry, dict)
                and entry.get("Phase") in TOURNAMENT_OPEN_PHASES):
            return await read_tournament(entry["Id"])
    return None

# --- Challonge -------------------------------------------------------------
# API v2.1, authenticated with the client_credentials grant. That grant is
# scoped to the application "plus its owner for user-scoped endpoints", which
# is what lets the bot create brackets that belong to the developer account
# rather than to nobody -- and it needs no browser round trip, unlike the
# authorization_code flow. Everything therefore goes through the app-scoped
# /application/ endpoints.

CHALLONGE_API = "https://api.challonge.com/v2.1"
CHALLONGE_TOKEN_URL = "https://api.challonge.com/oauth/token"
# Full access to every tournament connected to the app, and the only scope
# the client_credentials flow can be granted. It pairs with the /application/
# endpoints: the user-scoped ones want tournaments:write, which this grant
# does not carry, and which would mean an interactive authorization_code
# flow to obtain.
CHALLONGE_SCOPE = "application:manage"
# Tokens last a week. Renew a little early rather than finding out on the
# call that builds the bracket.
CHALLONGE_TOKEN_MARGIN = 300
# JSON:API, per the v2 docs: requests are vnd.api+json, replies are json.
CHALLONGE_HEADERS = {
    "Content-Type": "application/vnd.api+json",
    "Accept": "application/json",
    # Without this Challonge reads the Authorization header as a legacy v1
    # API key and rejects the bearer token as an invalid one.
    "Authorization-Type": "v2",
}
CHALLONGE_FORMATS = {
    "single": "single elimination",
    "double": "double elimination",
}

_challonge_token = {"value": None, "expires": 0}

async def challonge_token(*, renew=False):
    """A cached bearer token for the app. Returns (token, error)."""
    if not (CHALLONGE_CLIENT_ID and CHALLONGE_CLIENT_SECRET):
        return None, ("`CHALLONGE_CLIENT_ID` and `CHALLONGE_CLIENT_SECRET` "
                      "aren't set on the server.")

    if (not renew and _challonge_token["value"]
            and now_epoch() < _challonge_token["expires"]):
        return _challonge_token["value"], None

    try:
        session = await get_session()
        async with session.post(
            CHALLONGE_TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": CHALLONGE_CLIENT_ID,
                "client_secret": CHALLONGE_CLIENT_SECRET,
                "scope": CHALLONGE_SCOPE,
            },
        ) as resp:
            body = await resp.text()
            if resp.status >= 400:
                print(f"challonge token -> {resp.status}: {body[:200]}")
                return None, (f"Challonge refused the credentials "
                              f"({challonge_error(body, resp.status)}).")
            payload = json.loads(body)
    except (asyncio.TimeoutError, aiohttp.ClientError) as e:
        print(f"challonge token -> {type(e).__name__}: {e}")
        return None, f"Couldn't reach Challonge ({type(e).__name__})."
    except ValueError:
        return None, "Challonge sent back a token response that isn't JSON."

    token = payload.get("access_token")
    if not token:
        return None, "Challonge returned no access token."

    # The granted scope is the first thing to check behind a 401 from an
    # app-scoped endpoint: a token can be issued with less than was asked for.
    print(f"challonge token issued: scope={payload.get('scope')!r} "
          f"expires_in={payload.get('expires_in')!r}")

    lifetime = payload.get("expires_in")
    lifetime = lifetime if isinstance(lifetime, int) else 3600
    _challonge_token["value"] = token
    _challonge_token["expires"] = (
        now_epoch() + max(lifetime - CHALLONGE_TOKEN_MARGIN, 60)
    )
    return token, None

def challonge_error(body, status):
    """Surface whatever Challonge said. v2 reports JSON:API `errors`.

    Falls back to the raw body, because a bare "HTTP 401" says nothing about
    which of credentials, scope or path was actually wrong.
    """
    fallback = f"HTTP {status}" + (f" — `{body.strip()[:200]}`"
                                   if body and body.strip() else "")
    try:
        parsed = json.loads(body)
    except (ValueError, TypeError):
        return fallback

    if isinstance(parsed, dict):
        errors = parsed.get("errors")
        if isinstance(errors, list) and errors:
            messages = []
            for error in errors:
                if isinstance(error, dict):
                    messages.append(str(error.get("detail")
                                        or error.get("title") or error))
                else:
                    messages.append(str(error))
            return "; ".join(messages) or fallback
        # The token endpoint uses the plain OAuth shape instead.
        described = parsed.get("error_description") or parsed.get("error")
        if described:
            return str(described)
    return fallback

async def challonge_request(path, *, method="GET", payload=None, params=None,
                            _retried=False):
    """Call Challonge. Returns (True, data) or (False, message).

    request_json drops the response body on failure, and a bracket call that
    fails is something the host has to read, so this one keeps it.
    """
    token, error = await challonge_token()
    if token is None:
        return False, error

    url = f"{CHALLONGE_API}/{path}"
    headers = {**CHALLONGE_HEADERS, "Authorization": f"Bearer {token}"}
    try:
        session = await get_session()
        async with session.request(
            method, url, headers=headers, params=params,
            data=(json.dumps(payload) if payload is not None else None),
        ) as resp:
            body = await resp.text()

            # A token can be revoked before it expires; take one more run at
            # it with a fresh one before reporting a failure.
            if resp.status == 401 and not _retried:
                _challonge_token["value"] = None
                renewed, error = await challonge_token(renew=True)
                if renewed is None:
                    return False, error
                return await challonge_request(
                    path, method=method, payload=payload, params=params,
                    _retried=True,
                )

            if resp.status == 429:
                print(f"challonge {method} {path} -> 429: monthly quota spent")
                return False, (
                    "Challonge's monthly API limit is used up (the free plan "
                    "allows 500 requests a month). Usage is at "
                    "https://connect.challonge.com"
                )
            if resp.status >= 400:
                print(f"challonge {method} {path} -> "
                      f"{resp.status}: {body[:300]}")
                return False, challonge_error(body, resp.status)
            if not body.strip():
                return True, None
            try:
                return True, json.loads(body)
            except ValueError:
                return False, (f"Challonge sent back non-JSON "
                               f"(HTTP {resp.status}).")
    except (asyncio.TimeoutError, aiohttp.ClientError) as e:
        print(f"challonge {method} {path} -> {type(e).__name__}: {e}")
        return False, f"Couldn't reach Challonge ({type(e).__name__})."

def challonge_attributes(resource):
    """The attributes off one JSON:API resource object."""
    if not isinstance(resource, dict):
        return {}
    attributes = resource.get("attributes")
    return attributes if isinstance(attributes, dict) else {}

async def challonge_create_tournament(record):
    """Create the bracket. Participants are added later, at check-in close.

    Creating it now is what gives the registration announcement a link to
    share; filling it now would turn every no-show into a dead slot, so the
    field is only pushed once check-in has settled who actually turned up.
    """
    starts = datetime.fromtimestamp(record["MatchesStart"], timezone.utc)
    payload = {"data": {
        "type": "tournament",
        "attributes": {
            "name": record["Name"],
            "url": record["Id"],
            "tournament_type": CHALLONGE_FORMATS[record["Format"]],
            "open_signup": False,
            # The pool is secret until check-in and this page is public from
            # the moment it exists, so no maps go in the description.
            "description": (f"Best of {record['BestOf']}. Matches start "
                            f"{starts:%d/%m/%Y %H:%M} UTC."),
            "private": False,
        },
    }}
    if record["Format"] == "single":
        # Single elimination's two semifinal losers play for third.
        payload["data"]["attributes"]["match_options"] = {
            "third_place_match": True}
    ok, data = await challonge_request(
        "application/tournaments", method="POST", payload=payload
    )
    if not ok:
        return False, data

    resource = (data or {}).get("data") or {}
    tournament_id = resource.get("id")
    if not tournament_id:
        return False, "Challonge created it but sent back no tournament id."

    attributes = challonge_attributes(resource)
    return True, {
        "Id": str(tournament_id),
        "Url": (attributes.get("full_challonge_url")
                or f"https://challonge.com/{record['Id']}"),
    }

async def challonge_delete_tournament(challonge_id):
    return await challonge_request(
        f"application/tournaments/{challonge_id}", method="DELETE"
    )

# --- Map pool --------------------------------------------------------------

async def validate_pool(ids):
    """Check map IDs against the community index.

    Returns (maps, problems). A pool is only ever set by hand and stays
    secret until check-in, so nobody else is going to catch a bad ID first --
    worth being noisy. Problems starting with `-#` are warnings, not refusals.
    """
    problems = []
    if len(ids) != TOURNAMENT_POOL_SIZE:
        problems.append(f"A pool is exactly **{TOURNAMENT_POOL_SIZE}** maps — "
                        f"got {len(ids)}.")
    if len(set(ids)) != len(ids):
        problems.append("The same map is in there more than once.")

    maps_by_id = await get_community_maps() or {}
    resolved = []
    for map_id in ids:
        entry = maps_by_id.get(map_id)
        if entry is None:
            problems.append(f"No community map with ID `{map_id}`.")
            continue
        resolved.append({
            "Id": map_id,
            "Name": entry.get("Name") or "Unnamed Map",
            "Creator": entry.get("Creator"),
        })

    # Soft warning, not a refusal: whoever ground today's cup walks in with a
    # real edge on its map, but the host may well want it in there anyway.
    current_map_id = await resolve_current_map_id()
    if current_map_id is not None and current_map_id in ids:
        problems.append(
            f"-# ⚠️ `{current_map_id}` is the current Daily Cup map — anyone "
            f"who played today's cup has had a head start on it."
        )
    return resolved, problems

def pool_lines(pool):
    lines = []
    for position, entry in enumerate(pool, 1):
        row = f"`{position}.` **{entry['Name']}** · `{entry['Id']}`"
        if entry.get("Creator"):
            row += f" · by {entry['Creator']}"
        lines.append(row)
    return "\n".join(lines)

async def send_privately(ctx, view):
    """Reply in DMs, because the channel this was typed in may be public.

    The pool is secret until check-in, so the reply that prints it can't go
    wherever the command happened to land. Same treatment !help already gives
    the admin command list.
    """
    try:
        await ctx.author.send(view=view)
    except discord.HTTPException:
        await ctx.send(view=simple_card(
            "Your DMs are closed, and the pool is secret until check-in — so "
            "I'm not printing it here. Open DMs and run it again.",
            colour=discord.Color.red(),
        ))
        return
    if ctx.guild is not None:
        await ctx.send(view=simple_card(
            "📬 Sent to your DMs — the pool stays out of public channels.",
            colour=discord.Color.greyple(),
        ))

# --- !tournament -----------------------------------------------------------

def split_flags(tokens, bool_flags=()):
    """Pull `--key value` pairs out. Returns (positional, flags).

    Flags named in bool_flags stand alone and take no value, so they don't
    swallow the token after them.
    """
    positional, flags = [], {}
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.startswith("--"):
            key = token.lower()
            if key in bool_flags:
                flags[key] = True
                index += 1
                continue
            flags[key] = (
                tokens[index + 1] if index + 1 < len(tokens) else None
            )
            index += 2
            continue
        positional.append(token)
        index += 1
    return positional, flags

def apply_tournament_flags(record, flags):
    """Fold --flags into a record. Returns a list of problems."""
    problems = []
    for flag, value in flags.items():
        field = TOURNAMENT_FLAG_FIELDS.get(flag)
        if field is None:
            problems.append(f"`{flag}` isn't an option.")
            continue
        if value is None:
            problems.append(f"`{flag}` needs a value.")
            continue

        if field == "Format":
            wanted = value.strip().lower()
            if wanted not in CHALLONGE_FORMATS:
                problems.append(
                    f"`--format` is `single` or `double`, not `{value}`."
                )
                continue
            record["Format"] = wanted
            continue

        try:
            number = int(value)
        except ValueError:
            problems.append(f"`{flag}` takes a number, not `{value}`.")
            continue
        if number < 1:
            problems.append(f"`{flag}` has to be at least 1.")
            continue
        record[field] = number
    return problems

def tournament_card(record, *, heading=None):
    """The host's view of where a tournament stands.

    Never prints the pool: this reply lands wherever the command was typed,
    and the maps stay secret until check-in.
    """
    container = discord.ui.Container(accent_colour=TOURNAMENT_COLOR)
    container.add_item(discord.ui.TextDisplay(
        f"## {heading or '🏆 ' + record['Name']}\n"
        f"-# `{record['Id']}` · {record['Phase']}"
        + ("  ·  🔒 private — only you can see the channels"
           if record.get("Private") else "")
    ))
    container.add_item(discord.ui.Separator())

    checkin_at = checkin_opens_at(record)
    container.add_item(discord.ui.TextDisplay(
        f"**Registration** {when(record['RegisterStart'])} "
        f"({when(record['RegisterStart'], 'R')})\n"
        f"**Check-in + pool reveal** {when(checkin_at)} "
        f"({when(checkin_at, 'R')})\n"
        f"**Matches** {when(record['MatchesStart'])} "
        f"({when(record['MatchesStart'], 'R')})"
    ))
    container.add_item(discord.ui.Separator())

    settings = (
        f"**Format** {CHALLONGE_FORMATS[record['Format']]} · "
        f"Bo{record['BestOf']}\n"
        f"**Entrants** {len(record['Players'])} registered · "
        f"{record['Cap'] or 'no cap'} · min {record['MinPlayers']}"
    )
    if record["Phase"] == "checkin":
        settings += f"\n**Checked in** {len(record['CheckedIn'])}"
    container.add_item(discord.ui.TextDisplay(settings))

    container.add_item(discord.ui.TextDisplay(
        "**Map pool** " + (
            f"✅ set, {'revealed' if record['PoolRevealed'] else 'secret'}"
            if record["Pool"] else
            f"⚠️ **not set** — `!tournament pool "
            f"<{TOURNAMENT_POOL_SIZE} map ids>`"
        )
    ))

    space = tournament_space(record)
    if space.get("CategoryId"):
        roles = " · ".join(
            f"<@&{space[field]}>"
            for field in ("PlayerRoleId", "WinnerRoleId")
            if space.get(field)
        )
        container.add_item(discord.ui.TextDisplay(
            f"**Channels** <#{space['InfoChannelId']}> · "
            f"<#{space['RegistrationChannelId']}> · "
            f"<#{space['ChatChannelId']}>"
            + (f"\n**Roles** {roles}" if roles else "")
        ))

    if record["Challonge"]:
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(
            f"🔗 {record['Challonge']['Url']}"
        ))

    note = dev_universe_note()
    if note:
        container.add_item(discord.ui.TextDisplay(note))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(container)
    return view

async def tournament_create(ctx, tokens):
    existing = await active_tournament()
    if existing is not None:
        await ctx.send(view=simple_card(
            f"**{existing['Name']}** is still running "
            f"(`{existing['Phase']}`). Finish or cancel it first.",
            colour=discord.Color.red(),
        ))
        return

    positional, flags = split_flags(tokens, TOURNAMENT_BOOL_FLAGS)
    # Public by default: the category opens to everyone. --private keeps it
    # to the admin and the bot, for a test run. --public is still accepted.
    flags.pop("--public", None)
    private = bool(flags.pop("--private", False))

    # A quoted name arrives as one token. The two times after it are read
    # greedily, since each may be one token or two.
    if len(positional) < 2:
        await ctx.send(view=simple_card(
            TOURNAMENT_USAGE, heading="🏆 Tournament",
        ))
        return

    name = positional[0].strip()
    register_start, used = take_time(positional, 1)
    matches_start, used_again = take_time(positional, 1 + used)
    leftover = positional[1 + used + used_again:]

    problems = []
    if not name:
        problems.append("The name can't be empty.")
    for label, value, at in (
        ("registration opens", register_start, 1),
        ("matches start", matches_start, 1 + used),
    ):
        if value is not None:
            continue
        given = positional[at] if at < len(positional) else ""
        hint = ("That looks like epoch **milliseconds** — drop the last three "
                "digits." if looks_like_milliseconds(given)
                else f"Write it as one of: {TOURNAMENT_TIME_HELP}")
        problems.append(
            f"Couldn't read when **{label}**"
            + (f" from `{given}`. " if given else ". ") + hint
        )
    if leftover:
        problems.append(f"Didn't expect `{' '.join(leftover)}` on the end.")

    record = {
        "Id": slugify_tournament(name),
        "Name": name,
        "Phase": "draft",
        "RegisterStart": register_start,
        "MatchesStart": matches_start,
        "Pool": [],
        "PoolRevealed": False,
        "Players": [],
        "CheckedIn": [],
        "Matches": {},
        "Challonge": None,
        "Discord": {},
        "Universe": str(current_universe()),
        "Private": False,
        "HostChannelId": ctx.channel.id,
        "CreatedAt": now_epoch(),
        # Which phase transitions have already fired, so the scheduler can
        # re-run a tick without repeating an announcement.
        "Fired": [],
        **TOURNAMENT_DEFAULTS,
    }
    record["Private"] = private
    problems.extend(apply_tournament_flags(record, flags))

    if register_start is not None and matches_start is not None:
        checkin_at = matches_start - record["CheckinMinutes"] * 60
        if matches_start <= register_start:
            problems.append("Matches have to start after registration opens.")
        elif checkin_at <= register_start:
            problems.append(
                f"Check-in would open {when(checkin_at)}, before registration "
                f"even closes. Move the start later, or lower `--checkin`."
            )
        if matches_start <= now_epoch():
            problems.append("Matches would start in the past.")

    if problems:
        await ctx.send(view=simple_card(
            "\n".join(f"• {problem}" for problem in problems),
            heading="🏆 Can't create that", colour=discord.Color.red(),
        ))
        return

    async with ctx.typing():
        ok, challonge = await challonge_create_tournament(record)
        if not ok:
            await ctx.send(view=simple_card(
                f"Couldn't create the bracket on Challonge — {challonge}",
                colour=discord.Color.red(),
            ))
            return
        record["Challonge"] = challonge

        space_problems = []
        if ctx.guild is None:
            space_problems.append(
                "Run this in the server to get the category, channels and "
                "roles — there's nothing to build them in from a DM."
            )
        else:
            record["Discord"], space_problems = await create_tournament_space(
                ctx.guild, record, private=private,
            )

        status = await save_tournament(record)
        if status != "ok":
            # The bracket exists but the record doesn't, so take it back down
            # rather than leaving an orphan on the account. The channels stay:
            # deleting them is never automatic.
            await challonge_delete_tournament(challonge["Id"])
            await ctx.send(view=simple_card(
                f"{save_failure_text(status)}\n\n"
                f"-# The Challonge bracket was removed again, so nothing was "
                f"left half-made.",
                colour=discord.Color.red(),
            ))
            return

    await dress_tournament_space(record)
    await save_tournament(record)

    await ctx.send(view=tournament_card(record, heading="🏆 Tournament created"))
    if space_problems:
        await ctx.send(view=simple_card(
            "\n".join(f"• {problem}" for problem in space_problems)
            + "\n-# The tournament itself is fine — announcements fall back "
              "to the standing tournament channel.",
            heading="⚠️ Server setup was incomplete",
            colour=discord.Color.orange(),
        ))

async def tournament_pool(ctx, tokens):
    record = await active_tournament()
    if record is None:
        await ctx.send(view=simple_card(
            "No tournament is running. `!tournament create` first.",
            colour=discord.Color.greyple(),
        ))
        return

    positional, _ = split_flags(tokens)

    # No arguments: show what's set, privately.
    if not positional:
        if not record["Pool"]:
            await ctx.send(view=simple_card(
                f"No pool set for **{record['Name']}** yet.\n"
                f"-# `!tournament pool <{TOURNAMENT_POOL_SIZE} map ids>`",
                colour=discord.Color.greyple(),
            ))
            return
        state = ("revealed" if record["PoolRevealed"] else
                 f"secret until check-in opens "
                 f"{when(checkin_opens_at(record), 'R')}")
        await send_privately(ctx, simple_card(
            f"{pool_lines(record['Pool'])}\n\n-# {state}",
            heading=f"🗺️ Pool — {record['Name']}", colour=TOURNAMENT_COLOR,
        ))
        return

    if record["PoolRevealed"]:
        await ctx.send(view=simple_card(
            "The pool is already out — players have seen it and may have "
            "practised on it. Changing it now would be unfair to them.",
            colour=discord.Color.red(),
        ))
        return

    if positional[0].lower() == "swap":
        if len(positional) != 3:
            await ctx.send(view=simple_card(
                "**`!tournament pool swap <old id> <new id>`**",
                colour=discord.Color.red(),
            ))
            return
        try:
            old_id, new_id = int(positional[1]), int(positional[2])
        except ValueError:
            await ctx.send(view=simple_card(
                "Both have to be map IDs.", colour=discord.Color.red(),
            ))
            return
        current = [entry["Id"] for entry in record["Pool"]]
        if old_id not in current:
            await ctx.send(view=simple_card(
                f"`{old_id}` isn't in the pool.", colour=discord.Color.red(),
            ))
            return
        ids = [new_id if value == old_id else value for value in current]
    else:
        try:
            ids = [int(token) for token in positional]
        except ValueError:
            await ctx.send(view=simple_card(
                f"Give me {TOURNAMENT_POOL_SIZE} map IDs, numbers only.",
                colour=discord.Color.red(),
            ))
            return

    async with ctx.typing():
        resolved, problems = await validate_pool(ids)
        blocking = [problem for problem in problems
                    if not problem.startswith("-#")]
        if blocking:
            await ctx.send(view=simple_card(
                "\n".join(f"• {problem}" for problem in blocking),
                heading="🗺️ Pool not set", colour=discord.Color.red(),
            ))
            return

        record["Pool"] = resolved
        status = await save_tournament(record)

    if status != "ok":
        await ctx.send(view=simple_card(
            f"Couldn't save the pool (`{status}`).",
            colour=discord.Color.red(),
        ))
        return

    warnings = [problem for problem in problems if problem.startswith("-#")]
    await send_privately(ctx, simple_card(
        f"{pool_lines(resolved)}\n\n"
        + ("\n".join(warnings) + "\n\n" if warnings else "")
        + f"-# Stays secret until check-in opens "
          f"{when(checkin_opens_at(record), 'R')}.",
        heading=f"🗺️ Pool set — {record['Name']}", colour=TOURNAMENT_COLOR,
    ))

async def tournament_cancel(ctx, tokens=()):
    record = await active_tournament()
    if record is None:
        await ctx.send(view=simple_card(
            "No tournament is running.", colour=discord.Color.greyple(),
        ))
        return

    _positional, flags = split_flags(list(tokens), TOURNAMENT_BOOL_FLAGS
                                     + ("--keep",))
    keep = bool(flags.get("--keep"))

    async with ctx.typing():
        # A bracket that never started is worth taking off the account; one
        # with matches played in it is a record, so it stays up.
        if record["Challonge"] and record["Phase"] != "live":
            await challonge_delete_tournament(record["Challonge"]["Id"])
            note = "The Challonge bracket was removed too."
        else:
            note = "The Challonge bracket was left up as a record."

        record["Phase"] = "cancelled"

        # The channels go with it. This throws away whatever was said in
        # #tournament-chat, so --keep is there for a cancellation that people
        # were already talking in.
        if keep:
            teardown = "-# The channels and roles were left up."
        else:
            # Nobody won a cancelled tournament, so its champion role goes too
            removed, failed = await delete_tournament_space(record)
            record["Discord"] = {}
            teardown = (
                ("🗑️ Removed " + ", ".join(removed) if removed
                 else "-# There were no channels to remove.")
                + ("\n⚠️ Couldn't remove " + ", ".join(failed) if failed
                   else "")
            )

        status = await save_tournament(record)

    if status != "ok":
        await ctx.send(view=simple_card(
            f"Couldn't save the cancellation (`{status}`).",
            colour=discord.Color.red(),
        ))
        return

    await ctx.send(view=simple_card(
        f"**{record['Name']}** is cancelled.\n-# {note}\n\n{teardown}",
        heading="🏆 Cancelled", colour=discord.Color.red(),
    ))

@bot.command(name="tournament", hidden=True,
             usage="<create|pool|edit|seed|add|drop|result|ff|reopen|sync|"
                   "cancel|cleanup>")
@is_admin()
async def admin_tournament(ctx, action: str = None, *arguments: str):
    """!tournament — run a bracket: create it, curate its pool, track it."""
    verb = (action or "").strip().lower()
    tokens = list(arguments)

    if verb == "create":
        await tournament_create(ctx, tokens)
    elif verb == "pool":
        await tournament_pool(ctx, tokens)
    elif verb == "cancel":
        await tournament_cancel(ctx, tokens)
    elif verb == "cleanup":
        await tournament_cleanup(ctx, tokens)
    elif verb == "result":
        await tournament_result(ctx, tokens)
    elif verb in ("ff", "forfeit"):
        await tournament_forfeit(ctx, tokens)
    elif verb == "reopen":
        await tournament_reopen(ctx, tokens)
    elif verb == "sync":
        await tournament_sync(ctx)
    elif verb == "edit":
        await tournament_edit(ctx, tokens)
    elif verb == "seed":
        await tournament_seed(ctx, tokens)
    elif verb == "add":
        await tournament_add(ctx, tokens)
    elif verb == "drop":
        await tournament_drop(ctx, tokens)
    elif not verb:
        record = await active_tournament()
        if record is None:
            await ctx.send(view=simple_card(
                f"No tournament is running.\n\n{TOURNAMENT_USAGE}",
                heading="🏆 Tournament",
            ))
            return
        await ctx.send(view=tournament_card(record))
    else:
        await ctx.send(view=simple_card(
            f"`{verb}` isn't a tournament command.\n\n{TOURNAMENT_USAGE}",
            colour=discord.Color.red(),
        ))

# --- Tournament lifecycle --------------------------------------------------
# Everything from here runs unattended, so each transition is driven off the
# clock and recorded in Fired[]. A tick that arrives late -- or twice, after
# a redeploy -- fires the overdue step once and never repeats one. That is
# why this is a tick loop rather than a timer per phase: a missed wake-up in
# a timer model silently skips a phase, and the host finds out from an angry
# ping rather than from the bot.

TOURNAMENT_TICK_SECONDS = 60
# How long a failed bracket push waits before it's tried again
START_RETRY_SECONDS = 600
# Reminders, as (Fired key, seconds before the deadline they belong to).
REGISTRATION_REMINDERS = ((24 * 3600, "reg:24h"), (3600, "reg:1h"))
CHECKIN_REMINDERS = ((900, "checkin:15m"),)
# Buttons have to survive a redeploy, so both views are persistent and
# addressed by a fixed custom_id. Only one tournament runs at a time, so the
# handler can look up the active one instead of carrying an ID around.
REGISTER_BUTTON_ID = "tournament:register"
CHECKIN_BUTTON_ID = "tournament:checkin"

def tournament_channel():
    try:
        return bot.get_channel(int(TOURNAMENT_CHANNEL_ID))
    except (TypeError, ValueError):
        return None

def tournament_role_mention():
    if not TOURNAMENT_ROLE_ID:
        return None
    try:
        return f"<@&{int(TOURNAMENT_ROLE_ID)}>"
    except (TypeError, ValueError):
        return None

def tournament_ping(record, ping):
    """Which role an announcement should reach.

    `"players"` narrows it to this tournament's own role, so a check-in call
    doesn't ping the whole server -- but falls back to the standing
    tournament role when the player role never got created.
    """
    if not ping:
        return None
    if ping == "players":
        guild = tournament_guild(record)
        role = (space_object(record, guild, "PlayerRoleId")
                if guild is not None else None)
        if role is not None:
            return role.mention
    return tournament_role_mention()

def attach_mention(view, mention):
    """Put a mention inside the card, and say whether it landed.

    A Components V2 message carries no plain content at all, so a ping can't
    ride along in `content` the way the Daily Cup's does -- that one is a
    classic View. It goes in the container instead, which pings just the
    same once allowed_mentions permits it.
    """
    if not mention:
        return False
    for item in view.children:
        if isinstance(item, discord.ui.Container):
            item.add_item(discord.ui.Separator())
            item.add_item(discord.ui.TextDisplay(mention))
            return True
    return False

async def announce_tournament(record, view, *, kind="info", ping=False,
                              crosspost=True):
    """Post to this tournament's own channel. Returns the message, or None."""
    channel = tournament_destination(record, kind)
    if channel is None:
        print("Tournament announcement skipped: no tournament channel, and "
              "TOURNAMENT_CHANNEL_ID is unset or unreachable")
        return None

    pinged = attach_mention(view, tournament_ping(record, ping))
    try:
        message = await channel.send(
            view=view, files=view_files(view),
            allowed_mentions=(discord.AllowedMentions(
                everyone=False, users=False, roles=True, replied_user=False,
            ) if pinged else SILENT),
        )
    except discord.HTTPException as error:
        print(f"Tournament announcement failed: {error}")
        return None

    if crosspost:
        await crosspost_message(message)
    return message

async def tell_host(record, text):
    """Nag the channel the tournament was created from."""
    channel = bot.get_channel(record.get("HostChannelId") or 0)
    if channel is None:
        print(f"tournament {record['Id']}: {text}")
        return
    try:
        await channel.send(
            view=simple_card(f"<@{ADMIN_USER_ID}>\n\n{text}",
                             heading="🏆 Tournament",
                             colour=discord.Color.orange()),
            allowed_mentions=discord.AllowedMentions(
                everyone=False, users=True, roles=False, replied_user=False,
            ),
        )
    except discord.HTTPException as error:
        print(f"Couldn't reach the host channel: {error}")

# --- Player-facing cards ---------------------------------------------------

class TournamentRegisterView(discord.ui.LayoutView):
    """Registration card. Persistent: signups stay open for days.

    open_now=False is the same card posted the moment the channels exist,
    with the button inert until registration actually opens -- so the
    channel isn't empty while people are waiting for it.
    """

    def __init__(self, record=None, *, open_now=True):
        super().__init__(timeout=None)
        container = discord.ui.Container(accent_colour=TOURNAMENT_COLOR)

        if record is None:
            # Rebuilt on startup only to re-bind the button; the posted
            # message keeps whatever it was sent with.
            container.add_item(discord.ui.TextDisplay("## 🏆 Registration"))
        else:
            checkin_at = checkin_opens_at(record)
            cap = (f"{len(record['Players'])}/{record['Cap']}"
                   if record["Cap"] else f"{len(record['Players'])}")
            container.add_item(discord.ui.TextDisplay(
                f"## 🏆 {record['Name']}\n"
                f"-# {CHALLONGE_FORMATS[record['Format']]} · "
                f"Bo{record['BestOf']} · {cap} registered"
            ))
            container.add_item(discord.ui.Separator())
            container.add_item(discord.ui.TextDisplay(
                f"**Registration closes** {when(checkin_at)} "
                f"({when(checkin_at, 'R')})\n"
                f"**Matches start** {when(record['MatchesStart'])}\n\n"
                f"🗺️ **{TOURNAMENT_POOL_SIZE} maps**, revealed when check-in "
                f"opens. Each match vetoes down to one.\n"
                f"-# You must check in once registration closes, or your "
                f"place goes to nobody. Link your Roblox account with "
                f"`/link` before registering."
            ))
            if record["Challonge"]:
                container.add_item(discord.ui.TextDisplay(
                    f"🔗 {record['Challonge']['Url']}"
                ))

        row = discord.ui.ActionRow()
        button = discord.ui.Button(
            label=("Register" if open_now else "Registration not open yet"),
            style=(discord.ButtonStyle.success if open_now
                   else discord.ButtonStyle.secondary),
            emoji="✅" if open_now else "⏳",
            custom_id=REGISTER_BUTTON_ID,
            disabled=not open_now,
        )
        button.callback = self.register
        row.add_item(button)
        container.add_item(row)
        self.add_item(container)

    async def register(self, interaction):
        await interaction.response.defer(ephemeral=True)
        await handle_registration(interaction)

class TournamentCheckinView(discord.ui.LayoutView):
    """Check-in card, carrying the pool reveal. Persistent.

    With `pool_image` (the rendered map pool card's PNG) the pool is that
    picture instead of the list and thumbnail grid; send card_files() with
    it. Previewed by !testcheckin.
    """

    def __init__(self, record=None, thumbnails=None, pool_image=None):
        super().__init__(timeout=None)
        container = discord.ui.Container(accent_colour=TOURNAMENT_COLOR)
        thumbnails = thumbnails or {}
        self.pool_image = pool_image

        if record is None:
            container.add_item(discord.ui.TextDisplay("## ✋ Check-in"))
        else:
            container.add_item(discord.ui.TextDisplay(
                f"## ✋ Check-in — {record['Name']}\n"
                f"-# closes {when(record['MatchesStart'], 'R')}, when the "
                f"bracket is built"
            ))
            container.add_item(discord.ui.Separator())
            container.add_item(discord.ui.TextDisplay(
                f"Registration is closed. **Check in by "
                f"{when(record['MatchesStart'])}** or you won't be in the "
                f"bracket."
            ))
            if record["Pool"] and pool_image is not None:
                container.add_item(discord.ui.Separator())
                gallery = discord.ui.MediaGallery()
                gallery.add_item(media=f"attachment://{TOURNAMENT_POOL_FILENAME}",
                                 description=f"{record['Name']} map pool")
                container.add_item(gallery)
                container.add_item(discord.ui.TextDisplay(
                    "-# Every match vetoes these down to one. You have until "
                    "matches start to practise."
                ))
            elif record["Pool"]:
                container.add_item(discord.ui.Separator())
                container.add_item(discord.ui.TextDisplay(
                    f"## 🗺️ The pool\n{pool_lines(record['Pool'])}"
                ))

                # Pool order, so the grid reads the same way as the list.
                # A map without a thumbnail just leaves the grid.
                gallery = discord.ui.MediaGallery()
                for position, entry in enumerate(record["Pool"], 1):
                    if entry["Id"] in thumbnails:
                        gallery.add_item(
                            media=thumbnails[entry["Id"]],
                            description=f"{position}. {entry['Name']}",
                        )
                if gallery.items:
                    container.add_item(gallery)

                container.add_item(discord.ui.TextDisplay(
                    "-# Every match vetoes these down to one. You have until "
                    "matches start to practise."
                ))

        row = discord.ui.ActionRow()
        button = discord.ui.Button(
            label="Check in", style=discord.ButtonStyle.success,
            emoji="✋", custom_id=CHECKIN_BUTTON_ID,
        )
        button.callback = self.check_in
        row.add_item(button)
        container.add_item(row)
        self.add_item(container)

    def card_files(self):
        if self.pool_image is None:
            return []
        return [discord.File(io.BytesIO(self.pool_image),
                             filename=TOURNAMENT_POOL_FILENAME)]

    async def check_in(self, interaction):
        await interaction.response.defer(ephemeral=True)
        await handle_checkin(interaction)

TOURNAMENT_POOL_FILENAME = "map-pool.png"
# The match card's veto shows the pool card, banned maps stamped, in place
# of the list. Off until the image tournament cards go live; !testveto
# previews it either way.
MATCH_VETO_POOL_CARD = True
# A pool's thumbnails, by tournament: (expiry, {map id: PNG bytes or None}).
# Every ban re-renders the card, and the pictures don't change mid-match.
POOL_THUMBNAIL_TTL = 3600
_pool_thumbnails = {}

async def pool_thumbnails(record):
    now = time.monotonic()
    key = str(record.get("Id"))
    cached = _pool_thumbnails.get(key)
    ids = [entry["Id"] for entry in record["Pool"]]
    if cached and cached[0] > now and all(map_id in cached[1] for map_id in ids):
        return cached[1]
    maps_by_id = await get_community_maps() or {}
    pngs = await asyncio.gather(*(
        fetch_map_thumbnail_png(maps_by_id.get(map_id)) for map_id in ids))
    # Only one tournament's are kept: one runs at a time.
    _pool_thumbnails.clear()
    _pool_thumbnails[key] = (now + POOL_THUMBNAIL_TTL, dict(zip(ids, pngs)))
    return _pool_thumbnails[key][1]

async def render_tournament_pool(record, match=None):
    """The record's map pool as the rendered card's PNG, or None without a
    pool or Pillow. Thumbnails come from the map index, as open_checkin's do.

    With a `match` in its veto, its bans are stamped on and the subtitle
    says whose ban it is; once it's playing, the map left is stamped picked.
    """
    if card_render is None or not record.get("Pool"):
        return None
    thumbnails = await pool_thumbnails(record)
    bans = {ban["Map"]: ban for ban in (match or {}).get("Bans") or []}
    picked = (match or {}).get("Map") if (match or {}).get("State") == "playing" else None
    maps = []
    for entry in record["Pool"]:
        item = {"id": entry["Id"], "name": entry.get("Name"),
                "thumbnail_png": thumbnails.get(entry["Id"])}
        ban = bans.get(entry["Id"])
        if ban:
            item.update(banned_by=player_name(record, ban["By"]), auto=bool(ban.get("Auto")))
        elif picked == entry["Id"]:
            item["picked"] = True
        maps.append(item)
    subtitle = None
    tag = card_render.format_date(record["MatchesStart"]) if record.get("MatchesStart") else ""
    if match is not None:
        tag = f"Match {match['Code']}" if match.get("Code") else ""
        left = len(record["Pool"]) - len(bans)
        if picked is not None:
            subtitle = f"Playing {pool_entry(record, picked)['Name']}"
        elif ban_turn(match):
            subtitle = (f"Map veto · {left} map{'' if left == 1 else 's'} left · "
                        f"{player_name(record, ban_turn(match))} to ban")
        else:
            subtitle = "Map veto"
    return await asyncio.to_thread(
        card_render.render_tournament_pool_card,
        name=record["Name"],
        date=tag,
        maps=maps,
        subtitle=subtitle,
    )

async def fake_checkin_tournament():
    """A made-up tournament in check-in for !testcheckin: its pool is
    random public maps from the index, starting in an hour."""
    maps = [entry for entry in (await get_community_maps() or {}).values()
            if entry.get("Privacy") == "Public"]
    pool = [{"Id": entry["Id"], "Name": entry.get("Name") or "Unnamed Map"}
            for entry in secrets.SystemRandom().sample(
                maps, min(TOURNAMENT_POOL_SIZE, len(maps)))]
    return {"Id": 0, "Name": "Sample Cup", "Pool": pool,
            "MatchesStart": now_epoch() + 3600}

@bot.command(name="testcheckin", hidden=True)
@commands.is_owner()
async def test_checkin_card(ctx, tournament_id: str = None):
    """Owner-only preview of the check-in post with the map pool card, here,
    pinging nobody. With an ID, from that tournament; without, a fake one.
    Its Check in button is the real one, so pressed here it says check-in
    isn't open."""
    if card_render is None:
        await ctx.send("Image cards need Pillow — run `!restart` to install it.")
        return
    async with ctx.typing():
        if tournament_id is None:
            record = await fake_checkin_tournament()
        else:
            record = await read_tournament(tournament_id)
            if record is None:
                await ctx.send(f"No tournament `{tournament_id}`.")
                return
        if not record.get("Pool"):
            await ctx.send(f"**{record['Name']}** has no map pool set.")
            return
        image = await render_tournament_pool(record)
        view = TournamentCheckinView(record, pool_image=image)
    await ctx.send(view=view, files=view.card_files(), allowed_mentions=SILENT)

async def reply_quietly(interaction, text, *, colour=None):
    await interaction.followup.send(
        view=simple_card(text, colour=colour or discord.Color.greyple()),
        ephemeral=True,
    )

async def handle_registration(interaction):
    record = await bound_tournament(channel_id=interaction.channel_id)
    if record is None or record["Phase"] != "registration":
        await reply_quietly(interaction, "Registration isn't open.")
        return

    discord_id = str(interaction.user.id)
    if any(player["DiscordId"] == discord_id for player in record["Players"]):
        await reply_quietly(
            interaction,
            f"You're already registered for **{record['Name']}**.\n"
            f"-# Check in when registration closes "
            f"{when(checkin_opens_at(record), 'R')}.",
        )
        return

    # A bracket entry has to resolve to a Roblox account: it's what seeds the
    # player, what the game is handed at match time, and what everyone else
    # knows them by.
    roblox_id = await fetch_linked_user_id(interaction.user.id)
    if roblox_id is None:
        await reply_quietly(
            interaction,
            "Link your Roblox account first with `/link`, then register.",
            colour=discord.Color.red(),
        )
        return

    name = await fetch_username(roblox_id) or str(roblox_id)
    entry = {
        "DiscordId": discord_id,   # string: a snowflake loses precision as a
        "RobloxId": roblox_id,     # Lua number, and the datastore stores Lua
        "Name": name,
        "At": now_epoch(),
    }

    state = {"result": None}

    def transform(stored):
        if stored["Phase"] != "registration":
            state["result"] = "closed"
            return None
        if any(player["DiscordId"] == discord_id
               for player in stored["Players"]):
            state["result"] = "duplicate"
            return None
        if stored["Cap"] and len(stored["Players"]) >= stored["Cap"]:
            state["result"] = "full"
            return None
        stored["Players"].append(entry)
        return stored

    status, saved = await update_tournament(record["Id"], transform)

    if state["result"] == "closed":
        await reply_quietly(interaction, "Registration just closed.")
        return
    if state["result"] == "duplicate":
        await reply_quietly(interaction, "You're already registered.")
        return
    if state["result"] == "full":
        await reply_quietly(
            interaction, "The bracket filled up.", colour=discord.Color.red(),
        )
        return
    if status != "ok" or saved is None:
        await reply_quietly(
            interaction,
            "Couldn't save your registration — try again in a moment.",
            colour=discord.Color.red(),
        )
        return

    await give_player_role(saved, discord_id)

    checkin_at = checkin_opens_at(saved)
    await reply_quietly(
        interaction,
        f"✅ Registered for **{saved['Name']}** as **{name}**.\n\n"
        f"**Check-in opens** {when(checkin_at)} ({when(checkin_at, 'R')}) — "
        f"you have to check in then, or you're out.\n"
        f"-# You'll be pinged when it does.",
        colour=TOURNAMENT_COLOR,
    )

async def handle_checkin(interaction):
    record = await bound_tournament(channel_id=interaction.channel_id)
    if record is None or record["Phase"] != "checkin":
        await reply_quietly(interaction, "Check-in isn't open.")
        return

    discord_id = str(interaction.user.id)
    state = {"result": None}

    def transform(stored):
        if stored["Phase"] != "checkin":
            state["result"] = "closed"
            return None
        if not any(player["DiscordId"] == discord_id
                   for player in stored["Players"]):
            state["result"] = "unregistered"
            return None
        if discord_id in stored["CheckedIn"]:
            state["result"] = "duplicate"
            return None
        stored["CheckedIn"].append(discord_id)
        return stored

    status, saved = await update_tournament(record["Id"], transform)

    if state["result"] == "closed":
        await reply_quietly(interaction, "Check-in just closed.")
        return
    if state["result"] == "unregistered":
        await reply_quietly(
            interaction,
            "You didn't register for this one, so there's nothing to check "
            "in to.",
            colour=discord.Color.red(),
        )
        return
    if state["result"] == "duplicate":
        await reply_quietly(interaction, "You're already checked in. 👍")
        return
    if status != "ok" or saved is None:
        await reply_quietly(
            interaction, "Couldn't check you in — try again in a moment.",
            colour=discord.Color.red(),
        )
        return

    await reply_quietly(
        interaction,
        f"✋ Checked in for **{saved['Name']}**.\n\n"
        f"The bracket is built {when(saved['MatchesStart'], 'R')}. Stay in "
        f"Discord — you'll be pinged in your match thread when your first "
        f"match is up.",
        colour=TOURNAMENT_COLOR,
    )

# --- Phase transitions -----------------------------------------------------

async def open_registration(record):
    status, saved = await update_tournament(
        record["Id"], lambda stored: {**stored, "Phase": "registration"}
    )
    if status != "ok":
        print(f"tournament {record['Id']}: couldn't open registration "
              f"({status})")
        return
    record = saved

    space = tournament_space(record)
    await delete_space_message(record, "RegistrationChannelId",
                               space.get("RegistrationMessageId"))
    posted = await announce_tournament(
        record, TournamentRegisterView(record), kind="registration", ping=True,
    )
    if posted is not None:
        # Keep pointing at whatever card is live, so a later phase can find it.
        await update_tournament(record["Id"], lambda stored: {
            **stored,
            "Discord": {**(stored.get("Discord") or {}),
                        "RegistrationMessageId": str(posted.id)},
        })
    if not record["Pool"]:
        await tell_host(
            record,
            f"Registration for **{record['Name']}** is open, but the map "
            f"pool still isn't set.\n"
            f"-# `!tournament pool <{TOURNAMENT_POOL_SIZE} map ids>` — it has "
            f"to be in before check-in opens "
            f"{when(checkin_opens_at(record), 'R')}.",
        )

async def open_checkin(record):
    """Close registration, open check-in, reveal the pool.

    The pool going out here is deliberate: everyone gets the same window to
    look at the maps before matches start, and it makes the check-in ping
    something people actually want to open.
    """
    if not record["Pool"]:
        # Check-in doesn't need the pool -- only the veto does -- so this
        # opens anyway rather than shoving the whole schedule. The hard stop
        # is at matches_start.
        await tell_host(
            record,
            f"⚠️ Check-in for **{record['Name']}** is opening with **no map "
            f"pool set**, so there's nothing to reveal.\n"
            f"-# Set it before {when(record['MatchesStart'])} or the "
            f"tournament can't start: `!tournament pool <"
            f"{TOURNAMENT_POOL_SIZE} map ids>`",
        )

    def transform(stored):
        stored["Phase"] = "checkin"
        stored["PoolRevealed"] = bool(stored["Pool"])
        return stored

    status, saved = await update_tournament(record["Id"], transform)
    if status != "ok":
        print(f"tournament {record['Id']}: couldn't open check-in ({status})")
        return
    record = saved

    # The pool only stores IDs and names, so thumbnails come from the index,
    # read now in case a map's ThumbnailId changed since the pool was set.
    maps_by_id = await get_community_maps() or {}
    thumbnails = await fetch_map_thumbnails(
        maps_by_id[entry["Id"]] for entry in record["Pool"]
        if entry["Id"] in maps_by_id
    )

    # Players are pinged here through their role, never DMed.
    pool_image = None
    try:
        pool_image = await render_tournament_pool(record)
    except Exception:
        # The text pool and thumbnails still go out.
        traceback.print_exc()
    await announce_tournament(
        record, TournamentCheckinView(record, thumbnails, pool_image=pool_image),
        ping="players")

# Seeding blends two rankings, each taken as a percentile of the field so
# neither dominates by scale: career wins run into the thousands while a
# placement score is 0-1, and blending the raw numbers would make wins the
# whole seed.
SEED_TOURNAMENT_WEIGHT = 0.6
SEED_WINS_WEIGHT = 0.4
# Recent form counts most: the player's last tournaments, newest first. A
# player with fewer than three is averaged over the ones they have.
SEED_HISTORY_WEIGHTS = (1.0, 0.7, 0.5)
# How many finished tournaments to read looking for that history. Each is a
# datastore read, so this bounds the cost at bracket build; a player whose
# last three all sit further back than this is treated as having none.
SEED_HISTORY_SCAN = 30

def placement_score(rank, field_size):
    """A finish as 0-1: 1 for winning, 0 for last, scaled by bracket size.

    Percentile rather than raw rank, so fourth of 32 is worth more than
    fourth of 8.
    """
    if not isinstance(rank, int) or field_size <= 1:
        return 0.0
    return max(0.0, 1 - (rank - 1) / (field_size - 1))

def field_percentiles(values):
    """Each value's standing in the field, 0 worst to 1 best, ties shared."""
    count = len(values)
    if count <= 1:
        return [1.0] * count
    standings = []
    for value in values:
        below = sum(1 for other in values if other < value)
        level = sum(1 for other in values if other == value) - 1
        standings.append((below + level / 2) / (count - 1))
    return standings

async def recent_placements():
    """Each player's last finishes, newest first: {discord_id: [score, ...]}.

    Only tournaments that ran to a result count. A cancelled one says
    nothing about anybody's form.
    """
    finished = [
        entry for entry in await read_tournament_index()
        if isinstance(entry, dict) and entry.get("Phase") == "done"
    ]
    finished.sort(key=lambda entry: entry.get("MatchesStart") or 0,
                  reverse=True)

    depth = len(SEED_HISTORY_WEIGHTS)
    history = {}
    # Read together, but gather keeps them newest first.
    records = await asyncio.gather(*(
        read_tournament(entry["Id"]) for entry in finished[:SEED_HISTORY_SCAN]
    ))
    for record in records:
        if record is None:
            continue
        field_size = record.get("FieldSize") or len(record["Standings"])
        for standing in record["Standings"]:
            scores = history.setdefault(str(standing.get("DiscordId")), [])
            if len(scores) < depth:
                scores.append(placement_score(standing.get("Rank"),
                                              field_size))
    return history

def form_score(scores):
    """Recency-weighted average of a player's last finishes.

    None of them at all scores 0 -- the bottom of the field, by choice, so a
    player with a record always seeds above one without on this half.
    """
    if not scores:
        return 0.0
    weights = SEED_HISTORY_WEIGHTS[:len(scores)]
    return sum(w * s for w, s in zip(weights, scores)) / sum(weights)

async def seed_players(players, overrides=None):
    """Order the field strongest first, by recent form and career wins.

    Seeding off something real is what keeps the top of the bracket from
    meeting in round one. Returns the players in seed order, each carrying a
    SeedScore breakdown so the host can see why the bracket came out as it
    did.
    """
    history = await recent_placements()
    wins = await asyncio.gather(*(
        fetch_ordered_entry(str(player["RobloxId"]), datastore="Data",
                            scope="Wins")
        for player in players
    ))
    wins = [value if isinstance(value, (int, float)) else 0 for value in wins]
    form = [form_score(history.get(player["DiscordId"]))
            for player in players]

    form_rank = field_percentiles(form)
    wins_rank = field_percentiles(wins)

    scored = []
    for player, raw_wins, raw_form, form_pct, wins_pct in zip(
        players, wins, form, form_rank, wins_rank
    ):
        total = SEED_TOURNAMENT_WEIGHT * form_pct + SEED_WINS_WEIGHT * wins_pct
        scored.append((total, raw_wins, {
            **player,
            "SeedScore": {
                "Total": round(total, 4),
                "Form": round(raw_form, 4),
                "Played": len(history.get(player["DiscordId"]) or []),
                "Wins": raw_wins,
            },
        }))

    # Stable, so a dead heat on both keeps registration order.
    scored.sort(key=lambda item: (-item[0], -item[1]))
    ordered = [player for _total, _wins, player in scored]
    return apply_seed_overrides(ordered, overrides)

def apply_seed_overrides(ordered, overrides):
    """Drop hand-pinned players into the seeds the host asked for.

    Everyone else keeps their computed order and slides around the pins, so
    pinning one player doesn't reshuffle the rest of the bracket.
    """
    if not overrides:
        return ordered

    by_id = {player["DiscordId"]: player for player in ordered}
    pinned = sorted(
        ((int(seed), discord_id) for discord_id, seed in overrides.items()
         if discord_id in by_id),
        key=lambda pair: pair[0],
    )
    if not pinned:
        return ordered

    taken = {discord_id for _seed, discord_id in pinned}
    rest = [player for player in ordered if player["DiscordId"] not in taken]
    placed = []
    for seed, discord_id in pinned:
        while len(placed) < seed - 1 and rest:
            placed.append(rest.pop(0))
        placed.append(by_id[discord_id])
    placed.extend(rest)
    return placed

async def challonge_push_field(record, players):
    """Fill the bracket with the checked-in field, then start it.

    v2.1 registers participants one at a time, so a partial failure is
    possible; the caller is told which name broke rather than being left to
    guess from a half-filled bracket.

    A failed push is retried on the next tick, so this resumes: anyone the
    last attempt already registered is skipped (re-adding them is rejected
    as "has already been taken"), and a bracket the host started by hand
    isn't started again.
    """
    challonge_id = record["Challonge"]["Id"]

    ok, existing = await challonge_participants(record)
    if not ok:
        return False, f"{existing} (while reading who's already in)"
    by_discord = {
        str(participant["misc"]): str(participant["id"])
        for participant in existing
        if participant.get("misc") and participant.get("id")
    }

    if existing:
        ok, data = await challonge_request(
            f"application/tournaments/{challonge_id}"
        )
        if not ok:
            return False, f"{data} (while checking the bracket's state)"
        state = challonge_attributes((data or {}).get("data")).get("state")
        if state and state != "pending":
            return True, by_discord

    # Brackets made before the third-place match was turned on get it here,
    # while the bracket can still change shape. A refusal only costs that.
    # Only on the first try: a resumed push already sent it.
    if record["Format"] == "single" and not existing:
        ok, data = await challonge_update_tournament(
            record, {"match_options": {"third_place_match": True}}
        )
        if not ok:
            print(f"tournament {record['Id']}: couldn't turn on the "
                  f"third-place match ({data})")

    for position, player in enumerate(players, 1):
        if player["DiscordId"] in by_discord:
            continue
        payload = {"data": {
            "type": "participant",
            "attributes": {
                "name": player["Name"],
                "seed": position,
                # Carries the Discord ID back on every read, so a participant
                # resolves without matching on display name.
                "misc": player["DiscordId"],
            },
        }}
        ok, data = await challonge_request(
            f"application/tournaments/{challonge_id}/participants",
            method="POST", payload=payload,
        )
        if not ok:
            return False, (f"{data} (while adding **{player['Name']}**, "
                           f"seed {position} of {len(players)})")

        resource = (data or {}).get("data") or {}
        if resource.get("id"):
            by_discord[player["DiscordId"]] = str(resource["id"])

    ok, data = await challonge_request(
        f"application/tournaments/{challonge_id}/change_state",
        method="PUT",
        payload={"data": {
            "type": "TournamentState",
            "attributes": {"state": "start"},
        }},
    )
    if not ok:
        return False, f"{data} (the field is in, but it wouldn't start)"
    return True, by_discord

async def challonge_participants(record):
    """Everyone in the bracket, with final_rank once it's finalized."""
    ok, data = await challonge_request(
        f"application/tournaments/{record['Challonge']['Id']}/participants"
    )
    if not ok:
        return False, data
    participants = []
    for resource in (data or {}).get("data") or []:
        attributes = challonge_attributes(resource)
        if attributes:
            # The id lives on the resource, not in its attributes.
            participants.append({**attributes, "id": resource.get("id")})
    return True, participants

async def start_bracket(record):
    """Close check-in and build the bracket from whoever turned up."""
    checked_in = [player for player in record["Players"]
                  if player["DiscordId"] in record["CheckedIn"]]

    if not record["Pool"]:
        await cancel_tournament(
            record,
            f"**{record['Name']}** can't start: no map pool was ever set, so "
            f"there's nothing to veto.",
        )
        return

    if len(checked_in) < record["MinPlayers"]:
        await cancel_tournament(
            record,
            f"**{record['Name']}** is off — only **{len(checked_in)}** of "
            f"{len(record['Players'])} registered players checked in, and it "
            f"needs {record['MinPlayers']}.",
        )
        return

    stripped = await strip_no_shows(
        record, {player["DiscordId"] for player in checked_in}
    )
    if stripped:
        print(f"tournament {record['Id']}: took the player role off "
              f"{stripped} no-show(s)")

    seeded = await seed_players(checked_in, record.get("SeedOverrides"))
    for position, player in enumerate(seeded, 1):
        score = player["SeedScore"]
        print(f"tournament {record['Id']}: seed {position} {player['Name']} "
              f"total={score['Total']} form={score['Form']} "
              f"({score['Played']} played) wins={score['Wins']}")
    ok, result = await challonge_push_field(record, seeded)
    if not ok:
        # Retried every START_RETRY_SECONDS, picking up where this stopped;
        # the host hears each new reason once, not every retry.
        previous = (record.get("StartError") or {}).get("Text")

        def note_failure(stored):
            stored["StartError"] = {"At": now_epoch(), "Text": result}
            return stored

        await update_tournament(record["Id"], note_failure)
        if result != previous:
            await tell_host(
                record,
                f"❌ Couldn't start **{record['Name']}** on Challonge — "
                f"{result}\n"
                f"-# {len(seeded)} players checked in. The bot tries again "
                f"every {START_RETRY_SECONDS // 60} minutes, carrying on from "
                f"where it stopped. The bracket is at "
                f"{record['Challonge']['Url']}.",
            )
        return

    def transform(stored):
        stored["Phase"] = "live"
        stored.pop("StartError", None)
        stored["Seeded"] = [
            {"DiscordId": player["DiscordId"], "Name": player["Name"],
             **player["SeedScore"]}
            for player in seeded
        ]
        for player in stored["Players"]:
            participant_id = result.get(player["DiscordId"])
            if participant_id:
                player["ChallongeId"] = participant_id
        return stored

    status, saved = await update_tournament(record["Id"], transform)
    if status != "ok":
        await tell_host(
            record,
            f"⚠️ **{record['Name']}** started on Challonge but the bot "
            f"couldn't save that (`{status}`). Matches won't pipeline until "
            f"it does.",
        )
        return

    await announce_tournament(saved, simple_card(
        f"**{len(seeded)}** players are in. First round is up.\n\n"
        f"🔗 {saved['Challonge']['Url']}\n\n"
        f"-# You'll be pinged in your match thread when it's ready — check "
        f"in, veto the maps, "
        f"then play.",
        heading=f"🏆 {saved['Name']} — bracket is live",
        colour=TOURNAMENT_COLOR,
    ), ping="players")
    _refreshed_since_boot.add(saved["Id"])
    await refresh_bracket(saved)

async def cancel_tournament(record, reason):
    """End a tournament that can't run, and say so where people registered."""
    status, _saved = await update_tournament(
        record["Id"], lambda stored: {**stored, "Phase": "cancelled"}
    )
    if status != "ok":
        print(f"tournament {record['Id']}: couldn't record cancellation "
              f"({status})")

    if record["Challonge"]:
        await challonge_delete_tournament(record["Challonge"]["Id"])

    await announce_tournament(record, simple_card(
        reason, heading="🏆 Cancelled", colour=discord.Color.red(),
    ), ping="players")
    await tell_host(record, reason)

async def fire_reminders(record, deadline, schedule, build, *,
                         kind="info", ping=False):
    """Post any reminder now due. Returns the Fired keys that went out."""
    now, fired = now_epoch(), []
    for lead, key in schedule:
        if key in record["Fired"]:
            continue
        # Only fire inside the window: a tournament created with less than
        # `lead` to go shouldn't emit a reminder it already missed.
        if deadline - lead <= now < deadline:
            view = build(record, deadline)
            if view is not None and await announce_tournament(
                record, view, kind=kind, ping=ping, crosspost=False
            ):
                fired.append(key)
    return fired

def registration_reminder(record, deadline):
    remaining = len(record["Players"])
    return simple_card(
        f"Registration for **{record['Name']}** closes {when(deadline, 'R')} "
        f"({when(deadline)}).\n\n"
        f"**{remaining}** registered so far.\n"
        f"-# Check-in and the map reveal happen the moment it closes.",
        heading="🏆 Registration closing", colour=TOURNAMENT_COLOR,
    )

def checkin_reminder(record, deadline):
    waiting = [player for player in record["Players"]
               if player["DiscordId"] not in record["CheckedIn"]]
    if not waiting:
        return None
    names = ", ".join(f"<@{player['DiscordId']}>" for player in waiting[:20])
    return simple_card(
        f"Check-in closes {when(deadline, 'R')} — the bracket is built from "
        f"whoever's in at that point.\n\n"
        f"**Still not checked in ({len(waiting)}):**\n{names}"
        + ("\n-# …and more." if len(waiting) > 20 else ""),
        heading="✋ Last call", colour=discord.Color.orange(),
    )

async def advance_tournament(record):
    """Fire whatever this tournament is now due for. Safe to re-run."""
    now = now_epoch()
    phase = record["Phase"]
    fired = []

    if phase == "draft":
        if now >= record["RegisterStart"]:
            await open_registration(record)
        return

    if phase == "live":
        # Matches run on their own loop, and the bracket is only read when
        # it can have changed -- see refresh_bracket.
        return

    if phase == "registration":
        deadline = checkin_opens_at(record)
        if now >= deadline:
            await open_checkin(record)
            return
        fired = await fire_reminders(
            record, deadline, REGISTRATION_REMINDERS, registration_reminder,
            kind="registration",
        )

    elif phase == "checkin":
        deadline = record["MatchesStart"]
        if now >= deadline:
            # A push that failed is retried, but not every tick: each try
            # spends Challonge requests from a 500-a-month allowance.
            failed = record.get("StartError") or {}
            if now - (failed.get("At") or 0) >= START_RETRY_SECONDS:
                await start_bracket(record)
            return
        fired = await fire_reminders(
            record, deadline, CHECKIN_REMINDERS, checkin_reminder,
            ping="players",
        )

    if fired:
        def transform(stored):
            stored["Fired"] = list(dict.fromkeys(stored["Fired"] + fired))
            return stored
        await update_tournament(record["Id"], transform)

async def advance_due_tournaments():
    try:
        index = await read_tournament_index()
    except Exception:
        print("Tournament tick couldn't read the index:")
        traceback.print_exc()
        return

    for entry in index:
        if (not isinstance(entry, dict)
                or entry.get("Phase") not in TOURNAMENT_OPEN_PHASES):
            continue
        try:
            record = await read_tournament(entry["Id"])
            if record is not None:
                await advance_tournament(record)
        except Exception:
            # One broken tournament must not stop the loop for the rest.
            print(f"Tournament tick failed for {entry.get('Id')}:")
            traceback.print_exc()

@tasks.loop(seconds=TOURNAMENT_TICK_SECONDS)
async def tournament_tick():
    # A !dev_ tournament lives in the dev universe's datastore, so every
    # universe gets its own pass -- otherwise one would sit untouched,
    # never opening registration or building its bracket.
    for universe in tournament_universes():
        token = _active_universe.set(universe)
        try:
            await advance_due_tournaments()
        except Exception:
            print(f"Tournament tick failed on universe {universe}:")
            traceback.print_exc()
        finally:
            _active_universe.reset(token)

@tournament_tick.before_loop
async def before_tournament_tick():
    await bot.wait_until_ready()

# --- The tournament's corner of the server ---------------------------------
# A tournament gets its own category, channels and roles so everything about
# it is in one place and disappears from view when it's over. Nothing here is
# ever deleted automatically: channels hold the conversation people had, so
# tearing them down is an explicit `!tournament cleanup`.

# Role names are capped well under Discord's 100, since the tournament name
# goes in front of them.
TOURNAMENT_NAME_IN_ROLE = 80
WINNER_ROLE_COLOR = discord.Color(0xFFCC4D)

def tournament_space(record):
    return record.get("Discord") or {}

def space_object(record, guild, field):
    """One stored snowflake, resolved against the guild. None if it's gone."""
    raw = tournament_space(record).get(field)
    if not raw:
        return None
    try:
        identifier = int(raw)
    except (TypeError, ValueError):
        return None
    if field.endswith("RoleId"):
        return guild.get_role(identifier)
    return guild.get_channel(identifier)

def tournament_guild(record):
    raw = tournament_space(record).get("GuildId")
    if not raw:
        return None
    try:
        return bot.get_guild(int(raw))
    except (TypeError, ValueError):
        return None

async def place_tournament_roles(guild, player_role, winner_role):
    """The player role last in the list, the champion directly below the
    shared champion role.

    Returns a list of problems. Positions are read fresh from Discord rather
    than the cache: two roles were just created, which shifts the ones below
    them, and the cache may not have caught up yet.
    """
    try:
        fetched = await guild.fetch_roles()
    except discord.HTTPException as error:
        return [f"Couldn't order the roles — {error}."]

    # Bottom to top, @everyone left out: it is always position 0.
    order = sorted((role for role in fetched if not role.is_default()),
                   key=lambda role: (role.position, role.id))
    order = [role for role in order
             if role.id not in (player_role.id, winner_role.id)]
    order.insert(0, player_role)

    problems = []
    anchor_index = next((index for index, role in enumerate(order)
                         if str(role.id) == str(CHAMPION_ROLE_ID)), None)
    me = guild.me
    if anchor_index is None:
        problems.append("Couldn't find the role the champion role goes below, "
                        "so it was left at the bottom.")
        order.insert(1, winner_role)
    elif me is None or order[anchor_index] >= me.top_role:
        problems.append("The champion role goes below a role that's higher "
                        "than mine, so I left it at the bottom — move my role "
                        "up, or move it by hand.")
        order.insert(1, winner_role)
    else:
        order.insert(anchor_index, winner_role)

    # Only the roles that actually move. Everything above the champion's new
    # spot keeps its position, so roles above mine are never touched.
    current = {role.id: role.position for role in fetched}
    positions = {role: index for index, role in enumerate(order, start=1)
                 if current.get(role.id) != index}
    if not positions:
        return problems
    try:
        await guild.edit_role_positions(positions=positions,
                                        reason="Tournament role order")
    except discord.HTTPException as error:
        problems.append(f"Couldn't order the roles — {error}.")
    return problems

async def create_tournament_space(guild, record, *, private=False):
    """Build the category, its three channels and the two roles.

    Returns (space, problems). A partial build is still returned: half a
    category is more useful than none, and the host is told what's missing.

    A private build is hidden from everyone but the admin and the bot. Nobody
    can register into one, which is the point -- it's for rehearsing the
    pipeline without an audience.
    """
    space, problems = {"GuildId": str(guild.id)}, []
    me = guild.me
    if me is None or not me.guild_permissions.manage_channels:
        return space, ["I need **Manage Channels** to build the category."]

    short = record["Name"][:TOURNAMENT_NAME_IN_ROLE]

    if me.guild_permissions.manage_roles:
        try:
            # Neither role has a colour: they mark who is in or who won, and
            # shouldn't repaint anyone's name.
            player_role = await guild.create_role(
                name=f"{short} Player", mentionable=True,
                reason=f"Tournament {record['Id']}: registered players",
            )
            space["PlayerRoleId"] = str(player_role.id)

            winner_role = await guild.create_role(
                name=f"{short} Champion", mentionable=True,
                reason=f"Tournament {record['Id']}: winner",
            )
            space["WinnerRoleId"] = str(winner_role.id)
        except discord.HTTPException as error:
            problems.append(f"Couldn't create the roles — {error}.")
        else:
            problems += await place_tournament_roles(guild, player_role,
                                                     winner_role)
    else:
        problems.append("I need **Manage Roles** to create the player and "
                        "champion roles.")

    everyone = guild.default_role
    # Each channel restates view_channel rather than inheriting it, so a
    # private category can't be undone by a channel overwrite re-granting it.
    visible = not private
    read_only = discord.PermissionOverwrite(
        view_channel=visible, send_messages=False, add_reactions=True,
    )
    # The main channel is open to talk in; its threads are not. Each match is
    # a thread here, and a thread cannot carry permissions of its own -- it
    # inherits the channel's -- so spectators are kept to reading every match
    # thread by denying @everyone thread-sending on the channel itself.
    open_to_all = discord.PermissionOverwrite(
        view_channel=visible, send_messages=visible,
        send_messages_in_threads=False,
        create_public_threads=False, create_private_threads=False,
    )
    # Info and registration are the two channels the bot must post in, and
    # denying @everyone would silence it too if its own role has no channel
    # permission of its own. It also opens the match threads.
    speaks = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, embed_links=True,
        manage_messages=True, send_messages_in_threads=True,
        create_public_threads=True, manage_threads=True,
    )
    locked = {everyone: read_only, me: speaks}
    chat_overwrites = {everyone: open_to_all, me: speaks}

    # Whoever holds the player role can type in match threads. That reaches
    # every thread, not just their own; the bot removes messages from
    # anyone outside the two players (see enforce_match_thread).
    player_role = guild.get_role(int(space["PlayerRoleId"])) \
        if space.get("PlayerRoleId") else None
    if player_role is not None:
        chat_overwrites[player_role] = discord.PermissionOverwrite(
            send_messages_in_threads=True,
        )

    # A private build still has to be visible to whoever is running it.
    if private:
        host = guild.get_member(ADMIN_USER_ID)
        if host is not None:
            watching = discord.PermissionOverwrite(
                view_channel=True, send_messages=True,
                send_messages_in_threads=True,
            )
            locked[host] = watching
            chat_overwrites[host] = watching
    open_to_all = chat_overwrites

    try:
        category = await guild.create_category(
            record["Name"], overwrites=locked,
            reason=f"Tournament {record['Id']}",
        )
        space["CategoryId"] = str(category.id)

        info = await category.create_text_channel(
            "info", overwrites=locked,
            topic=f"{record['Name']} — schedule, check-in and results.",
        )
        space["InfoChannelId"] = str(info.id)

        registration = await category.create_text_channel(
            "registration", overwrites=locked,
            topic=f"{record['Name']} — sign up here.",
        )
        space["RegistrationChannelId"] = str(registration.id)

        chat = await category.create_text_channel(
            "tournament-chat", overwrites=open_to_all,
            topic=f"{record['Name']} — talk here.",
        )
        space["ChatChannelId"] = str(chat.id)
    except discord.HTTPException as error:
        problems.append(f"Couldn't finish the category — {error}.")

    return space, problems

def tournament_destination(record, kind="info"):
    """Where an announcement of this kind belongs.

    Falls back to TOURNAMENT_CHANNEL_ID, so a tournament whose category
    failed to build still announces somewhere.
    """
    guild = tournament_guild(record)
    if guild is not None:
        field = ("RegistrationChannelId" if kind == "registration"
                 else "InfoChannelId")
        channel = space_object(record, guild, field)
        if channel is not None:
            return channel
    return tournament_channel()

async def members_with_role(record, role_field):
    """(guild, role) for one of the tournament's roles, or (None, None)."""
    guild = tournament_guild(record)
    if guild is None:
        return None, None
    role = space_object(record, guild, role_field)
    if role is None or not manageable_role(guild, role.id):
        return guild, None
    return guild, role

async def give_player_role(record, discord_id):
    """Best effort: a role that doesn't land must not fail a registration."""
    guild, role = await members_with_role(record, "PlayerRoleId")
    if role is None:
        return False
    member = guild.get_member(int(discord_id))
    if member is None:
        return False
    try:
        await member.add_roles(role, reason="Registered for the tournament")
        return True
    except discord.HTTPException:
        return False

async def strip_no_shows(record, checked_in_ids):
    """Take the player role off everyone who registered but never checked in.

    After this the role means "is actually in the bracket", which is what
    makes it worth pinging.
    """
    guild, role = await members_with_role(record, "PlayerRoleId")
    if role is None:
        return 0
    removed = 0
    for player in record["Players"]:
        if player["DiscordId"] in checked_in_ids:
            continue
        member = guild.get_member(int(player["DiscordId"]))
        if member is None or role not in member.roles:
            continue
        try:
            await member.remove_roles(role, reason="Did not check in")
            removed += 1
        except discord.HTTPException:
            continue
    return removed

async def flatten_champion_roles():
    """Stop the champion roles made before they were created unhoisted from
    being listed separately. Does nothing to a role that's already flat."""
    for entry in await read_tournament_index():
        if not isinstance(entry, dict):
            continue
        record = await read_tournament(entry["Id"])
        if record is None:
            continue
        _guild, role = await members_with_role(record, "WinnerRoleId")
        if role is None or not role.hoist:
            continue
        try:
            await role.edit(hoist=False, reason="Champion roles aren't hoisted")
        except discord.HTTPException as error:
            print(f"tournament {record['Id']}: couldn't flatten the champion "
                  f"role -- {error}")

async def crown_winner(record, discord_id):
    """Give the winner this tournament's role and the shared champion role.

    Each is given even if the other can't be. True only if both landed.
    """
    guild, role = await members_with_role(record, "WinnerRoleId")
    if guild is None:
        return False
    member = guild.get_member(int(discord_id))
    if member is None:
        return False
    wanted = (role, manageable_role(guild, int(CHAMPION_ROLE_ID)))
    roles = [item for item in wanted if item is not None]
    if not roles:
        return False
    try:
        await member.add_roles(*roles, reason="Won the tournament")
    except discord.HTTPException:
        return False
    return len(roles) == len(wanted)

async def won_another_tournament(record, discord_id):
    for entry in await read_tournament_index():
        if (not isinstance(entry, dict) or entry.get("Phase") != "done"
                or entry["Id"] == record["Id"]):
            continue
        other = await read_tournament(entry["Id"])
        if other and (other.get("Winner") or {}).get("DiscordId") == discord_id:
            return True
    return False

def tournament_info_card(record):
    """The player-facing summary pinned in #info at creation.

    Deliberately not tournament_card: that one is the host's view and carries
    setup prompts, and this is read by everyone.
    """
    container = discord.ui.Container(accent_colour=TOURNAMENT_COLOR)
    container.add_item(discord.ui.TextDisplay(
        f"## 🏆 {record['Name']}\n"
        f"-# {CHALLONGE_FORMATS[record['Format']]} · Bo{record['BestOf']}"
        + (f" · capped at {record['Cap']}" if record["Cap"] else "")
    ))
    container.add_item(discord.ui.Separator())

    checkin_at = checkin_opens_at(record)
    container.add_item(discord.ui.TextDisplay(
        f"**Registration opens** {when(record['RegisterStart'])} "
        f"({when(record['RegisterStart'], 'R')})\n"
        f"**Registration closes · check-in opens** {when(checkin_at)}\n"
        f"**Matches start** {when(record['MatchesStart'])}"
    ))
    container.add_item(discord.ui.Separator())
    container.add_item(discord.ui.TextDisplay(
        f"**How it runs**\n"
        f"· Register in <#{tournament_space(record).get('RegistrationChannelId')}> "
        f"— you need a linked Roblox account (`/link`).\n"
        f"· **Check in** once registration closes, or you're not in the "
        f"bracket. You'll be pinged when it opens.\n"
        f"· The **{TOURNAMENT_POOL_SIZE}-map pool** is revealed at check-in. "
        f"Each match vetoes it down to one map.\n"
        f"· Seeding is by career wins."
    ))

    if record["Challonge"]:
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(
            f"🔗 **Bracket** {record['Challonge']['Url']}"
        ))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(container)
    return view

async def post_to_space(record, channel_field, view):
    """Post into one of the tournament's channels. Returns the message id."""
    guild = tournament_guild(record)
    if guild is None:
        return None
    channel = space_object(record, guild, channel_field)
    if channel is None:
        return None
    try:
        message = await channel.send(view=view, allowed_mentions=SILENT)
    except discord.HTTPException as error:
        print(f"tournament {record['Id']}: couldn't post to "
              f"{channel_field} -- {error}")
        return None
    return str(message.id)

async def delete_space_message(record, channel_field, message_id):
    """Remove one of the bot's own posts. Quietly does nothing on a miss."""
    guild = tournament_guild(record)
    if guild is None or not message_id:
        return
    channel = space_object(record, guild, channel_field)
    if channel is None:
        return
    try:
        message = await channel.fetch_message(int(message_id))
        await message.delete()
    except (discord.HTTPException, ValueError, TypeError):
        pass

async def dress_tournament_space(record):
    """Fill the new channels, so neither one opens empty.

    #info gets the summary that stands for the whole tournament, and
    #registration gets the card that becomes the live signup once it opens.
    """
    space = record.get("Discord") or {}
    if not space.get("CategoryId"):
        return

    info_id = await post_to_space(
        record, "InfoChannelId", tournament_info_card(record)
    )
    if info_id:
        space["InfoMessageId"] = info_id

    waiting_id = await post_to_space(
        record, "RegistrationChannelId",
        TournamentRegisterView(record, open_now=False),
    )
    if waiting_id:
        space["RegistrationMessageId"] = waiting_id

async def delete_tournament_space(record, *, keep_champion=False):
    """Delete the category, its channels and its roles. (removed, failed).

    keep_champion leaves the champion role, for a tournament that finished:
    its winner keeps the role for good. Store space_after_teardown(record)
    afterwards so the record still knows which role that is.
    """
    guild = tournament_guild(record)
    if guild is None:
        return [], []

    removed, failed = [], []
    # Channels before the category that holds them, roles last.
    fields = ("InfoChannelId", "RegistrationChannelId", "ChatChannelId",
              "CategoryId", "PlayerRoleId")
    if not keep_champion:
        fields += ("WinnerRoleId",)
    for field in fields:
        target = space_object(record, guild, field)
        if target is None:
            continue
        try:
            await target.delete(reason=f"Tournament {record['Id']} removed")
            removed.append(f"`{target.name}`")
        except discord.HTTPException:
            failed.append(f"`{target.name}`")
    return removed, failed

def space_after_teardown(record):
    """What stays on record once the channels are gone: the champion role."""
    space = tournament_space(record)
    return {field: space[field] for field in ("GuildId", "WinnerRoleId")
            if space.get(field)}

# --- Watching the bracket finish -------------------------------------------

def final_standings(participants):
    """Everyone who placed, best first."""
    ranked = [p for p in participants
              if isinstance(p.get("final_rank"), int)]
    ranked.sort(key=lambda p: p["final_rank"])
    return ranked

async def crown_champion(record, decided=None):
    """Record the final ranks and award the champion role.

    Runs once, right after the bracket is finalized -- final ranks don't
    exist before that, and asking earlier would only spend requests.

    decided is (winner, loser) of a final the bot recorded after Challonge
    had already been finalized: Challonge's top two are from the first
    final, so those two places come from the bot instead.
    """
    ok, participants = await challonge_participants(record)
    if not ok:
        await tell_host(record, f"**{record['Name']}** is finalized, but its "
                                f"final ranks couldn't be read — "
                                f"{participants}")
        return

    if decided:
        places = {str(decided[0]): 1, str(decided[1]): 2}
        for participant in participants:
            place = places.get(str(participant.get("misc") or ""))
            if place:
                participant["final_rank"] = place
            elif participant.get("final_rank") in (1, 2):
                # Out of the final that counted: level with the semifinals.
                participant["final_rank"] = 3

    standings = final_standings(participants)
    if not standings:
        await tell_host(
            record,
            f"**{record['Name']}** is complete on Challonge, but it came "
            f"back with no final ranks, so nobody could be crowned.",
        )
        return

    champion = standings[0]
    winner_discord_id = str(champion.get("misc") or "")
    crowned = (await crown_winner(record, winner_discord_id)
               if winner_discord_id else False)

    def transform(stored):
        stored["Phase"] = "done"
        stored["Winner"] = {
            "Name": champion.get("name"),
            "DiscordId": winner_discord_id or None,
        }
        # Every finish, not only the winner's -- the next tournament seeds
        # off these. Players are keyed by Discord ID, carried on each
        # participant in misc, since that is what registration keys them by.
        stored["FieldSize"] = len(participants)
        stored["Standings"] = [
            {"DiscordId": str(participant["misc"]),
             "Name": participant.get("name"),
             "Rank": participant["final_rank"]}
            for participant in standings
            if participant.get("misc")
        ]
        return stored

    status, saved = await update_tournament(record["Id"], transform)
    if status != "ok":
        print(f"tournament {record['Id']}: couldn't record the winner "
              f"({status})")
        saved = record

    # Plain medals rather than the game's own emoji, whose top place is a
    # diamond -- a podium is read at a glance and shouldn't need decoding.
    podium = []
    for participant in standings[:3]:
        rank = participant["final_rank"]
        medal = ("🥇", "🥈", "🥉")[rank - 1] if 1 <= rank <= 3 else f"`#{rank}`"
        who = participant.get("misc")
        name = participant.get("name") or "Unknown"
        podium.append(f"{medal} **{name}**" + (f" · <@{who}>" if who else ""))

    note = ""
    if winner_discord_id and not crowned:
        note = ("\n-# Couldn't hand out the champion roles — check that mine "
                "sits above them and that they're still in the server.")

    winner_view = None
    if card_render is not None and saved.get("Standings"):
        try:
            winner_view = await build_tournament_winner_view(
                saved, saved["Standings"], len(participants), note=note.lstrip("\n"))
        except Exception:
            # The text podium below still crowns them.
            traceback.print_exc()
    await announce_tournament(saved, winner_view or simple_card(
        "\n".join(podium)
        + f"\n\n🔗 {saved['Challonge']['Url']}{note}",
        heading=f"🏆 {saved['Name']} — we have a winner",
        colour=WINNER_ROLE_COLOR,
    ))
    try:
        await log_tournament_result(saved, standings, len(participants))
    except Exception:
        # The log is a record; it must never take the crowning down with it.
        print(f"tournament {record['Id']}: results log failed:")
        traceback.print_exc()

# How far down the final standings the results log goes
TOURNAMENT_LOG_PLACES = 10

async def log_channel():
    """The results log channel, or None. Fetched when it isn't cached, since
    get_channel only knows channels the bot has seen since it started."""
    try:
        channel_id = int(TOURNAMENT_LOG_CHANNEL_ID)
    except (TypeError, ValueError):
        return None
    channel = bot.get_channel(channel_id)
    if channel is not None:
        return channel
    try:
        return await bot.fetch_channel(channel_id)
    except discord.HTTPException as error:
        print(f"Results log channel {channel_id} unreachable: {error}")
        return None

async def log_tournament_result(record, standings, field_size):
    """Post the top 10 to the results log, for good.

    Only finished tournaments get here: crown_champion runs once Challonge
    has finalized the bracket, never for a cancelled one. A !dev_ tournament
    is logged too, marked as a test.
    """
    channel = await log_channel()
    if channel is None:
        print(f"tournament {record['Id']}: not logged -- "
              f"TOURNAMENT_LOG_CHANNEL_ID is unset or unreachable")
        return

    # By rank rather than position in the list: players knocked out in the
    # same round share a rank (two 3rds without a third-place match, four
    # 5ths in single elimination), and a shared place is listed whole.
    lines = []
    for participant in standings:
        rank = participant["final_rank"]
        if rank > TOURNAMENT_LOG_PLACES:
            break
        place = ("🥇", "🥈", "🥉")[rank - 1] if rank <= 3 else f"`#{rank}`"
        who = participant.get("misc")
        name = participant.get("name") or "Unknown"
        lines.append(f"{place} **{name}**" + (f" · <@{who}>" if who else ""))

    test = str(record.get("Universe") or UNIVERSE_ID) != str(UNIVERSE_ID)
    details = (("-# 🧪 Test tournament (dev universe)\n" if test else "")
               + f"-# {CHALLONGE_FORMATS.get(record.get('Format'), '')} · "
               f"Bo{record['BestOf']} · {field_size} players · "
               f"<t:{now_epoch()}:D>")
    url = (record.get("Challonge") or {}).get("Url")
    try:
        # Nobody is pinged: it's a record, and the announcement already went out.
        await channel.send(view=simple_card(
            "\n".join(lines) + f"\n{details}" + (f"\n🔗 {url}" if url else ""),
            heading=f"🏆 {record['Name']}",
            colour=WINNER_ROLE_COLOR,
        ), allowed_mentions=SILENT)
    except discord.HTTPException as error:
        print(f"tournament {record['Id']}: couldn't post to the results "
              f"log: {error}")

# --- Winner card (image) ---------------------------------------------------
# The leaderboard card with the final standings on it: the top three on the
# podium, 4th-10th on the sheet. Replaces the "we have a
# winner" text card; previewed by !testwinner.

TOURNAMENT_WINNER_FILENAME = "winner"

def ordinal(number):
    suffix = ("th" if 10 <= number % 100 <= 20
              else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th"))
    return f"{number}{suffix}"

def tournament_place_label(rank, shared):
    """The tag under a finisher's name. A rank shared by `shared` players
    (knocked out in the same round) reads as the round's reach: four 5ths
    in an 8-player bracket are its top 8."""
    if rank == 1:
        return "Champion"
    if rank == 2:
        return "Runner-up"
    if shared > 1:
        return f"Top {rank + shared - 1}"
    return f"{ordinal(rank)} place"

class TournamentWinnerCardView(discord.ui.LayoutView):
    """The winner announcement as an image, with the podium's mentions,
    the champion-role note and a link to the bracket under it."""

    def __init__(self, card_image, *, record, mentions, note="", extension="png"):
        super().__init__(timeout=None)
        self.card_image = card_image
        self.filename = f"{TOURNAMENT_WINNER_FILENAME}.{extension}"
        gallery = discord.ui.MediaGallery()
        gallery.add_item(media=f"attachment://{self.filename}",
                         description=f"{record['Name']} — final standings")
        self.add_item(gallery)
        text = " · ".join(mentions)
        if note:
            text = (text + "\n" if text else "") + note
        if text:
            self.add_item(discord.ui.TextDisplay(text))
        url = (record.get("Challonge") or {}).get("Url")
        if url:
            row = discord.ui.ActionRow()
            row.add_item(discord.ui.Button(
                label="Bracket", style=discord.ButtonStyle.link, url=url,
                emoji="🔗",
            ))
            self.add_item(row)

    def card_files(self):
        return [discord.File(io.BytesIO(self.card_image), filename=self.filename)]

async def build_tournament_winner_view(record, standings, field_size, note=""):
    """Render the winner card. `standings` is best first, each a dict with
    DiscordId, Name and Rank (the record's "Standings")."""
    rows = [entry for entry in standings
            if isinstance(entry.get("Rank"), int)][:TOURNAMENT_LOG_PLACES]
    shared = {}
    for entry in standings:
        if isinstance(entry.get("Rank"), int):
            shared[entry["Rank"]] = shared.get(entry["Rank"], 0) + 1
    roblox_ids = {str(player["DiscordId"]): player.get("RobloxId")
                  for player in record.get("Players") or ()}
    names = {str(player["DiscordId"]): player.get("Name")
             for player in record.get("Players") or ()}

    async def equipped_effect(roblox_id):
        if normalize_user_id(roblox_id) is None:
            return None
        return username_effects.resolve_effect(
            await fetch_equipped_username_effect(normalize_user_id(roblox_id)))

    async def background():
        # The pool's first map with a picture: the maps they played on.
        maps_by_id = await get_community_maps() or {}
        for entry in record.get("Pool") or ():
            png = await fetch_map_thumbnail_png(maps_by_id.get(entry["Id"]))
            if png:
                return png
        return None

    ids = [roblox_ids.get(str(entry.get("DiscordId"))) for entry in rows]
    avatars, effects, thumbnail_png = await asyncio.gather(
        asyncio.gather(*(fetch_leaderboard_avatar(roblox_id) for roblox_id in ids[:3])),
        asyncio.gather(*(equipped_effect(roblox_id) for roblox_id in ids)),
        background(),
    )
    players = []
    for index, entry in enumerate(rows):
        rank = entry["Rank"]
        players.append({
            "rank": rank,
            "name": (entry.get("Name") or names.get(str(entry.get("DiscordId")))
                     or "Unknown"),
            "time": tournament_place_label(rank, shared[rank]),
            "tier": {1: 1, 2: 2, 3: 3}.get(rank),
            "avatar_png": avatars[index] if index < len(avatars) else None,
            "effect": effects[index],
        })

    champion = rows[0].get("Name") if rows else None
    fields = dict(
        title=record["Name"],
        subtitle=f"Won by {champion}" if champion else "",
        sheet_title=f"{field_size} {'player' if field_size == 1 else 'players'}",
        footer=(f"{CHALLONGE_FORMATS.get(record.get('Format'), '')} · "
                f"Bo{record['BestOf']} · {card_timestamp()}"),
        players=players, thumbnail_png=thumbnail_png,
    )
    if any(effects):
        image = await asyncio.to_thread(card_render.render_leaderboard_card_animated, **fields)
        extension = "webp"
    else:
        image = await asyncio.to_thread(card_render.render_leaderboard_card, **fields)
        extension = "png"

    mentions = []
    for entry in rows:
        if entry["Rank"] > 3:
            break
        if entry.get("DiscordId"):
            mentions.append(f"{('🥇', '🥈', '🥉')[entry['Rank'] - 1]} <@{entry['DiscordId']}>")
    return TournamentWinnerCardView(image, record=record, mentions=mentions,
                                    note=note, extension=extension)

def fake_finished_tournament():
    """A made-up finished tournament for !testwinner: eight players, single
    elimination, so the card shows a shared 3rd and a shared 5th."""
    names = ("RazzMaster", "SpeedyPanda", "xXLavaJumperXx", "CloudHopper",
             "Pixelated_Pete", "Noob123", "TurboTom", "Zigzag")
    ranks = (1, 2, 3, 3, 5, 5, 5, 5)
    return {
        "Id": 0, "Name": "Sample Cup", "Format": "single", "BestOf": 3,
        "Players": [{"DiscordId": str(i), "RobloxId": None, "Name": name}
                    for i, name in enumerate(names, 1)],
        "Standings": [{"DiscordId": None, "Name": name, "Rank": rank}
                      for name, rank in zip(names, ranks)],
        "FieldSize": len(names), "Pool": [],
        "Challonge": {"Url": "https://challonge.com/"},
    }

@bot.command(name="testwinner", hidden=True)
@commands.is_owner()
async def test_winner_card(ctx, tournament_id: str = None):
    """Owner-only preview of the image winner card, here, pinging nobody.
    With an ID, from that finished tournament; without, from a fake one."""
    if card_render is None:
        await ctx.send("Image cards need Pillow — run `!restart` to install it.")
        return
    async with ctx.typing():
        if tournament_id is None:
            record = fake_finished_tournament()
        else:
            record = await read_tournament(tournament_id)
            if record is None:
                await ctx.send(f"No tournament `{tournament_id}`.")
                return
            if not record.get("Standings"):
                await ctx.send(f"**{record['Name']}** has no final standings yet.")
                return
        view = await build_tournament_winner_view(
            record, record["Standings"],
            record.get("FieldSize") or len(record["Standings"]),
        )
    await ctx.send(view=view, files=view.card_files(), allowed_mentions=SILENT)

# --- !tournament cleanup ---------------------------------------------------

async def tournament_cleanup(ctx, tokens):
    """Delete a tournament's category, channels and roles.

    A finished tournament keeps its champion role: winners keep it for good.
    """
    positional, _ = split_flags(tokens)
    wanted = positional[0] if positional else None

    if wanted:
        record = await read_tournament(wanted)
        if record is None:
            await ctx.send(view=simple_card(
                f"No tournament with ID `{wanted}`.",
                colour=discord.Color.red(),
            ))
            return
    else:
        record = await active_tournament()
        if record is None:
            await ctx.send(view=simple_card(
                "No tournament is running. Name one by ID to clean up a "
                "finished one: `!tournament cleanup <id>`.",
                colour=discord.Color.greyple(),
            ))
            return
        if record["Phase"] in ("registration", "checkin", "live"):
            await ctx.send(view=simple_card(
                f"**{record['Name']}** is still `{record['Phase']}` — that "
                f"would delete the channels people are using. Cancel or "
                f"finish it first.",
                colour=discord.Color.red(),
            ))
            return

    guild = tournament_guild(record)
    if guild is None:
        await ctx.send(view=simple_card(
            "That tournament has no channels on record.",
            colour=discord.Color.greyple(),
        ))
        return

    async with ctx.typing():
        # Only a finished tournament has a champion to keep. A cancelled one
        # (left up with --keep) or a draft loses the role with everything else.
        finished = record["Phase"] == "done"
        removed, failed = await delete_tournament_space(
            record, keep_champion=finished)
        record["Discord"] = space_after_teardown(record) if finished else {}
        await save_tournament(record)

    lines = []
    if removed:
        lines.append("🗑️ Removed " + ", ".join(removed))
    if failed:
        lines.append("⚠️ Couldn't remove " + ", ".join(failed))
    if record["Discord"].get("WinnerRoleId"):
        lines.append("-# The champion role stays.")
    await ctx.send(view=simple_card(
        "\n".join(lines) or "There was nothing left to remove.",
        heading=f"🧹 {record['Name']}",
    ))

# --- Matches ---------------------------------------------------------------
# From here the bot runs each match: it notices Challonge has one ready,
# opens a thread, checks both players in, runs the map veto, hands them the
# map, and reports the result back. Challonge still decides who plays whom;
# the bot only ever reports scores into it.
#
# A match record lives in record["Matches"], keyed by Challonge's match id:
#   Code, Round        -- how Challonge labels it ("A", round 1)
#   High, Low          -- Discord IDs, by seed; High is the better seed
#   State              -- checkin -> veto -> playing -> done
#   ThreadId, MessageId-- the match thread and the one card edited through
#                         every state
#   CheckedIn, Deadline, Bans, Map, Winner, Score, How

# Deadlines inside a match are a minute long, which the 60s scheduler can't
# keep, so matches get a loop of their own.
MATCH_TICK_SECONDS = 15
BAN_SECONDS = 60
# Who takes each of the four bans. The lower seed opens and closes the veto,
# the higher seed takes the two in the middle.
BAN_ORDER = ("low", "high", "high", "low")
# Buttons are routed by custom_id through one listener rather than a view
# per message, so a veto survives a redeploy with nothing to re-register.
MATCH_BUTTON_PREFIX = "tm:"
# Match data the game reads, and the result it writes back. Both live in the
# tournament store: the bot writes JSON text (all Open Cloud v2 will take),
# the game decodes it with one JSONDecode; the game writes a plain table.
MATCH_KEY = "Match_{id}"
RESULT_KEY = "Result_{id}"

# Match threads -> the Discord IDs allowed to speak in them. Kept in memory
# so on_message can police a thread without a datastore read per message;
# rebuilt from the record on every match tick, so it survives a restart.
_match_threads = {}
# The first raw match Challonge returns is logged once per process: v2.1
# doesn't document the list response, and this is how a field mismatch gets
# fixed from one log line instead of guesswork.
_logged_match_shape = False

def player_by_discord(record, discord_id):
    for player in record["Players"]:
        if player["DiscordId"] == str(discord_id):
            return player
    return None

def player_name(record, discord_id):
    player = player_by_discord(record, discord_id)
    return player["Name"] if player else "Unknown"

def seed_of(record, discord_id):
    """1-based seed, or a large number for anyone the seeding missed."""
    for position, entry in enumerate(record.get("Seeded") or [], 1):
        if isinstance(entry, dict) and entry.get("DiscordId") == discord_id:
            return position
    return 10_000

def pool_entry(record, map_id):
    for entry in record["Pool"]:
        if entry["Id"] == map_id:
            return entry
    return {"Id": map_id, "Name": f"Map {map_id}", "Creator": None}

def remaining_maps(record, match):
    banned = {ban["Map"] for ban in match.get("Bans") or []}
    return [entry for entry in record["Pool"] if entry["Id"] not in banned]

def ban_turn(match):
    """The Discord ID due to ban next, or None once the veto is over."""
    count = len(match.get("Bans") or [])
    if count >= len(BAN_ORDER):
        return None
    return match["High"] if BAN_ORDER[count] == "high" else match["Low"]

def match_label(record, match):
    return (f"{match.get('Code') or '?'} · "
            + ("🥉 3rd place · " if match.get("ThirdPlace") else "")
            # Challonge numbers the losers bracket's rounds below zero.
            + ("🔻 Losers · " if isinstance(match.get("Round"), int)
               and match["Round"] < 0 else "")
            + f"{player_name(record, match['High'])}"
            f" vs {player_name(record, match['Low'])}")

def losses(record, discord_id):
    """Finished matches this player lost -- two is out in double elimination."""
    return sum(1 for match in record["Matches"].values()
               if match.get("State") == "done" and match.get("Winner")
               and match["Winner"] != discord_id
               and discord_id in (match["High"], match["Low"]))

def has_lost(record, discord_id):
    return any(match.get("State") == "done" and match.get("Winner")
               and match["Winner"] != discord_id
               and discord_id in (match["High"], match["Low"])
               for match in record["Matches"].values())

def awaits_third_place(record, discord_id):
    """A single-elimination semifinal loser whose third-place match hasn't
    opened yet -- out of the title, not out of the tournament."""
    if record["Format"] != "single":
        return False
    if any(match.get("ThirdPlace") for match in record["Matches"].values()):
        return False
    # ceil(log2(field)): the number of rounds, so the semifinal is the last
    # but one.
    rounds = (max(len(record.get("Seeded") or []), 2) - 1).bit_length()
    return rounds >= 2 and any(
        match.get("State") == "done" and match.get("Winner") != discord_id
        and discord_id in (match["High"], match["Low"])
        and match.get("Round") == rounds - 1
        for match in record["Matches"].values())

def find_match(record, reference):
    """A match by Challonge's letter, its id, or None."""
    wanted = str(reference).strip().lower()
    for match_id, match in record["Matches"].items():
        if (str(match.get("Code") or "").lower() == wanted
                or str(match_id) == wanted):
            return match_id, match
    return None, None

def match_of_player(record, discord_id):
    """The player's match that isn't finished yet, as (id, match)."""
    for match_id, match in record["Matches"].items():
        if (match.get("State") != "done"
                and discord_id in (match["High"], match["Low"])):
            return match_id, match
    return None, None

# --- Reading matches off Challonge -----------------------------------------

def match_participants(resource):
    """The two Challonge participant IDs on a match, or None.

    The v2.1 list response isn't documented, so this accepts every shape
    Challonge has used: player1_id/player2_id attributes, a
    points_by_participant list, or JSON:API relationships.
    """
    attributes = challonge_attributes(resource)
    if attributes.get("player1_id") and attributes.get("player2_id"):
        return [str(attributes["player1_id"]), str(attributes["player2_id"])]

    points = attributes.get("points_by_participant")
    if isinstance(points, list):
        ids = [str(entry.get("participant_id")) for entry in points
               if isinstance(entry, dict) and entry.get("participant_id")]
        if len(ids) == 2:
            return ids

    relationships = resource.get("relationships") or {}
    ids = []
    for key in ("player1", "player2"):
        data = (relationships.get(key) or {}).get("data") or {}
        if data.get("id"):
            ids.append(str(data["id"]))
    return ids if len(ids) == 2 else None

def match_entrants(resource):
    """Whoever is already placed in a match, even one still waiting on its
    second player -- match_participants only answers once both are in."""
    attributes = challonge_attributes(resource)
    ids = {str(attributes[key]) for key in ("player1_id", "player2_id")
           if attributes.get(key)}
    for entry in attributes.get("points_by_participant") or []:
        if isinstance(entry, dict) and entry.get("participant_id"):
            ids.add(str(entry["participant_id"]))
    relationships = resource.get("relationships") or {}
    for key in ("player1", "player2"):
        data = (relationships.get(key) or {}).get("data") or {}
        if data.get("id"):
            ids.add(str(data["id"]))
    return sorted(ids)

async def challonge_matches(record):
    """Every match in the bracket. Returns (ok, [match dict]) or (False, why)."""
    global _logged_match_shape
    ok, data = await challonge_request(
        f"application/tournaments/{record['Challonge']['Id']}/matches"
    )
    if not ok:
        return False, data

    matches = []
    for resource in (data or {}).get("data") or []:
        if not isinstance(resource, dict):
            continue
        if not _logged_match_shape:
            _logged_match_shape = True
            print(f"challonge match shape: {json.dumps(resource)[:600]}")
        attributes = challonge_attributes(resource)
        matches.append({
            "Id": str(resource.get("id")),
            "Code": attributes.get("identifier"),
            "Round": attributes.get("round"),
            "State": attributes.get("state"),
            "Participants": match_participants(resource),
            "Entrants": match_entrants(resource),
            "Winner": (str(attributes["winner_id"])
                       if attributes.get("winner_id") else None),
        })
    return True, matches

async def challonge_report(record, match, winner_id, scores):
    """Report a finished match. scores is {discord_id: int}."""
    rows = []
    for discord_id in (match["High"], match["Low"]):
        player = player_by_discord(record, discord_id)
        row = {
            "participant_id": str((player or {}).get("ChallongeId") or ""),
            "score_set": str(scores.get(discord_id, 0)),
        }
        # Challonge wants advancing set on the winner and absent otherwise.
        if discord_id == winner_id:
            row["advancing"] = True
        rows.append(row)

    return await challonge_request(
        f"application/tournaments/{record['Challonge']['Id']}"
        f"/matches/{match['Id']}",
        method="PUT",
        payload={"data": {"type": "Match", "attributes": {"match": rows}}},
    )

# --- The match card --------------------------------------------------------

def match_button(action, match_id, *extra, label, style, emoji=None,
                 disabled=False):
    custom_id = ":".join([MATCH_BUTTON_PREFIX.rstrip(":"), action, match_id,
                          *[str(part) for part in extra]])
    return discord.ui.Button(label=label[:80], style=style, emoji=emoji,
                             custom_id=custom_id, disabled=disabled)

def tournament_match_url(record, match_id):
    """The Play/Spectate link, in the universe the tournament was made in."""
    live = str(record.get("Universe") or UNIVERSE_ID) == str(UNIVERSE_ID)
    place_id = PUBLIC_GAME_PLACE_ID if live else DEV_PUBLIC_GAME_PLACE_ID
    return TOURNAMENT_MATCH_URL_TEMPLATE.format(
        place_id=place_id, match_id=quote(str(match_id), safe=""))

def pool_card_gallery(record):
    gallery = discord.ui.MediaGallery()
    gallery.add_item(media=f"attachment://{TOURNAMENT_POOL_FILENAME}",
                     description=f"{record['Name']} map pool")
    return gallery

def match_card(record, match_id, match, pool_image=None, result_file=None):
    """The one message in a match thread, rendered for its current state.

    With `pool_image` (render_tournament_pool's PNG for this match) the
    veto and the map picked show it; send it as TOURNAMENT_POOL_FILENAME.
    With `result_file` (match_result_image's filename) a finished match
    shows that picture in place of its headline.
    """
    container = discord.ui.Container(accent_colour=TOURNAMENT_COLOR)
    high, low = match["High"], match["Low"]
    container.add_item(discord.ui.TextDisplay(
        f"## ⚔️ {match_label(record, match)}\n"
        f"-# Round {match.get('Round') or '?'} · Bo{record['BestOf']} · "
        f"<@{high}> (seed {seed_of(record, high)}) vs "
        f"<@{low}> (seed {seed_of(record, low)})"
    ))
    container.add_item(discord.ui.Separator())
    state = match.get("State")

    if state == "checkin":
        waiting = [who for who in (high, low)
                   if who not in match.get("CheckedIn", [])]
        container.add_item(discord.ui.TextDisplay(
            f"**Check in** by {when(match['Deadline'])} "
            f"({when(match['Deadline'], 'R')}).\n"
            + ("Still waiting on " + " and ".join(f"<@{w}>" for w in waiting)
               if waiting else "Both in — starting the veto.")
            + "\n-# Miss it and your opponent takes the match."
        ))
        row = discord.ui.ActionRow()
        row.add_item(match_button("checkin", match_id, label="Check in",
                                  style=discord.ButtonStyle.success,
                                  emoji="✋"))
        container.add_item(row)

    elif state == "veto" and pool_image is not None:
        turn = ban_turn(match)
        banned = {ban["Map"] for ban in match.get("Bans") or []}
        container.add_item(pool_card_gallery(record))
        container.add_item(discord.ui.TextDisplay(
            f"<@{turn}> to ban · {when(match['Deadline'], 'R')}\n"
            f"-# Ban order: lower seed, higher, higher, lower. Out of time "
            f"bans a random map."
        ))
        row = discord.ui.ActionRow()
        for entry in record["Pool"]:
            row.add_item(match_button(
                "ban", match_id, entry["Id"], label=entry["Name"],
                style=discord.ButtonStyle.danger,
                disabled=entry["Id"] in banned,
            ))
        container.add_item(row)

    elif state == "veto":
        turn = ban_turn(match)
        lines = []
        banned = {ban["Map"]: ban for ban in match.get("Bans") or []}
        for entry in record["Pool"]:
            ban = banned.get(entry["Id"])
            if ban:
                how = " (timed out)" if ban.get("Auto") else ""
                lines.append(f"~~{entry['Name']}~~ — banned by "
                             f"{player_name(record, ban['By'])}{how}")
            else:
                lines.append(f"**{entry['Name']}**")
        container.add_item(discord.ui.TextDisplay(
            "## 🗺️ Map veto\n" + "\n".join(lines) + "\n\n"
            f"<@{turn}> to ban · {when(match['Deadline'], 'R')}\n"
            f"-# Ban order: lower seed, higher, higher, lower. Out of time "
            f"bans a random map."
        ))
        # Five buttons fit one row; every map stays listed, banned ones
        # disabled, so the veto reads as a history.
        row = discord.ui.ActionRow()
        for entry in record["Pool"]:
            row.add_item(match_button(
                "ban", match_id, entry["Id"], label=entry["Name"],
                style=discord.ButtonStyle.danger,
                disabled=entry["Id"] in banned,
            ))
        container.add_item(row)

    elif state == "playing":
        chosen = pool_entry(record, match["Map"])
        by = f" · by {chosen['Creator']}" if chosen.get("Creator") else ""
        if pool_image is not None:
            container.add_item(pool_card_gallery(record))
        container.add_item(discord.ui.TextDisplay(
            f"## 🎯 {chosen['Name']}\n-# `{chosen['Id']}`{by}\n\n"
            f"<@{high}> <@{low}> — you're up. Best of {record['BestOf']} "
            f"on this map.\n"
            f"-# The result is picked up automatically once the game reports "
            f"it. A host can also enter it. Anyone else who opens the match "
            f"joins as a spectator."
        ))
        # One link for both: the game seats the two players and makes
        # everyone else a spectator.
        url = tournament_match_url(record, match_id)
        row = discord.ui.ActionRow()
        row.add_item(discord.ui.Button(
            label="Play", style=discord.ButtonStyle.link, emoji="▶️",
            url=url,
        ))
        row.add_item(discord.ui.Button(
            label="Spectate", style=discord.ButtonStyle.link, emoji="👀",
            url=url,
        ))
        container.add_item(row)

    elif state == "done":
        winner = match.get("Winner")
        how = {
            "walkover": "walkover — the other player didn't check in",
            "forfeit": "forfeit",
            "host": "entered by a host",
            "challonge": "entered on Challonge",
            "game": "reported by the game",
            "game-no-show": "reported by the game — the other player "
                            "didn't show up",
            "game-disconnect": "reported by the game — the other player "
                               "disconnected and didn't come back",
        }.get(match.get("How"), match.get("How") or "")
        if result_file:
            gallery = discord.ui.MediaGallery()
            gallery.add_item(media=f"attachment://{result_file}",
                             description=match_label(record, match))
            container.add_item(gallery)
            container.add_item(discord.ui.TextDisplay(
                (f"-# 🏁 <@{winner}> wins" if winner else "-# 🏁 Finished")
                + (f" · {how}" if how else "")
            ))
            view = discord.ui.LayoutView(timeout=None)
            view.add_item(container)
            return view
        headline = (f"## 🏁 <@{winner}> wins"
                    + (f" {match['Score']}" if match.get("Score") else "")
                    if winner else "## 🏁 Finished")
        container.add_item(discord.ui.TextDisplay(
            headline + (f"\n-# {how}" if how else "")
        ))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(container)
    return view

async def match_thread(record, match):
    guild = tournament_guild(record)
    if guild is None or not match.get("ThreadId"):
        return None
    thread = guild.get_thread(int(match["ThreadId"]))
    if thread is None:
        try:
            thread = await bot.fetch_channel(int(match["ThreadId"]))
        except (discord.HTTPException, ValueError):
            return None
    return thread

async def match_pool_image(record, match):
    """The pool card for a match in its veto or playing its map, else None.
    A render that fails leaves the card on its text list."""
    if match.get("State") not in ("veto", "playing"):
        return None
    try:
        return await render_tournament_pool(record, match)
    except Exception:
        print(f"tournament {record.get('Id')}: pool card render failed:")
        traceback.print_exc()
        return None

class TestVetoView(CardView):
    """!testveto: a match card's veto on a made-up match, played through
    by its buttons with nothing saved and nobody pinged."""

    def __init__(self, record, match, image):
        super().__init__()
        self.record, self.match, self.image = record, match, image
        self.build()

    def build(self):
        self.clear_items()
        card = match_card(self.record, "test", self.match, pool_image=self.image)
        for child in list(card.children):
            card.remove_item(child)
            self.add_item(child)
        # The ban buttons carry the live tm: IDs the match listener routes;
        # give them IDs of their own and answer them here.
        for item in self.walk_children():
            if (isinstance(item, discord.ui.Button) and item.custom_id
                    and item.custom_id.startswith(f"{MATCH_BUTTON_PREFIX}ban:")):
                map_id = item.custom_id.rsplit(":", 1)[1]
                item.custom_id = f"testveto:{secrets.token_hex(4)}:{map_id}"
                item.callback = functools.partial(self.ban, map_id=map_id)

    def card_files(self):
        if self.image is None:
            return []
        return [discord.File(io.BytesIO(self.image), filename=TOURNAMENT_POOL_FILENAME)]

    @keeps_context
    async def ban(self, interaction, map_id):
        await interaction.response.defer()
        match = self.match
        chosen = next((entry["Id"] for entry in self.record["Pool"]
                       if str(entry["Id"]) == map_id), None)
        if match.get("State") != "veto" or chosen is None:
            return
        match["Bans"].append({"Map": chosen, "By": ban_turn(match), "Auto": False})
        left = remaining_maps(self.record, match)
        if len(match["Bans"]) >= len(BAN_ORDER) or len(left) == 1:
            match.update({"State": "playing", "Map": left[0]["Id"], "Deadline": None})
        else:
            match["Deadline"] = now_epoch() + BAN_SECONDS
        self.image = await match_pool_image(self.record, match)
        self.build()
        await show_card(interaction, self)

@bot.command(name="testveto", hidden=True)
@commands.is_owner()
async def test_veto_card(ctx):
    """Owner-only preview of a match veto with the pool card: a made-up
    match on random public maps. Its ban buttons work, on this message
    only -- nothing is saved and nobody is pinged."""
    if card_render is None:
        await ctx.send("Image cards need Pillow — run `!restart` to install it.")
        return
    async with ctx.typing():
        record = await fake_checkin_tournament()
        if not record["Pool"]:
            await ctx.send("No public maps to make a pool from.")
            return
        # Made-up Discord IDs: the mentions show as unknown users, never
        # anyone real.
        record.update({
            "BestOf": 3, "Universe": UNIVERSE_ID,
            "Players": [{"DiscordId": "1", "Name": "RazzMaster"},
                        {"DiscordId": "2", "Name": "SpeedyPanda"}],
            "Seeded": [{"DiscordId": "1"}, {"DiscordId": "2"}],
        })
        match = {"Id": "test", "Code": "C", "Round": 2, "High": "1", "Low": "2",
                 "State": "veto", "Bans": [], "Map": None,
                 "Deadline": now_epoch() + BAN_SECONDS}
        view = TestVetoView(record, match, await match_pool_image(record, match))
    view.message = await ctx.send(view=view, files=view.card_files(),
                                  allowed_mentions=SILENT)

# A finished match's card shows the result as a rendered versus card: both
# players, the winner crowned, the score or how it was decided. Off until
# the image tournament cards go live; !testmatchresult previews it.
MATCH_RESULT_CARD = True

# How a match was decided without being played out -> (the loser's big
# text, the loser's pill, how the summary says it was won).
MATCH_RESULT_HOW = {
    "walkover": ("L", "No check-in", "by walkover"),
    "forfeit": ("FF", "Forfeited", "by forfeit"),
    "game-no-show": ("L", "No-show", "by no-show"),
    "game-disconnect": ("L", "Disconnected", "by disconnect"),
}

def match_loser_note(record, match, loser):
    """Where losing this match leaves the loser."""
    if match.get("ThirdPlace"):
        return "4th place"
    if record.get("Format") == "double" and losses(record, loser) < 2:
        return "Drops to losers"
    if awaits_third_place(record, loser):
        return "Plays for 3rd"
    return "Eliminated"

def match_result_fields(record, match):
    """render_versus_card's `match` for a finished match, the higher seed
    on the left as in the thread title."""
    winner = match.get("Winner")
    loser_text, loser_note, by = MATCH_RESULT_HOW.get(match.get("How"), (None, None, None))
    # Score is the winner's first; a walkover's or forfeit's 1-0 is made up.
    score = match.get("Score") or ""
    numbers = (score.split("-") if by is None and re.fullmatch(r"\d+-\d+", score)
               else None)
    sides = []
    for who in (match["High"], match["Low"]):
        won = winner == who
        if winner is None:
            big, note = "–", "Finished"
        elif won:
            big, note = (numbers[0] if numbers else "W"), "Winner"
        else:
            big = numbers[1] if numbers else (loser_text or "L")
            note = loser_note or match_loser_note(record, match, who)
        seed = seed_of(record, who)
        sides.append(dict(won=won, score=big, note=note,
                          subtitle=f"Seed {seed}" if seed < 10_000 else ""))

    if winner is None:
        summary = f"{match_label(record, match)} · Finished"
    else:
        summary = f"{player_name(record, winner)} wins " + (
            f"{numbers[0]}–{numbers[1]}" if numbers else by or "")
    if match.get("ThirdPlace"):
        summary += " · 3rd place"
    if match.get("Map") is not None:
        summary += f" · {pool_entry(record, match['Map'])['Name']}"
    return dict(sides=sides, summary=summary.replace("  ", " ").strip())

async def match_result_player(record, discord_id):
    """render_versus_card's dict for one player in the match: the compare
    card's avatar, background and effect, by their linked Roblox account."""
    player = player_by_discord(record, discord_id) or {}
    roblox_id = normalize_user_id(player.get("RobloxId"))
    fields = dict(username=player.get("Name") or "Unknown")
    if roblox_id is None:
        return fields
    avatar_png, background_png, equipped = await asyncio.gather(
        fetch_avatar_png(roblox_id), fetch_profile_background_png(roblox_id),
        fetch_equipped_username_effect(roblox_id),
    )
    fields.update(avatar_png=avatar_png, background_png=background_png,
                  effect=username_effects.resolve_effect(equipped))
    return fields

async def match_result_image(record, match):
    """The finished match as (image bytes, filename), or None. A render
    that fails leaves the card on its text headline."""
    if card_render is None or match.get("State") != "done":
        return None
    try:
        left, right = await asyncio.gather(
            match_result_player(record, match["High"]),
            match_result_player(record, match["Low"]),
        )
        image, extension = await asyncio.to_thread(
            card_render.render_versus_card, left=left, right=right,
            match=match_result_fields(record, match))
    except Exception:
        print(f"tournament {record.get('Id')}: match result render failed:")
        traceback.print_exc()
        return None
    return image, f"match-result.{extension}"

# !testmatchresult's made-up endings: (How, Score with the winner's first).
TEST_MATCH_ENDINGS = {
    "played": ("game", "2-1"),
    "host": ("host", "3-2"),
    "ff": ("forfeit", "1-0"),
    "walkover": ("walkover", "1-0"),
    "noshow": ("game-no-show", "1-0"),
    "dc": ("game-disconnect", "1-0"),
    "challonge": ("challonge", None),
}

async def find_any_match(reference):
    """A match by letter or id in the live tournament, else the latest
    ones: (record, match id, match), or Nones."""
    record = await active_tournament()
    if record is not None:
        match_id, match = find_match(record, reference)
        if match is not None:
            return record, match_id, match
    for entry in list(reversed(await read_tournament_index()))[:5]:
        if not isinstance(entry, dict) or (record and entry.get("Id") == record["Id"]):
            continue
        other = await read_tournament(entry["Id"])
        if other is None:
            continue
        match_id, match = find_match(other, reference)
        if match is not None:
            return other, match_id, match
    return None, None, None

@bot.command(name="testmatchresult", hidden=True)
@commands.is_owner()
async def test_match_result_card(ctx, reference: str = None):
    """Owner-only preview of a finished match's result card, here, pinging
    nobody. `!testmatchresult [match]`: a match's letter or id from the live
    or a recent tournament; without one, a made-up match -- or one of
    played, host, ff, walkover, noshow, dc, challonge for how it ended."""
    if card_render is None:
        await ctx.send("Image cards need Pillow — run `!restart` to install it.")
        return
    ending = TEST_MATCH_ENDINGS.get((reference or "played").lower())
    async with ctx.typing():
        if ending is None:
            record, match_id, match = await find_any_match(reference)
            if match is None:
                await ctx.send(f"No match `{reference}` in the live or recent tournaments.")
                return
            if match.get("State") != "done":
                await ctx.send(f"{match_label(record, match)} isn't finished yet.")
                return
        else:
            how, score = ending
            # Made-up Discord IDs: the mentions show as unknown users.
            record = {
                "Id": 0, "Name": "Sample Cup", "Format": "single", "BestOf": 3,
                "Players": [{"DiscordId": "1", "RobloxId": None, "Name": "RazzMaster"},
                            {"DiscordId": "2", "RobloxId": None, "Name": "SpeedyPanda"}],
                "Seeded": [{"DiscordId": "1"}, {"DiscordId": "2"}],
                "Pool": [{"Id": 1, "Name": "Lava Tower"}], "Matches": {},
            }
            # The lower seed wins a forfeit, so both sides get a turn.
            winner = "2" if how == "forfeit" else "1"
            match_id, match = "test", {
                "Id": "test", "Code": "C", "Round": 2, "High": "1", "Low": "2",
                "State": "done", "Winner": winner, "Score": score, "How": how,
                "Map": None if how in ("walkover", "challonge") else 1,
            }
        result = await match_result_image(record, match)
        if result is None:
            await ctx.send("Couldn't render that result — the log has why.")
            return
    image, filename = result
    await ctx.send(view=match_card(record, match_id, match, result_file=filename),
                   files=[discord.File(io.BytesIO(image), filename=filename)],
                   allowed_mentions=SILENT)

async def refresh_match_card(record, match_id, match, *, ping=False):
    """Re-render the card in place. Returns True when it landed."""
    thread = await match_thread(record, match)
    if thread is None or not match.get("MessageId"):
        return False
    try:
        message = await thread.fetch_message(int(match["MessageId"]))
        result = (await match_result_image(record, match)
                  if MATCH_RESULT_CARD and match.get("State") == "done" else None)
        if result is not None:
            image, filename = result
            await message.edit(
                view=match_card(record, match_id, match, result_file=filename),
                attachments=[discord.File(io.BytesIO(image), filename=filename)])
        elif MATCH_VETO_POOL_CARD:
            image = await match_pool_image(record, match)
            # Every edit replaces the attachments, so the picture goes once
            # the match is past it.
            await message.edit(
                view=match_card(record, match_id, match, pool_image=image),
                attachments=[discord.File(io.BytesIO(image),
                                          filename=TOURNAMENT_POOL_FILENAME)]
                if image else [])
        else:
            await message.edit(view=match_card(record, match_id, match))
    except (discord.HTTPException, ValueError):
        return False
    # An edit never pings, so a turn that needs someone's attention says so
    # in a short message of its own.
    if ping:
        try:
            await thread.send(ping, allowed_mentions=discord.AllowedMentions(
                users=True, roles=False, everyone=False))
        except discord.HTTPException:
            pass
    return True

def sync_match_threads(record):
    """Rebuild who may talk in each match thread."""
    for match in record["Matches"].values():
        thread_id = match.get("ThreadId")
        if not thread_id:
            continue
        if match.get("State") == "done":
            _match_threads.pop(int(thread_id), None)
        else:
            _match_threads[int(thread_id)] = {
                match["High"], match["Low"], str(ADMIN_USER_ID),
            }

async def enforce_match_thread(message):
    """Delete messages in a match thread from anyone but its two players.

    Permissions already keep spectators out of every thread; this catches a
    player -- who can type in threads -- wandering into someone else's match.
    """
    allowed = _match_threads.get(message.channel.id)
    if allowed is None or message.author.bot:
        return
    if str(message.author.id) in allowed:
        return
    try:
        await message.delete()
    except discord.HTTPException:
        pass

# --- Match lifecycle -------------------------------------------------------

async def open_match(record, found):
    """A match Challonge just made ready: record it and open its check-in."""
    by_participant = {str(player.get("ChallongeId")): player
                      for player in record["Players"]
                      if player.get("ChallongeId")}
    players = [by_participant.get(pid) for pid in found["Participants"]]
    if not all(players):
        print(f"tournament {record['Id']}: match {found['Id']} has a "
              f"participant the bot doesn't know ({found['Participants']})")
        # Someone added on Challonge's site carries no Discord ID, so their
        # match can't open here. Only asked about when the bracket is read,
        # which is rare, so this doesn't repeat every tick.
        await tell_host(
            record,
            f"Match {found.get('Code') or found['Id']} is ready on Challonge, "
            f"but has a player the bot doesn't know — probably added on "
            f"Challonge's site. It won't open here.\n"
            f"-# Decide it on Challonge, then run `!tournament sync`.",
        )
        return

    first, second = (player["DiscordId"] for player in players)
    high, low = sorted((first, second), key=lambda d: seed_of(record, d))
    match = {
        "Id": found["Id"], "Code": found.get("Code"),
        "Round": found.get("Round"),
        "High": high, "Low": low, "State": "checkin",
        "CheckedIn": [], "Bans": [], "Map": None,
        "Deadline": now_epoch() + record["MatchCheckinMinutes"] * 60,
    }
    # In single elimination only the third-place match pairs two players
    # who have both lost already.
    if record["Format"] == "single" and all(
            has_lost(record, who) for who in (high, low)):
        match["ThirdPlace"] = True

    guild = tournament_guild(record)
    chat = (space_object(record, guild, "ChatChannelId")
            if guild is not None else None) or tournament_channel()
    if chat is None:
        await tell_host(record, f"Match {match_label(record, match)} is ready "
                                f"but there's no channel to open it in.")
        return

    try:
        thread = await chat.create_thread(
            name=match_label(record, match)[:100],
            type=discord.ChannelType.public_thread,
            auto_archive_duration=1440,
        )
        for discord_id in (high, low):
            try:
                await thread.add_user(discord.Object(id=int(discord_id)))
            except discord.HTTPException:
                pass
        message = await thread.send(
            view=match_card(record, found["Id"], match),
            allowed_mentions=discord.AllowedMentions(users=True),
        )
    except discord.HTTPException as error:
        await tell_host(record, f"Couldn't open a thread for "
                                f"{match_label(record, match)} — {error}")
        return

    match["ThreadId"], match["MessageId"] = str(thread.id), str(message.id)

    def transform(stored):
        # Another tick may have opened it first; the first one wins.
        if found["Id"] in stored["Matches"]:
            return None
        stored["Matches"][found["Id"]] = match
        return stored

    status, saved = await update_tournament(record["Id"], transform)
    if status != "ok" or saved is None:
        # Lost the race: take the duplicate thread back down.
        try:
            await thread.delete()
        except discord.HTTPException:
            pass
        return

    # The match card in the thread mentions both players; nobody is DMed.
    _match_threads[thread.id] = {high, low, str(ADMIN_USER_ID)}

async def finish_match(record, match_id, winner_id, scores, how):
    """Report a result and close the match. Returns (ok, message)."""
    match = record["Matches"].get(match_id)
    if match is None:
        return False, "That match isn't on record."
    if match.get("State") == "done":
        return False, "That match is already finished."

    # Challonge learns first: if it refuses, nothing here claims otherwise --
    # unless its bracket is already finalized and can't take results at all,
    # as after a reopened final. Then the bot's record is the only one left.
    frozen = False
    if how != "challonge":
        ok, reason = await challonge_report(record, match, winner_id, scores)
        if not ok:
            if not await challonge_finalized(record):
                return False, f"Challonge wouldn't take it — {reason}"
            frozen = True

    loser_id = match["Low"] if winner_id == match["High"] else match["High"]
    score = (f"{scores.get(winner_id, 0)}-{scores.get(loser_id, 0)}"
             if scores and winner_id else None)

    raced = {"done": False}

    def transform(stored):
        current = stored["Matches"].get(match_id)
        if current is None:
            return None
        if current.get("State") == "done":
            raced["done"] = True
            return None
        current.update({"State": "done", "Winner": winner_id,
                        "Score": score, "How": how,
                        "FinishedAt": now_epoch()})
        return stored

    status, saved = await update_tournament(record["Id"], transform)
    if raced["done"]:
        return True, f"{match_label(record, match)} is finished."
    if status != "ok" or saved is None:
        return False, f"Challonge has it, but the bot couldn't save it ({status})."

    done = saved["Matches"][match_id]
    await refresh_match_card(saved, match_id, done)
    _match_threads.pop(int(done.get("ThreadId") or 0), None)
    thread = await match_thread(saved, done)
    if thread is not None:
        try:
            await thread.edit(locked=True, archived=True)
        except discord.HTTPException:
            pass
    # Following a result from Challonge happens inside a refresh already;
    # anything the bot reported itself is worth one read to open what's next.
    if frozen:
        # Nothing opens on a finalized bracket, so this was the last match
        # once nothing else is waiting.
        waiting = [m for m in saved["Matches"].values()
                   if m.get("State") != "done"]
        if not waiting and saved["Phase"] == "live":
            await crown_champion(saved, decided=(winner_id, loser_id))
        elif waiting:
            await tell_host(
                saved,
                f"Challonge's bracket is finalized, so "
                f"{match_label(saved, done)} is only on the bot's record. "
                f"The winner is crowned once these are decided too:\n"
                + "\n".join(f"· {match_label(saved, m)}" for m in waiting)
                + "\n-# `!tournament result` or `!tournament ff` each one.",
            )
        # No bracket read follows a finalized bracket's result, so the card
        # is redrawn here, after any crowning.
        await update_bracket_card(saved)
    elif how != "challonge":
        await refresh_bracket(saved)
    if winner_id is None:
        return True, f"{match_label(saved, done)} is finished."
    return True, (f"**{player_name(saved, winner_id)}** wins "
                  f"{match_label(saved, done)}" + (f" {score}" if score else ""))

async def begin_veto(record, match_id):
    def transform(stored):
        match = stored["Matches"].get(match_id)
        if match is None or match.get("State") != "checkin":
            return None
        match.update({"State": "veto", "Bans": [],
                      "Deadline": now_epoch() + BAN_SECONDS})
        return stored

    status, saved = await update_tournament(record["Id"], transform)
    if status == "ok" and saved is not None:
        match = saved["Matches"][match_id]
        await refresh_match_card(
            saved, match_id, match,
            ping=f"<@{ban_turn(match)}>, you ban first.",
        )

async def apply_ban(record, match_id, map_id, by, *, auto=False):
    """Record one ban. Returns (ok, message) for whoever asked."""
    state = {"why": None}

    def transform(stored):
        match = stored["Matches"].get(match_id)
        if match is None or match.get("State") != "veto":
            state["why"] = "The veto isn't running."
            return None
        if ban_turn(match) != by:
            state["why"] = "It isn't your turn to ban."
            return None
        if auto and now_epoch() < match["Deadline"]:
            return None
        still_in = [entry["Id"] for entry in remaining_maps(stored, match)]
        if map_id not in still_in:
            state["why"] = "That map is already gone."
            return None

        match["Bans"].append({"Map": map_id, "By": by, "Auto": auto})
        left = remaining_maps(stored, match)
        if len(match["Bans"]) >= len(BAN_ORDER) or len(left) == 1:
            match.update({"State": "playing", "Map": left[0]["Id"],
                          "Deadline": None})
        else:
            match["Deadline"] = now_epoch() + BAN_SECONDS
        return stored

    status, saved = await update_tournament(record["Id"], transform)
    if state["why"]:
        return False, state["why"]
    if status != "ok" or saved is None:
        return False, "Couldn't save that ban — try again."

    match = saved["Matches"][match_id]
    if match["State"] == "playing":
        await hand_off(saved, match_id, match)
    else:
        await refresh_match_card(saved, match_id, match,
                                 ping=f"<@{ban_turn(match)}>, your ban.")
    return True, f"Banned **{pool_entry(saved, map_id)['Name']}**."

async def hand_off(record, match_id, match):
    """The veto is over: tell the game, and send the players in."""
    high = player_by_discord(record, match["High"]) or {}
    low = player_by_discord(record, match["Low"]) or {}
    status, _written = await update_tournament_entry(
        MATCH_KEY.format(id=match_id),
        lambda _stored: {
            "Tournament": record["Id"],
            "Players": [high.get("RobloxId"), low.get("RobloxId")],
            "Map": match["Map"],
            "BestOf": record["BestOf"],
        },
    )
    if status != "ok":
        print(f"tournament {record['Id']}: couldn't write the match record "
              f"for {match_id} ({status})")
    await refresh_match_card(
        record, match_id, match,
        ping=f"<@{match['High']}> <@{match['Low']}> — the map's locked in.",
    )

async def resolve_checkin(record, match_id, match):
    """Check-in ran out. One player in takes it; nobody in is for a host."""
    present = [who for who in (match["High"], match["Low"])
               if who in match.get("CheckedIn", [])]
    if len(present) == 2:
        await begin_veto(record, match_id)
        return
    if len(present) == 1:
        winner = present[0]
        loser = match["Low"] if winner == match["High"] else match["High"]
        ok, text = await finish_match(record, match_id, winner,
                                      {winner: 1, loser: 0}, "walkover")
        if not ok:
            await tell_host(record, f"Walkover for {match_label(record, match)}"
                                    f" failed — {text}")
        return

    if match.get("HostWarned"):
        return

    def transform(stored):
        current = stored["Matches"].get(match_id)
        if current is None:
            return None
        current["HostWarned"] = True
        return stored

    await update_tournament(record["Id"], transform)
    await tell_host(
        record,
        f"Nobody checked in for **{match_label(record, match)}**.\n"
        f"-# Decide it with `!tournament ff {match.get('Code')} <player>` or "
        f"`!tournament result {match.get('Code')} <score>`.",
    )

# Result_<id>'s Reason -> the match's How
GAME_RESULT_HOW = {
    "completed": "game",
    "no-show": "game-no-show",
    "disconnect": "game-disconnect",
}

async def fetch_game_result(match_id):
    """The result the game wrote for a match, or None. Always read fresh:
    the game writes it, so it's never in the tournament cache."""
    stored = await fetch_entry(RESULT_KEY.format(id=match_id),
                               datastore=TOURNAMENTS_DATASTORE)
    stored = decode_tournament_value(stored)
    return stored if isinstance(stored, dict) else None

async def collect_game_result(record, match_id, match, stored):
    """Report a result the game wrote (from fetch_game_result), if any."""
    if stored is None:
        return

    by_roblox = {str(player.get("RobloxId")): player["DiscordId"]
                 for player in record["Players"]}
    winner = by_roblox.get(str(stored.get("Winner")))
    if winner not in (match["High"], match["Low"]):
        print(f"tournament {record['Id']}: result for {match_id} names a "
              f"winner outside the match: {stored!r}")
        return

    scores = {}
    for roblox_id, value in (stored.get("Scores") or {}).items():
        discord_id = by_roblox.get(str(roblox_id))
        if discord_id and isinstance(value, (int, float)):
            scores[discord_id] = int(value)
    # The game says why it ended, so a no-show or a disconnect isn't
    # mistaken for a match that was played out.
    how = GAME_RESULT_HOW.get(stored.get("Reason"), "game")
    ok, text = await finish_match(record, match_id, winner, scores, how)
    if not ok:
        print(f"tournament {record['Id']}: game result for {match_id} "
              f"couldn't be reported: {text}")
        # Retrying every tick would spend the monthly Challonge quota on a
        # refusal that won't change by itself, so the host hears it once
        # and the match waits for them.
        def transform(stored_record):
            current = stored_record["Matches"].get(match_id)
            if current is None or current.get("ReportFailed"):
                return None
            current["ReportFailed"] = text
            return stored_record

        status, saved = await update_tournament(record["Id"], transform)
        if status == "ok" and saved is not None:
            mine = scores.get(winner, 0)
            theirs = max([v for k, v in scores.items() if k != winner] or [0])
            # A no-show or disconnect can come with no score; the result
            # command needs a winner on top.
            mine = max(mine, theirs + 1)
            high_first = (f"{mine}-{theirs}" if winner == match["High"]
                          else f"{theirs}-{mine}")
            await tell_host(
                record,
                f"The game says **{player_name(record, winner)}** won "
                f"{match_label(record, match)}, but it couldn't be reported "
                f"— {text}\n"
                f"-# Fix that, then enter it with `!tournament result "
                f"{match.get('Code')} {high_first}`.",
            )

# Challonge's free plan allows 500 API requests a month, so the bracket is
# never polled. A new match can only become ready when the bracket starts or
# when a result lands, and the bot reports every result itself -- so it asks
# Challonge at exactly those moments, plus once after each boot in case a
# restart fell between a report and the refresh after it. The match loop
# below keeps only the deadlines and the game's results, which cost nothing.
_refreshed_since_boot = set()

# --- The bracket card ---------------------------------------------------------
# The bracket drawn from the record: the seeding Challonge was given (seed
# order, so the tree is Challonge's own) and the results the bot reported.
# Up to 16 players it's one card; bigger brackets show their last rounds,
# with a button per 16-player section. A double-elimination bracket adds
# losers-bracket cards. The posted card is re-drawn every time the bot reads
# the bracket -- results it reports, ones entered on Challonge, the start --
# so it never costs a Challonge request of its own. Off until the image
# tournament cards go live; !testbracket previews it either way.
BRACKET_CARD_LIVE = True
BRACKET_FILENAME = "bracket"
BRACKET_BUTTON_PREFIX = "tbk:"
# Four rounds a section: 8, 4, 2 and 1 matches.
BRACKET_SECTION_ROUNDS = 4
BRACKET_COLUMN_MATCHES = 8
BRACKET_PAGE_COLUMNS = 4
_bracket_card_lock = asyncio.Lock()

def seeding_order(size):
    """Seeds in bracket order, top to bottom, for a power-of-two field:
    1 v size, then the rest so the top seeds meet as late as possible."""
    order = [1]
    while len(order) < size:
        total = len(order) * 2
        order = [seed for top in order for seed in (top, total + 1 - top)]
    return order

def bracket_match_scores(match):
    """{discord id: text for the score box} for a finished match: the
    numbers, or W and FF/– for one decided without being played out."""
    winner = match.get("Winner")
    if match.get("State") != "done" or not winner:
        return {}
    loser = match["Low"] if winner == match["High"] else match["High"]
    how = match.get("How")
    if how in MATCH_RESULT_HOW:
        return {winner: "W", loser: "FF" if how == "forfeit" else "–"}
    score = match.get("Score") or ""
    if re.fullmatch(r"\d+-\d+", score):
        won, lost = score.split("-")
        return {winner: won, loser: lost}
    return {winner: "W", loser: ""}

def bracket_match_fields(record, players, match):
    """render_bracket_card's match for two players (Discord IDs, None for
    not decided yet) and the record's match between them, if any."""
    done = bool(match and match.get("State") == "done" and match.get("Winner"))
    scores = bracket_match_scores(match) if match else {}
    slots = []
    for who in players:
        slots.append({
            "name": player_name(record, who) if who else "TBD",
            "score": scores.get(who, "") if who else "",
            "win": done and who is not None and match["Winner"] == who,
        })
    return {"a": slots[0], "b": slots[1]}

def winners_bracket(record):
    """The winners bracket as rounds of nodes, first round first. A node:
    players (two Discord IDs, None for undecided), match (the record's, or
    None), winner, and bye (a first-round slot with one player, who goes
    straight through)."""
    seeds = [entry.get("DiscordId") for entry in record.get("Seeded") or []
             if isinstance(entry, dict)]
    size = 2
    while size < len(seeds):
        size *= 2
    leaves = [seeds[seed - 1] if seed <= len(seeds) else None
              for seed in seeding_order(size)]
    rounds_count = size.bit_length() - 1
    by_pair = {}
    for match in (record.get("Matches") or {}).values():
        if (isinstance(match.get("Round"), int) and 0 < match["Round"] <= rounds_count
                and not match.get("ThirdPlace")):
            by_pair.setdefault(frozenset((match["High"], match["Low"])), []).append(match)

    rounds, pairs = [], [leaves[i:i + 2] for i in range(0, size, 2)]
    for number in range(1, rounds_count + 1):
        row = []
        for a, b in pairs:
            node = {"players": [a, b], "match": None, "winner": None,
                    "bye": number == 1 and (a is None) != (b is None)}
            if node["bye"]:
                node["winner"] = a or b
            elif a and b:
                found = by_pair.get(frozenset((a, b))) or []
                found.sort(key=lambda m: m.get("Round") != number)
                node["match"] = found[0] if found else None
                if node["match"] and node["match"].get("State") == "done":
                    node["winner"] = node["match"].get("Winner")
            row.append(node)
        rounds.append(row)
        pairs = [[row[i]["winner"], row[i + 1]["winner"]] for i in range(0, len(row) - 1, 2)]
    return rounds

def round_label(count, double=False):
    name = ({1: "Final", 2: "Semifinals", 4: "Quarterfinals"}.get(count)
            or f"Round of {2 * count}")
    return f"Winners {name.lower()}" if double else name

def bracket_column(record, nodes, label, tier):
    return {"label": label, "tier": tier,
            "matches": [None if node["bye"] else
                        bracket_match_fields(record, node["players"], node["match"])
                        for node in nodes]}

def sort_by_code(matches):
    # Challonge's letters run A..Z, then AA, AB...
    return sorted(matches, key=lambda m: (len(str(m.get("Code") or "")),
                                          str(m.get("Code") or "")))

def bracket_pages(record):
    """Every page of the bracket card, the posted one first: dicts with
    key, label (for its button), fields (render_bracket_card's, but
    `champion` as a Discord ID, None for TBD, or False for none)."""
    seeded = len(record.get("Seeded") or [])
    double = record.get("Format") == "double"
    rounds = winners_bracket(record)
    total = len(rounds)
    matches = list((record.get("Matches") or {}).values())
    date = (card_render.format_date(record["MatchesStart"])
            if record.get("MatchesStart") else "")
    base = f"Bracket · {seeded} players"

    # Double elimination ends in a grand final (and a reset) past the
    # winners bracket's last round.
    grand = sort_by_code([m for m in matches if isinstance(m.get("Round"), int)
                          and m["Round"] > total and not m.get("ThirdPlace")])
    third = next((m for m in matches if m.get("ThirdPlace")), None)
    champion = next((entry.get("DiscordId") for entry in record.get("Standings") or []
                     if entry.get("Rank") == 1 and entry.get("DiscordId")), None)
    if champion is None and not double and rounds and rounds[-1][0]["winner"]:
        champion = rounds[-1][0]["winner"]

    def tier(number):
        return total - number + (1 if double else 0)

    def finals_columns(first):
        columns = [bracket_column(record, rounds[n - 1], round_label(len(rounds[n - 1]), double),
                                  tier(n)) for n in range(first, total + 1)]
        for index, match in enumerate(grand):
            columns.append({"label": "Grand final" + (" reset" if index else ""), "tier": 0,
                            "matches": [bracket_match_fields(
                                record, [match["High"], match["Low"]], match)]})
        return columns

    third_place = None
    if not double and total >= 2:
        if third:
            players = [third["High"], third["Low"]]
        else:
            semis = rounds[-2]
            players = [next((p for p in node["players"] if p and node["winner"]
                             and p != node["winner"]), None) for node in semis[:2]]
        third_place = {"label": "3rd place", "tier": 1,
                       "match": bracket_match_fields(record, players, third)}

    first = 1 if total <= BRACKET_SECTION_ROUNDS else BRACKET_SECTION_ROUNDS
    pages = [{"key": "main", "label": "Bracket", "fields": dict(
        title=record["Name"], date=date,
        subtitle=base if first == 1 else f"{base} · last {total - first + 1} rounds",
        columns=finals_columns(first), champion=champion, third_place=third_place)}]

    if first > 1:
        sections = len(rounds[first - 1])
        for index in range(sections):
            columns = []
            for number in range(1, first + 1):
                per = len(rounds[number - 1]) // sections
                columns.append(bracket_column(
                    record, rounds[number - 1][index * per:(index + 1) * per],
                    round_label(len(rounds[number - 1]), double), tier(number)))
            pages.append({"key": f"s{index + 1}", "label": f"Section {index + 1}",
                          "fields": dict(title=record["Name"], date=date,
                                         subtitle=f"{base} · section {index + 1} of {sections}",
                                         columns=columns, champion=False)})

    if double:
        losers = {}
        for match in matches:
            if isinstance(match.get("Round"), int) and match["Round"] < 0:
                losers.setdefault(-match["Round"], []).append(match)
        columns = []
        for number in sorted(losers):
            found = sort_by_code(losers[number])
            chunks = [found[i:i + BRACKET_COLUMN_MATCHES]
                      for i in range(0, len(found), BRACKET_COLUMN_MATCHES)]
            for part, chunk in enumerate(chunks):
                columns.append({
                    "label": f"Losers round {number}"
                             + (f" ({part + 1}/{len(chunks)})" if len(chunks) > 1 else ""),
                    "tier": 3,
                    "matches": [bracket_match_fields(record, [m["High"], m["Low"]], m)
                                for m in chunk]})
        groups = [columns[i:i + BRACKET_PAGE_COLUMNS]
                  for i in range(0, len(columns), BRACKET_PAGE_COLUMNS)]
        for index, group in enumerate(groups):
            label = "Losers" + (f" {index + 1}" if len(groups) > 1 else "")
            pages.append({"key": f"l{index + 1}", "label": label, "fields": dict(
                title=record["Name"], date=date, connected=False, champion=False,
                subtitle=("Losers bracket · matches as they open"
                          + (f" · {index + 1} of {len(groups)}" if len(groups) > 1 else "")),
                columns=group)})
    return pages

async def render_bracket_page(record, page, *, effect_name=None):
    """A page's picture as (image bytes, filename). Once there's a
    champion, their avatar is fetched and their name plays their equipped
    username effect -- a WebP then, else a PNG; effect_name forces one (or
    "none" none), for previews."""
    fields = dict(page["fields"])
    champion = fields.get("champion")
    if champion not in (None, False):
        player = player_by_discord(record, champion) or {}
        roblox_id = normalize_user_id(player.get("RobloxId"))
        avatar_png, equipped = (await asyncio.gather(
            fetch_avatar_png(roblox_id), fetch_equipped_username_effect(roblox_id))
            if roblox_id else (None, None))
        fields["champion"] = {
            "name": player_name(record, champion), "avatar_png": avatar_png,
            "effect": username_effects.resolve_effect(effect_name or equipped),
        }
    image, extension = await asyncio.to_thread(card_render.render_bracket_card, **fields)
    return image, f"{BRACKET_FILENAME}.{extension}"

def bracket_card_view(record, pages, filename, *, on_section=None):
    """The posted bracket: the first page's picture, a button per other
    page and the Challonge link. The buttons carry `tbk:` IDs the
    bracket_card_buttons listener answers, unless `on_section` (a
    coroutine taking the interaction and the page) answers them, as the
    preview's do."""
    view = discord.ui.LayoutView(timeout=None) if on_section is None else CardView()
    container = discord.ui.Container(accent_colour=TOURNAMENT_COLOR)
    gallery = discord.ui.MediaGallery()
    gallery.add_item(media=f"attachment://{filename}",
                     description=f"{record['Name']} bracket")
    container.add_item(gallery)
    buttons = []
    for page in pages[1:]:
        button = discord.ui.Button(
            label=page["label"], style=discord.ButtonStyle.secondary,
            custom_id=(f"{BRACKET_BUTTON_PREFIX}{record['Id']}:{page['key']}"
                       if on_section is None else
                       f"testbracket:{secrets.token_hex(4)}:{page['key']}"))
        if on_section is not None:
            button.callback = functools.partial(on_section, page=page)
        buttons.append(button)
    url = (record.get("Challonge") or {}).get("Url")
    if url:
        buttons.append(discord.ui.Button(label="Challonge", style=discord.ButtonStyle.link,
                                         url=url, emoji="🔗"))
    for start in range(0, len(buttons), 5):
        row = discord.ui.ActionRow()
        for button in buttons[start:start + 5]:
            row.add_item(button)
        container.add_item(row)
    view.add_item(container)
    return view

def bracket_page_view(record, page, filename):
    """One page on its own, for a section button's private answer."""
    view = discord.ui.LayoutView(timeout=None)
    gallery = discord.ui.MediaGallery()
    gallery.add_item(media=f"attachment://{filename}",
                     description=f"{record['Name']} — {page['label']}")
    view.add_item(gallery)
    return view

async def update_bracket_card(record):
    """Post the bracket card, or redraw the one already posted. Called each
    time the bot has read the bracket, so it follows every result."""
    if not BRACKET_CARD_LIVE or card_render is None or not record.get("Seeded"):
        return
    if record.get("Phase") not in ("live", "done"):
        return
    async with _bracket_card_lock:
        record = await read_tournament(record["Id"]) or record
        try:
            pages = bracket_pages(record)
            image, filename = await render_bracket_page(record, pages[0])
        except Exception:
            print(f"tournament {record['Id']}: bracket card render failed:")
            traceback.print_exc()
            return
        view = bracket_card_view(record, pages, filename)
        file = discord.File(io.BytesIO(image), filename=filename)
        posted = record.get("BracketCard") or {}
        channel = (bot.get_channel(int(posted["ChannelId"])) if posted.get("ChannelId")
                   else None)
        if channel is not None and posted.get("MessageId"):
            try:
                await channel.get_partial_message(int(posted["MessageId"])).edit(
                    view=view, attachments=[file])
                return
            except discord.NotFound:
                pass  # Deleted: post a new one.
            except discord.HTTPException as error:
                print(f"tournament {record['Id']}: couldn't redraw the bracket card "
                      f"({error})")
                return
        channel = tournament_destination(record, "info")
        if channel is None:
            return
        try:
            message = await channel.send(view=view, files=[file], allowed_mentions=SILENT)
        except discord.HTTPException as error:
            print(f"tournament {record['Id']}: couldn't post the bracket card ({error})")
            return

        def transform(stored):
            stored["BracketCard"] = {"ChannelId": str(channel.id),
                                     "MessageId": str(message.id)}
            return stored

        await update_tournament(record["Id"], transform)

@bot.listen("on_interaction")
async def bracket_card_buttons(interaction):
    """A section button on the posted bracket: that page, just for them."""
    if interaction.type is not discord.InteractionType.component:
        return
    custom_id = (interaction.data or {}).get("custom_id") or ""
    if not custom_id.startswith(BRACKET_BUTTON_PREFIX):
        return
    parts = custom_id[len(BRACKET_BUTTON_PREFIX):].split(":")
    await interaction.response.defer(ephemeral=True, thinking=True)
    record = await read_tournament(parts[0]) if len(parts) == 2 else None
    page = None
    if record is not None and card_render is not None:
        page = next((p for p in bracket_pages(record) if p["key"] == parts[1]), None)
    if page is None:
        await interaction.followup.send("That part of the bracket is gone.", ephemeral=True)
        return
    image, filename = await render_bracket_page(record, page)
    await interaction.followup.send(
        view=bracket_page_view(record, page, filename), ephemeral=True,
        files=[discord.File(io.BytesIO(image), filename=filename)])

def fake_bracket_tournament(size, form, progress):
    """A made-up live bracket for !testbracket: `size` players seeded in
    order, every round before `progress` played (Bo3, the better seed
    usually winning), and in double elimination a few losers rounds."""
    rng = random.Random(size * 31 + progress)
    names = ["RazzMaster", "SpeedyPanda", "xXLavaJumperXx", "CloudHopper", "Pixelated_Pete",
             "Noob123", "TurboTom", "Zigzag", "bliind_hunter", "Agent_Noob0o1",
             "genericplayer89", "rockbennettw", "ZoGung", "kangbyungjin", "tfdugef", "p_droXD"]
    players = [{"DiscordId": str(i), "RobloxId": None,
                "Name": names[(i - 1) % len(names)] + ("" if i <= len(names) else str(i))}
               for i in range(1, size + 1)]
    record = {"Id": 0, "Name": "Sample Cup", "Format": form, "BestOf": 3, "Phase": "live",
              "MatchesStart": now_epoch(), "Players": players,
              "Seeded": [{"DiscordId": p["DiscordId"]} for p in players],
              "Matches": {}, "Challonge": {"Url": "https://challonge.com/"}}
    codes = iter(f"{a}{b}".strip() for a in " ABCDEFGHIJ" for b in "ABCDEFGHIJKLMNOPQRSTUVWXYZ")

    def play(high, low, number):
        better, worse = sorted((high, low), key=int)
        winner = better if rng.random() < 0.7 else worse
        loser = low if winner == high else high
        code = next(codes)
        record["Matches"][code] = {
            "Id": code, "Code": code, "Round": number, "High": high, "Low": low,
            "State": "done", "Winner": winner, "How": "game",
            "Score": f"2-{rng.randint(0, 1)}"}
        return loser

    dropped = []
    for number in range(1, progress + 1):
        rounds = winners_bracket(record)
        if number > len(rounds):
            break
        losers = [play(*node["players"], number) for node in rounds[number - 1]
                  if not node["bye"] and all(node["players"])]
        dropped.append(losers)
    if form == "double" and dropped:
        # Losers round 1 pairs the first round's losers; later ones meet
        # whoever drops from the round after.
        alive, number = dropped[0], 1
        for later in dropped[1:] + [[]]:
            pairs = [alive[i:i + 2] for i in range(0, len(alive) - 1, 2)]
            alive = [w for w in (alive[-1:] if len(alive) % 2 else [])]
            for high, low in pairs:
                loser = play(high, low, -number)
                alive.append(high if loser == low else low)
            alive += later
            number += 1
            if len(alive) < 2:
                break
    return record

@bot.command(name="testbracket", hidden=True)
@commands.is_owner()
async def test_bracket_card(ctx, reference: str = None, form: str = "single",
                            progress: int = 1, effect: str = None):
    """Owner-only preview of the bracket card, here, pinging nobody.
    `!testbracket [tournament id]` draws that tournament's bracket from its
    record (no Challonge request); `!testbracket <players 4-64> [single|double]
    [rounds played] [effect|none]` a made-up one, the effect played on the
    champion's name once there is one. Its section buttons answer here."""
    if card_render is None:
        await ctx.send("Image cards need Pillow — run `!restart` to install it.")
        return
    if effect and effect.lower() != "none" and username_effects.resolve_effect(effect) is None:
        await ctx.send(f"No preset called `{effect}` — `!testprofile me list` shows them.")
        return
    async with ctx.typing():
        if reference is None or reference.isdigit() and 2 <= int(reference) <= 64:
            size = int(reference or 8)
            if form not in CHALLONGE_FORMATS:
                await ctx.send("The format is `single` or `double`.")
                return
            record = fake_bracket_tournament(size, form, max(0, progress))
        else:
            record = await read_tournament(reference)
            if record is None:
                await ctx.send(f"No tournament `{reference}`.")
                return
            if not record.get("Seeded"):
                await ctx.send(f"**{record['Name']}** has no bracket yet.")
                return
        pages = bracket_pages(record)
        image, filename = await render_bracket_page(record, pages[0], effect_name=effect)

    async def show_section(interaction, page):
        await interaction.response.defer(ephemeral=True, thinking=True)
        section, section_file = await render_bracket_page(record, page, effect_name=effect)
        await interaction.followup.send(
            view=bracket_page_view(record, page, section_file), ephemeral=True,
            files=[discord.File(io.BytesIO(section), filename=section_file)])

    view = bracket_card_view(record, pages, filename, on_section=show_section)
    view.message = await ctx.send(
        view=view, files=[discord.File(io.BytesIO(image), filename=filename)],
        allowed_mentions=SILENT)

async def refresh_bracket(record):
    """Read the bracket once and act on it. Returns (ok, reason).

    Opens every match that just became ready, follows any result entered on
    Challonge's own site, and finalizes the bracket once nothing is left to
    play. One request, plus two more on the call that ends the tournament.
    """
    ok, found = await challonge_matches(record)
    if not ok:
        print(f"tournament {record['Id']}: couldn't read matches ({found})")
        return False, found

    record = await follow_bracket_edits(record, found)
    for match in found:
        if (match["State"] == "open" and match["Participants"]
                and match["Id"] not in record["Matches"]):
            await open_match(record, match)

    record = await read_tournament(record["Id"]) or record
    by_id = {match["Id"]: match for match in found}
    by_participant = {str(player.get("ChallongeId")): player["DiscordId"]
                      for player in record["Players"]
                      if player.get("ChallongeId")}
    for match_id, match in list(record["Matches"].items()):
        upstream = by_id.get(match_id)
        if (match.get("State") != "done" and upstream
                and upstream["State"] == "complete"):
            await finish_match(record, match_id,
                               by_participant.get(upstream.get("Winner")),
                               {}, "challonge")

    record = await read_tournament(record["Id"]) or record
    sync_match_threads(record)

    # Nothing open and something played means nothing is left to play: a
    # match still pending would have both players, and so be open, if it
    # could be. Challonge won't close the bracket on its own -- it has to be
    # finalized before final ranks exist.
    if (found and not any(m["State"] == "open" for m in found)
            and any(m["State"] == "complete" for m in found)):
        await finalize_bracket(record)
    # Every read of the bracket redraws the posted card, so it follows each
    # result without a request of its own.
    await update_bracket_card(record)
    return True, None

async def follow_bracket_edits(record, found):
    """Bring the bot's matches in line with a bracket the host changed on
    Challonge's site. Returns the record as saved.

    A match reset there (reopened, or emptied because one before it was) is
    forgotten, and its thread closed: once Challonge has both players again
    it opens fresh, with whoever is in it now. A finished match whose winner
    was changed there takes the new winner.
    """
    by_id = {match["Id"]: match for match in found}
    by_participant = {str(player.get("ChallongeId")): player["DiscordId"]
                      for player in record["Players"]
                      if player.get("ChallongeId")}

    forget, rewin = [], {}
    for match_id, match in record["Matches"].items():
        upstream = by_id.get(match_id)
        if upstream is None:
            continue
        players = {by_participant.get(pid)
                   for pid in upstream["Participants"] or []}
        if upstream["State"] == "complete":
            winner = by_participant.get(upstream.get("Winner"))
            if (match.get("State") == "done" and winner
                    and winner != match.get("Winner")):
                rewin[match_id] = winner
        elif (match.get("State") == "done"
              or players != {match["High"], match["Low"]}):
            forget.append(match_id)

    if not forget and not rewin:
        return record

    def transform(stored):
        for match_id in forget:
            stored["Matches"].pop(match_id, None)
        for match_id, winner in rewin.items():
            current = stored["Matches"].get(match_id)
            if current is not None:
                current.update({"Winner": winner, "Score": None,
                                "How": "challonge"})
        return stored

    status, saved = await update_tournament(record["Id"], transform)
    if status != "ok" or saved is None:
        print(f"tournament {record['Id']}: couldn't follow bracket edits "
              f"({status})")
        return record

    for match_id in forget:
        match = record["Matches"][match_id]
        print(f"tournament {record['Id']}: {match_id} was reset on "
              f"Challonge, dropping it")
        _match_threads.pop(int(match.get("ThreadId") or 0), None)
        thread = await match_thread(record, match)
        if thread is not None:
            try:
                await thread.send("The bracket was changed on Challonge, so "
                                  "this match is off. If it's still on, it "
                                  "opens again in a new thread.")
                await thread.edit(locked=True, archived=True)
            except discord.HTTPException:
                pass
    return saved

async def challonge_finalized(record):
    """True when Challonge has the bracket finalized ("complete")."""
    ok, data = await challonge_request(
        f"application/tournaments/{record['Challonge']['Id']}"
    )
    return bool(ok and challonge_attributes((data or {}).get("data"))
                .get("state") == "complete")

async def finalize_bracket(record):
    """Close the bracket on Challonge, then crown the winner."""
    if record["Phase"] != "live":
        return
    ok, reason = await challonge_request(
        f"application/tournaments/{record['Challonge']['Id']}/change_state",
        method="PUT",
        payload={"data": {"type": "TournamentState",
                          "attributes": {"state": "finalize"}}},
    )
    if not ok:
        # A bracket whose final was reopened can still be finalized on
        # Challonge, which refuses to do it twice; that's done, not stuck.
        ok = await challonge_finalized(record)
    if not ok:
        await tell_host(
            record,
            f"Every match in **{record['Name']}** is done, but Challonge "
            f"wouldn't finalize the bracket — {reason}\n"
            f"-# Finalize it on Challonge, then run `!tournament sync`.",
        )
        return
    await crown_champion(record)

async def advance_matches(record):
    """Deadlines and the game's results. Never calls Challonge."""
    if record["Id"] not in _refreshed_since_boot:
        _refreshed_since_boot.add(record["Id"])
        await refresh_bracket(record)
        record = await read_tournament(record["Id"]) or record

    # Every playing match's result is read at once: one round trip for the
    # whole tick, however many matches are being played.
    playing = [match_id for match_id, match in record["Matches"].items()
               if match.get("State") == "playing"
               and not match.get("ReportFailed")]
    results = dict(zip(playing, await asyncio.gather(
        *(fetch_game_result(match_id) for match_id in playing))))

    now = now_epoch()
    for match_id, match in list(record["Matches"].items()):
        state = match.get("State")
        if state == "checkin" and now >= (match.get("Deadline") or now):
            await resolve_checkin(record, match_id, match)
        elif state == "veto" and now >= (match.get("Deadline") or now):
            left = remaining_maps(record, match)
            if left:
                await apply_ban(record, match_id,
                                secrets.choice(left)["Id"], ban_turn(match),
                                auto=True)
        elif state == "playing":
            await collect_game_result(record, match_id, match,
                                      results.get(match_id))

    sync_match_threads(await read_tournament(record["Id"]) or record)

async def tournament_sync(ctx):
    """!tournament sync -- read the bracket now, for edits made on Challonge."""
    record = await active_tournament()
    if record is None or record["Phase"] != "live":
        await ctx.send(view=simple_card("No bracket is live.",
                                        colour=discord.Color.greyple()))
        return
    async with ctx.typing():
        ok, reason = await refresh_bracket(record)
    await ctx.send(view=simple_card(
        "🔄 Read the bracket from Challonge and caught up."
        if ok else f"Couldn't read the bracket — {reason}",
        colour=TOURNAMENT_COLOR if ok else discord.Color.red(),
    ))

async def run_match_deadlines():
    try:
        index = await read_tournament_index()
    except Exception:
        traceback.print_exc()
        return
    for entry in index:
        if not isinstance(entry, dict) or entry.get("Phase") != "live":
            continue
        try:
            record = await read_tournament(entry["Id"])
            if record is not None and record.get("Challonge"):
                await advance_matches(record)
        except Exception:
            print(f"Match tick failed for {entry.get('Id')}:")
            traceback.print_exc()

@tasks.loop(seconds=MATCH_TICK_SECONDS)
async def match_tick():
    for universe in tournament_universes():
        token = _active_universe.set(universe)
        try:
            await run_match_deadlines()
        except Exception:
            print(f"Match tick failed on universe {universe}:")
            traceback.print_exc()
        finally:
            _active_universe.reset(token)

@match_tick.before_loop
async def before_match_tick():
    await bot.wait_until_ready()

# --- Buttons ---------------------------------------------------------------

@bot.listen("on_interaction")
async def tournament_match_buttons(interaction):
    """Check-in and veto clicks, routed by custom_id."""
    if interaction.type is not discord.InteractionType.component:
        return
    custom_id = (interaction.data or {}).get("custom_id") or ""
    if not custom_id.startswith(MATCH_BUTTON_PREFIX):
        return

    parts = custom_id.split(":")
    await interaction.response.defer(ephemeral=True, thinking=True)
    if len(parts) < 3:
        return

    action, match_id = parts[1], parts[2]
    record = await bound_tournament(match_id=match_id,
                                    channel_id=interaction.channel_id)
    if record is None or record["Phase"] != "live":
        await interaction.followup.send("That match is over.", ephemeral=True)
        return

    match = record["Matches"].get(match_id)
    who = str(interaction.user.id)
    if match is None:
        await interaction.followup.send("That match is over.", ephemeral=True)
        return
    if who not in (match["High"], match["Low"]):
        await interaction.followup.send(
            "Only the two players in this match can use these.",
            ephemeral=True)
        return

    if action == "checkin":
        state = {"why": None, "both": False}

        def transform(stored):
            current = stored["Matches"].get(match_id)
            if current is None or current.get("State") != "checkin":
                state["why"] = "Check-in is closed."
                return None
            if who in current["CheckedIn"]:
                state["why"] = "You're already checked in."
                return None
            current["CheckedIn"].append(who)
            state["both"] = len(current["CheckedIn"]) >= 2
            return stored

        status, saved = await update_tournament(record["Id"], transform)
        if state["why"]:
            await interaction.followup.send(state["why"], ephemeral=True)
            return
        if status != "ok" or saved is None:
            await interaction.followup.send("Couldn't check you in — try "
                                            "again.", ephemeral=True)
            return
        await interaction.followup.send("✋ Checked in.", ephemeral=True)
        if state["both"]:
            await begin_veto(saved, match_id)
        else:
            await refresh_match_card(saved, match_id,
                                     saved["Matches"][match_id])
        return

    if action == "ban" and len(parts) >= 4:
        try:
            map_id = int(parts[3])
        except ValueError:
            return
        ok, text = await apply_ban(record, match_id, map_id, who)
        await interaction.followup.send(text, ephemeral=True)

# --- Host overrides --------------------------------------------------------

def resolve_match_player(record, match, text):
    """One of the two players, by mention, Discord ID or Roblox name."""
    cleaned = str(text).strip().strip("<@!>")
    for discord_id in (match["High"], match["Low"]):
        if cleaned == discord_id:
            return discord_id
        if player_name(record, discord_id).lower() == cleaned.lower():
            return discord_id
    return None

async def tournament_result(ctx, tokens):
    """!tournament result <match> <a>-<b>, scores in the order the match is
    shown (higher seed first, as in the thread title)."""
    record = await active_tournament()
    if record is None or record["Phase"] != "live":
        await ctx.send(view=simple_card("No bracket is live.",
                                        colour=discord.Color.greyple()))
        return
    if len(tokens) != 2 or not re.fullmatch(r"\d+-\d+", tokens[1]):
        await ctx.send(view=simple_card(
            "**`!tournament result <match> <a>-<b>`**\n"
            "-# Scores go in the order the match is shown — the thread title, "
            "higher seed first. `!tournament result A 2-1`",
            colour=discord.Color.red()))
        return

    match_id, match = find_match(record, tokens[0])
    if match is None:
        await ctx.send(view=simple_card(f"No match `{tokens[0]}`.",
                                        colour=discord.Color.red()))
        return
    first, second = (int(part) for part in tokens[1].split("-"))
    if first == second:
        await ctx.send(view=simple_card(
            "An elimination match can't end level.",
            colour=discord.Color.red()))
        return

    winner = match["High"] if first > second else match["Low"]
    scores = {match["High"]: first, match["Low"]: second}
    async with ctx.typing():
        ok, text = await finish_match(record, match_id, winner, scores, "host")
    await ctx.send(view=simple_card(
        text, colour=TOURNAMENT_COLOR if ok else discord.Color.red()))

async def tournament_forfeit(ctx, tokens):
    """!tournament ff <match> <player> -- that player forfeits."""
    record = await active_tournament()
    if record is None or record["Phase"] != "live":
        await ctx.send(view=simple_card("No bracket is live.",
                                        colour=discord.Color.greyple()))
        return
    if len(tokens) != 2:
        await ctx.send(view=simple_card(
            "**`!tournament ff <match> <player who forfeits>`**",
            colour=discord.Color.red()))
        return

    match_id, match = find_match(record, tokens[0])
    if match is None:
        await ctx.send(view=simple_card(f"No match `{tokens[0]}`.",
                                        colour=discord.Color.red()))
        return
    quitter = resolve_match_player(record, match, tokens[1])
    if quitter is None:
        await ctx.send(view=simple_card(
            f"`{tokens[1]}` isn't in {match_label(record, match)}.",
            colour=discord.Color.red()))
        return

    winner = match["Low"] if quitter == match["High"] else match["High"]
    async with ctx.typing():
        ok, text = await finish_match(record, match_id, winner,
                                      {winner: 1, quitter: 0}, "forfeit")
    await ctx.send(view=simple_card(
        text, colour=TOURNAMENT_COLOR if ok else discord.Color.red()))

async def tournament_reopen(ctx, tokens):
    """!tournament reopen <match> -- undo a finished match and replay it.

    With nothing running, it reaches back into the last finished tournament,
    so a final that was decided wrongly can be replayed.
    """
    record = await active_tournament()
    if record is None:
        for entry in reversed(await read_tournament_index()):
            if isinstance(entry, dict) and entry.get("Phase") == "done":
                record = await read_tournament(entry["Id"])
                break
    if record is None or record["Phase"] not in ("live", "done"):
        await ctx.send(view=simple_card("No bracket is live.",
                                        colour=discord.Color.greyple()))
        return
    if len(tokens) != 1:
        await ctx.send(view=simple_card("**`!tournament reopen <match>`**",
                                        colour=discord.Color.red()))
        return

    match_id, match = find_match(record, tokens[0])
    if match is None:
        await ctx.send(view=simple_card(f"No match `{tokens[0]}`.",
                                        colour=discord.Color.red()))
        return
    async with ctx.typing():
        ok, text = await reopen_match(record, match_id, match)
    await ctx.send(view=simple_card(
        text, colour=TOURNAMENT_COLOR if ok else discord.Color.red()))

async def reopen_match(record, match_id, match):
    """Put a finished match back to check-in. Returns (ok, message)."""
    if match.get("State") != "done":
        return False, f"{match_label(record, match)} isn't finished."
    if match.get("How") in GAME_RESULT_HOW.values():
        # The game's Result_<id> would close it again on the first tick.
        return False, (f"{match_label(record, match)} was played in game, so "
                       f"it can't be reopened.")
    # Challonge resets the next round along with it; a result there can't
    # be pulled back without the host redoing it by hand. Both players move
    # on from a match: the winner up, and in double elimination the loser
    # into the losers bracket.
    pair = {match["High"], match["Low"]}
    later = [other for other in record["Matches"].values()
             if other is not match and other.get("State") == "done"
             and (other.get("FinishedAt") or 0) >= (match.get("FinishedAt") or 0)
             and pair & {other["High"], other["Low"]}]
    if later:
        who = (pair & {later[0]["High"], later[0]["Low"]}).pop()
        return False, (f"**{player_name(record, who)}** has "
                       f"already finished {match_label(record, later[0])}. "
                       f"Undo that one first.")

    ok, found = await challonge_matches(record)
    if not ok:
        return False, f"Couldn't read the bracket — {found}"
    upstream = {entry["Id"]: entry for entry in found}

    # The API's reopen leaves the players in the matches they moved on to,
    # so they'd play on while this one is replayed. Challonge's own Reopen
    # button resets those; with them reset this check passes.
    moved = {str(player.get("ChallongeId")): player
             for player in record["Players"]
             if player["DiscordId"] in pair and player.get("ChallongeId")}
    placed = [entry for entry in found
              if entry["Id"] != match_id and entry["State"] != "complete"
              and moved.keys() & set(entry["Entrants"])]
    if placed:
        mover = moved[(moved.keys() & set(placed[0]["Entrants"])).pop()]
        return False, (
            f"**{mover['Name']}** is already in match "
            f"{placed[0].get('Code') or placed[0]['Id']}, and Challonge's API "
            f"won't take them back out.\n"
            f"-# Reopen {match.get('Code') or match_id} on "
            f"{record['Challonge']['Url']} (it resets the next match), then "
            f"run this again."
        )

    if (upstream.get(match_id) or {}).get("State") == "complete":
        ok, reason = await challonge_request(
            f"application/tournaments/{record['Challonge']['Id']}"
            f"/matches/{match_id}/change_state",
            method="PUT",
            payload={"data": {"type": "MatchState",
                              "attributes": {"state": "reopen"}}},
        )
        if not ok:
            return False, (f"Challonge wouldn't reopen it — {reason}\n"
                           f"-# Reopen it on Challonge, then run this again.")
        ok, found = await challonge_matches(record)
        if not ok:
            return False, f"Reopened on Challonge, but couldn't re-read it — {found}"
        upstream = {entry["Id"]: entry for entry in found}

    # Any match either player had moved on to is no longer ready on
    # Challonge.
    stale = [other_id for other_id, other in record["Matches"].items()
             if other_id != match_id and other.get("State") != "done"
             and pair & {other["High"], other["Low"]}
             and (upstream.get(other_id) or {}).get("State") != "open"]

    def transform(stored):
        current = stored["Matches"].get(match_id)
        if current is None or current.get("State") != "done":
            return None
        for key in ("Winner", "Score", "How", "FinishedAt", "HostWarned"):
            current.pop(key, None)
        current.update({
            "State": "checkin", "CheckedIn": [], "Bans": [], "Map": None,
            "Deadline": now_epoch() + stored["MatchCheckinMinutes"] * 60,
        })
        for other_id in stale:
            stored["Matches"].pop(other_id, None)
        # A finished tournament goes back to live; the bracket finalizes and
        # crowns again once the replay is in.
        stored["Phase"] = "live"
        for key in ("Winner", "Standings", "FieldSize"):
            stored.pop(key, None)
        return stored

    status, saved = await update_tournament(record["Id"], transform)
    if status != "ok" or saved is None:
        return False, (f"Reopened on Challonge, but the bot couldn't save it "
                       f"({status}). Run this again.")

    for other_id in stale:
        other = record["Matches"][other_id]
        _match_threads.pop(int(other.get("ThreadId") or 0), None)
        thread = await match_thread(record, other)
        if thread is not None:
            try:
                await thread.send(f"{match_label(record, match)} is being "
                                  f"replayed, so this match is off for now.")
                await thread.edit(locked=True, archived=True)
            except discord.HTTPException:
                pass

    champion = (record.get("Winner") or {}).get("DiscordId")
    if record["Phase"] == "done" and champion:
        guild, role = await members_with_role(record, "WinnerRoleId")
        member = guild.get_member(int(champion)) if guild is not None else None
        if member is not None:
            # The shared role stays if another tournament earned it too.
            shared = (None if await won_another_tournament(record, champion)
                      else manageable_role(guild, int(CHAMPION_ROLE_ID)))
            roles = [item for item in (role, shared) if item is not None]
            try:
                await member.remove_roles(*roles, reason="Final reopened")
            except discord.HTTPException:
                pass

    reopened = saved["Matches"][match_id]
    thread = await match_thread(saved, reopened)
    if thread is not None:
        try:
            await thread.edit(archived=False, locked=False)
        except discord.HTTPException:
            pass
    sync_match_threads(saved)
    await refresh_match_card(
        saved, match_id, reopened,
        ping=(f"<@{reopened['High']}> <@{reopened['Low']}>, this match is "
              f"back on — check in by {when(reopened['Deadline'], 'R')}."),
    )
    return True, (f"{match_label(saved, reopened)} is reopened. Check-in "
                  f"closes {when(reopened['Deadline'], 'R')}.")

# --- /match ----------------------------------------------------------------

@bot.hybrid_command(name="match", description="What you need to do in the "
                                               "tournament right now")
async def match_command(ctx):
    ephemeral = ctx.interaction is not None
    await ctx.defer(ephemeral=ephemeral)
    who = str(ctx.author.id)

    async def reply(text, heading="⚔️ Your match"):
        await ctx.send(view=simple_card(text, heading=heading,
                                        colour=TOURNAMENT_COLOR),
                       ephemeral=ephemeral)

    record = await bound_tournament(channel_id=ctx.channel.id)
    if record is None:
        await reply("No tournament is running right now.")
        return

    registered = player_by_discord(record, who) is not None
    phase = record["Phase"]
    if phase in ("draft", "registration"):
        if registered:
            await reply(f"You're registered for **{record['Name']}**. "
                        f"Check-in opens {when(checkin_opens_at(record), 'R')}.")
        else:
            await reply(f"You aren't registered for **{record['Name']}**."
                        + (" Registration is open." if phase == "registration"
                           else ""))
        return
    if phase == "checkin":
        if not registered:
            await reply(f"You aren't in **{record['Name']}**.")
        elif who in record["CheckedIn"]:
            await reply(f"You're checked in. The bracket is built "
                        f"{when(record['MatchesStart'], 'R')}.")
        else:
            await reply(f"**Check in now** — it closes "
                        f"{when(record['MatchesStart'], 'R')}.")
        return

    if not registered or who not in record["CheckedIn"]:
        await reply(f"You aren't in the **{record['Name']}** bracket.")
        return

    match_id, match = match_of_player(record, who)
    if match is None:
        lost = any(m.get("State") == "done" and m.get("Winner") != who
                   and who in (m["High"], m["Low"])
                   for m in record["Matches"].values())
        if awaits_third_place(record, who):
            await reply("You're playing for **third place** — you'll be "
                        "pinged in its thread once the other semifinal is "
                        "done.")
        elif lost and (record["Format"] == "single"
                       or losses(record, who) >= 2):
            await reply("You're out of this one. 🫡")
        else:
            await reply("No match right now — you're waiting on your next "
                        "opponent. You'll be pinged in its thread when "
                        "it's ready.")
        return

    opponent = match["Low"] if who == match["High"] else match["High"]
    thread = f"<#{match['ThreadId']}>" if match.get("ThreadId") else ""
    state = match.get("State")
    if state == "checkin":
        step = ("You're checked in — waiting on your opponent."
                if who in match.get("CheckedIn", []) else
                f"**Check in** by {when(match['Deadline'], 'R')}.")
    elif state == "veto":
        step = ("**Your ban** — " if ban_turn(match) == who else
                "Waiting on your opponent's ban — ") + \
               when(match["Deadline"], "R")
    else:
        step = (f"Play **{pool_entry(record, match['Map'])['Name']}** — "
                f"best of {record['BestOf']}.")
    await reply(f"**{match_label(record, match)}**\n"
                f"vs **{player_name(record, opponent)}**\n\n{step}\n{thread}")

# --- Editing a tournament after it exists ----------------------------------
# One field per call, because a time is one token or two ("+2h" against
# "03/10/2026 20:00") and flag parsing can't tell where the value ends.
# Each field says which phases still accept it: a cap means nothing once
# registration has closed, and times mean nothing once matches have started.
TOURNAMENT_EDITABLE = {
    "name": ("draft", "registration", "checkin", "live"),
    "register": ("draft", "registration"),
    "matches": ("draft", "registration", "checkin"),
    "checkin": ("draft", "registration"),
    "match-checkin": ("draft", "registration", "checkin", "live"),
    "cap": ("draft", "registration"),
    "min": ("draft", "registration", "checkin"),
    "bo": ("draft", "registration", "checkin"),
    "format": ("draft", "registration"),
    "private": ("draft", "registration", "checkin", "live"),
    "public": ("draft", "registration", "checkin", "live"),
}
TOURNAMENT_EDIT_USAGE = (
    "**`!tournament edit <field> <value>`**\n"
    "-# `name` · `register` · `matches` · `checkin` · `match-checkin` · "
    "`cap` · `min` · `bo` · `format` · `private` · `public`\n"
    "-# `!tournament edit matches 03/10/2026 20:00` · "
    "`!tournament edit cap 32` · `!tournament edit private`"
)

async def challonge_update_tournament(record, attributes):
    """Push renamed/reshaped details to the bracket. One request."""
    return await challonge_request(
        f"application/tournaments/{record['Challonge']['Id']}",
        method="PUT",
        payload={"data": {"type": "tournament", "attributes": attributes}},
    )

async def rename_tournament_space(record, name):
    """Best effort: the category and the two roles follow the new name."""
    guild = tournament_guild(record)
    if guild is None:
        return
    short = name[:TOURNAMENT_NAME_IN_ROLE]
    for field, new_name in (("CategoryId", name),
                            ("PlayerRoleId", f"{short} Player"),
                            ("WinnerRoleId", f"{short} Champion")):
        target = space_object(record, guild, field)
        if target is None:
            continue
        try:
            await target.edit(name=new_name)
        except discord.HTTPException:
            continue

async def tournament_edit(ctx, tokens):
    record = await active_tournament()
    if record is None:
        await ctx.send(view=simple_card("No tournament is running.",
                                        colour=discord.Color.greyple()))
        return
    if not tokens:
        await ctx.send(view=simple_card(TOURNAMENT_EDIT_USAGE,
                                        heading="✏️ Edit"))
        return

    field = tokens[0].strip().lower().lstrip("-")
    value = " ".join(tokens[1:]).strip()
    allowed = TOURNAMENT_EDITABLE.get(field)
    if allowed is None:
        await ctx.send(view=simple_card(
            f"`{field}` isn't an editable field.\n\n{TOURNAMENT_EDIT_USAGE}",
            colour=discord.Color.red()))
        return
    if record["Phase"] not in allowed:
        await ctx.send(view=simple_card(
            f"`{field}` can't be changed once a tournament is "
            f"`{record['Phase']}`.",
            colour=discord.Color.red()))
        return
    if field not in ("private", "public") and not value:
        await ctx.send(view=simple_card(f"`{field}` needs a value.",
                                        colour=discord.Color.red()))
        return

    changed = dict(record)
    bracket = {}
    note = ""

    if field == "name":
        changed["Name"] = value
        bracket["name"] = value
    elif field in ("private", "public"):
        changed["Private"] = field == "private"
        note = ("-# Existing channels keep the permissions they were built "
                "with — this only labels the tournament.")
    elif field in ("register", "matches"):
        moment, used = take_time(tokens, 1)
        if moment is None or used + 1 != len(tokens):
            await ctx.send(view=simple_card(
                f"Couldn't read that time. Use one of: "
                f"{TOURNAMENT_TIME_HELP}", colour=discord.Color.red()))
            return
        changed["RegisterStart" if field == "register"
                else "MatchesStart"] = moment
    else:
        numbers = {"checkin": "CheckinMinutes", "match-checkin":
                   "MatchCheckinMinutes", "cap": "Cap", "min": "MinPlayers",
                   "bo": "BestOf"}
        if field == "format":
            if value.lower() not in CHALLONGE_FORMATS:
                await ctx.send(view=simple_card(
                    "`format` is `single` or `double`.",
                    colour=discord.Color.red()))
                return
            changed["Format"] = value.lower()
            bracket["tournament_type"] = CHALLONGE_FORMATS[value.lower()]
        else:
            if value.lower() in ("none", "off") and field == "cap":
                changed["Cap"] = None
            else:
                try:
                    number = int(value)
                except ValueError:
                    await ctx.send(view=simple_card(
                        f"`{field}` takes a number.",
                        colour=discord.Color.red()))
                    return
                if number < 1:
                    await ctx.send(view=simple_card(
                        f"`{field}` has to be at least 1.",
                        colour=discord.Color.red()))
                    return
                changed[numbers[field]] = number

    # A schedule still has to make sense after the edit.
    if field in ("register", "matches", "checkin"):
        problems = []
        checkin_at = checkin_opens_at(changed)
        if changed["MatchesStart"] <= changed["RegisterStart"]:
            problems.append("Matches would start before registration opens.")
        elif checkin_at <= changed["RegisterStart"]:
            problems.append(
                f"Check-in would open {when(checkin_at)}, before registration "
                f"even closes.")
        if changed["MatchesStart"] <= now_epoch():
            problems.append("Matches would start in the past.")
        if problems:
            await ctx.send(view=simple_card(
                "\n".join(f"• {problem}" for problem in problems),
                heading="✏️ Not changed", colour=discord.Color.red()))
            return
        # Reminders are recorded as fired; a moved deadline earns them again.
        changed["Fired"] = []

    async with ctx.typing():
        if bracket and record["Challonge"]:
            ok, reason = await challonge_update_tournament(record, bracket)
            if not ok:
                await ctx.send(view=simple_card(
                    f"Challonge wouldn't take that — {reason}",
                    colour=discord.Color.red()))
                return
        status = await save_tournament(changed)
        if status == "ok" and field == "name":
            await rename_tournament_space(changed, value)

    if status != "ok":
        await ctx.send(view=simple_card(f"Couldn't save that (`{status}`).",
                                        colour=discord.Color.red()))
        return
    await ctx.send(view=tournament_card(
        changed, heading=f"✏️ {field} updated"))
    if note:
        await ctx.send(view=simple_card(note,
                                        colour=discord.Color.greyple()))

# --- Seeding by hand -------------------------------------------------------

async def seeding_preview(record):
    """The order the bracket would be built in right now."""
    field = [player for player in record["Players"]
             if record["Phase"] != "checkin"
             or player["DiscordId"] in record["CheckedIn"]]
    if not field:
        return None
    return await seed_players(field, record.get("SeedOverrides"))

async def tournament_seed(ctx, tokens):
    record = await active_tournament()
    if record is None:
        await ctx.send(view=simple_card("No tournament is running.",
                                        colour=discord.Color.greyple()))
        return
    if record["Phase"] in ("live", "done"):
        await ctx.send(view=simple_card(
            "The bracket is already built — seeding is fixed now.",
            colour=discord.Color.red()))
        return

    overrides = dict(record.get("SeedOverrides") or {})
    positional, _ = split_flags(tokens)

    # No arguments: show what the bracket would look like.
    if not positional:
        async with ctx.typing():
            order = await seeding_preview(record)
        if not order:
            await ctx.send(view=simple_card("Nobody's registered yet.",
                                            colour=discord.Color.greyple()))
            return
        lines = []
        for position, player in enumerate(order, 1):
            score = player.get("SeedScore") or {}
            pinned = " 📌" if player["DiscordId"] in overrides else ""
            lines.append(
                f"`{position:>2}.` **{player['Name']}**{pinned}\n"
                f"-# form {score.get('Form', 0)} from {score.get('Played', 0)}"
                f" · {score.get('Wins', 0)} wins")
        await ctx.send(view=simple_card(
            "\n".join(lines) + "\n\n-# `!tournament seed <player> <n>` pins "
            "someone · `!tournament seed auto` clears every pin.",
            heading="🎚️ Seeding as it stands", colour=TOURNAMENT_COLOR))
        return

    if positional[0].lower() == "auto":
        record["SeedOverrides"] = {}
        status = await save_tournament(record)
        await ctx.send(view=simple_card(
            "Every pin cleared — seeding is back to form and wins alone."
            if status == "ok" else f"Couldn't save that (`{status}`).",
            colour=TOURNAMENT_COLOR if status == "ok"
            else discord.Color.red()))
        return

    clearing = positional[0].lower() == "clear"
    rest = positional[1:] if clearing else positional
    if not rest or (not clearing and len(rest) != 2):
        await ctx.send(view=simple_card(
            "**`!tournament seed <player> <n>`** · "
            "**`!tournament seed clear <player>`** · "
            "**`!tournament seed auto`**", colour=discord.Color.red()))
        return

    member = await find_discord_user(ctx, rest[0])
    target = str(member.id) if member else None
    if target is None or player_by_discord(record, target) is None:
        await ctx.send(view=simple_card(
            f"`{rest[0]}` isn't registered for this one.",
            colour=discord.Color.red()))
        return

    if clearing:
        overrides.pop(target, None)
        message = f"**{player_name(record, target)}** is no longer pinned."
    else:
        try:
            position = int(rest[1])
        except ValueError:
            await ctx.send(view=simple_card("The seed has to be a number.",
                                            colour=discord.Color.red()))
            return
        if position < 1 or position > max(len(record["Players"]), 1):
            await ctx.send(view=simple_card(
                f"Seed has to be between 1 and {len(record['Players'])}.",
                colour=discord.Color.red()))
            return
        overrides[target] = position
        message = (f"**{player_name(record, target)}** is pinned to seed "
                   f"**{position}**.")

    record["SeedOverrides"] = overrides
    status = await save_tournament(record)
    await ctx.send(view=simple_card(
        message + "\n-# `!tournament seed` shows the order."
        if status == "ok" else f"Couldn't save that (`{status}`).",
        colour=TOURNAMENT_COLOR if status == "ok" else discord.Color.red()))

# --- Adding and dropping players -------------------------------------------

async def tournament_add(ctx, tokens):
    record = await active_tournament()
    if record is None:
        await ctx.send(view=simple_card("No tournament is running.",
                                        colour=discord.Color.greyple()))
        return
    if record["Phase"] not in ("draft", "registration", "checkin"):
        await ctx.send(view=simple_card(
            "The bracket is already built — nobody can be added now.",
            colour=discord.Color.red()))
        return
    if not tokens:
        await ctx.send(view=simple_card("**`!tournament add <player>`**",
                                        colour=discord.Color.red()))
        return

    member = await find_discord_user(ctx, tokens[0])
    if member is None:
        await ctx.send(view=simple_card(f"Couldn't find `{tokens[0]}`.",
                                        colour=discord.Color.red()))
        return

    discord_id = str(member.id)
    if player_by_discord(record, discord_id) is not None:
        await ctx.send(view=simple_card(
            f"**{member}** is already registered.",
            colour=discord.Color.greyple()))
        return

    async with ctx.typing():
        roblox_id = await fetch_linked_user_id(member.id)
        if roblox_id is None:
            await ctx.send(view=simple_card(
                f"**{member}** hasn't linked a Roblox account, and a bracket "
                f"entry needs one. They have to run `/link` first.",
                colour=discord.Color.red()))
            return

        name = await fetch_username(roblox_id) or str(roblox_id)
        entry = {"DiscordId": discord_id, "RobloxId": roblox_id,
                 "Name": name, "At": now_epoch()}

        def transform(stored):
            if any(player["DiscordId"] == discord_id
                   for player in stored["Players"]):
                return None
            stored["Players"].append(entry)
            # Added during check-in, they're counted as present: a host
            # adding someone then is vouching for them being there.
            if (stored["Phase"] == "checkin"
                    and discord_id not in stored["CheckedIn"]):
                stored["CheckedIn"].append(discord_id)
            return stored

        status, saved = await update_tournament(record["Id"], transform)
        if status == "ok" and saved is not None:
            await give_player_role(saved, discord_id)

    if status != "ok" or saved is None:
        await ctx.send(view=simple_card(f"Couldn't add them (`{status}`).",
                                        colour=discord.Color.red()))
        return
    await ctx.send(view=simple_card(
        f"Added **{name}** ({member.mention}) to **{saved['Name']}**."
        + ("\n-# Counted as checked in." if saved["Phase"] == "checkin"
           else ""),
        heading="➕ Added", colour=TOURNAMENT_COLOR),
        allowed_mentions=SILENT)

async def tournament_drop(ctx, tokens):
    record = await active_tournament()
    if record is None:
        await ctx.send(view=simple_card("No tournament is running.",
                                        colour=discord.Color.greyple()))
        return
    if record["Phase"] in ("live", "done"):
        await ctx.send(view=simple_card(
            "They're in the bracket now, so dropping them would leave a hole "
            "in it.\n-# Use `!tournament ff <match> <player>` instead.",
            colour=discord.Color.red()))
        return
    if not tokens:
        await ctx.send(view=simple_card("**`!tournament drop <player>`**",
                                        colour=discord.Color.red()))
        return

    member = await find_discord_user(ctx, tokens[0])
    target = str(member.id) if member else None
    # A player who has left the server can still be dropped by name.
    if target is None or player_by_discord(record, target) is None:
        target = next((player["DiscordId"] for player in record["Players"]
                       if player["Name"].lower() == tokens[0].strip().lower()),
                      None)
    if target is None:
        await ctx.send(view=simple_card(
            f"`{tokens[0]}` isn't registered for this one.",
            colour=discord.Color.red()))
        return

    name = player_name(record, target)

    def transform(stored):
        stored["Players"] = [player for player in stored["Players"]
                             if player["DiscordId"] != target]
        stored["CheckedIn"] = [who for who in stored["CheckedIn"]
                               if who != target]
        (stored.get("SeedOverrides") or {}).pop(target, None)
        return stored

    async with ctx.typing():
        status, saved = await update_tournament(record["Id"], transform)
        if status == "ok" and saved is not None:
            guild, role = await members_with_role(saved, "PlayerRoleId")
            member = guild.get_member(int(target)) if guild else None
            if role is not None and member is not None:
                try:
                    await member.remove_roles(role, reason="Dropped from the "
                                                          "tournament")
                except discord.HTTPException:
                    pass

    if status != "ok" or saved is None:
        await ctx.send(view=simple_card(f"Couldn't drop them (`{status}`).",
                                        colour=discord.Color.red()))
        return
    await ctx.send(view=simple_card(
        f"Dropped **{name}** from **{saved['Name']}**.\n"
        f"-# {len(saved['Players'])} still registered.",
        heading="➖ Dropped", colour=TOURNAMENT_COLOR))

def register_dev_variants():
    """Give every command a prefix-only !dev_ twin bound to DEV_UNIVERSE_ID.

    The twin reuses the original callback, so the two can never drift; only
    the active universe differs.
    """
    added = []
    for command in list(bot.commands):
        if command.name.startswith("dev_") or command.name == "help":
            continue

        def make(original_callback):
            @functools.wraps(original_callback)
            async def run_on_dev_universe(*args, **kwargs):
                token = _active_universe.set(DEV_UNIVERSE_ID)
                try:
                    # Mark the invocation so a dev run is never mistaken for
                    # a live one, whatever the command replies with.
                    ctx = args[0] if args else None
                    if isinstance(ctx, commands.Context):
                        try:
                            await ctx.message.add_reaction("🧪")
                        except discord.HTTPException:
                            pass
                    return await original_callback(*args, **kwargs)
                finally:
                    _active_universe.reset(token)
            return run_on_dev_universe

        twin = commands.Command(
            make(command.callback),
            name=f"dev_{command.name}",
            help=command.help,
            hidden=True,
            checks=[admin_only_predicate],
        )
        bot.add_command(twin)
        added.append(twin.name)

    print(f"Registered {len(added)} dev command(s) on universe {DEV_UNIVERSE_ID}")

register_dev_variants()

# Published to the home server alone: /sync grants roles, which only exist
# there. /achievements is global: it reads Roblox progress, not roles.
HOME_GUILD_COMMANDS = (sync_slash_command,)

def restrict_to_home_guild():
    """Move the home-guild commands off the global tree onto GUILD_ID.

    Being guild commands also takes them out of user installs, which cannot
    carry guild context at all. The prefix halves are untouched:
    !achievements and !sync keep working in any server the bot is in.

    """
    moved = []
    for target in HOME_GUILD_COMMANDS:
        # A hybrid command keeps its app command on the side; a tree command
        # already is one.
        app_command = getattr(target, "app_command", target)
        if app_command is None:
            continue

        if HOME_GUILD is None:
            # No guild to bind to. Override the tree's defaults so they at
            # least stay out of user installs and DMs, where neither works.
            # Only done in this branch: a guild command carries no install
            # metadata, and sending it anyway risks a rejected sync.
            app_command.allowed_installs = app_commands.AppInstallationType(
                guild=True, user=False
            )
            app_command.allowed_contexts = app_commands.AppCommandContext(
                guild=True, dm_channel=False, private_channel=False
            )
            continue

        bot.tree.remove_command(app_command.name)
        bot.tree.add_command(app_command, guild=HOME_GUILD, override=True)
        moved.append(app_command.name)

    if HOME_GUILD is None:
        print(
            "GUILD_ID is not set; /sync stays global, but is no longer "
            "user-installable. Set GUILD_ID to scope it to the home server. "
            "/achievements also needs it to find the map achievements."
        )
        return

    print(f"Restricted /{', /'.join(moved)} to guild {HOME_GUILD.id}")

restrict_to_home_guild()

_original_close = bot.close

async def _close_with_session():
    global _session
    if _session is not None and not _session.closed:
        await _session.close()
    await _original_close()

bot.close = _close_with_session

bot.run(TOKEN)
