"""Paths and the optional config file of the service user.

Everything lives in the XDG directories of that user: config and credentials in
$XDG_CONFIG_HOME/bachman (default ~/.config/bachman), state in $XDG_STATE_HOME/bachman
(default ~/.local/state/bachman). Set the two variables in the service unit to move them.

config.toml:

    [update]
    repo = "your-name/bachman"       # where the releases are
    publisher = "your-github-login"  # only releases published by this login are installed

    [agenda]
    document = "https://docs.google.com/document/d/..."  # the planning document (address or id)
    start = "START"   # optional: a line starting with this opens the current episode ...
    end = "END"       # ... and a line that is exactly this closes it
    max_recent_episodes = 4        # optional: how many marked episodes the default answer lists
    sort_direction = "newest_first"  # optional: the newest marked episode is at the top ("oldest_first": bottom)
    template_start = "TEMPLATE"    # optional: the lines between these two marker lines are
    template_end = "TEMPLATE END"  # copied when a new episode is added

    [connectors.<instance>]      # optional, any number: see connectors/__init__.py

    [clients.<name>]             # optional: limit a chat client (its token file is token-<name>) to some tool groups
    tools = ["trello"]           # connector instances, "podcast" (the built-in podcast tools), "bachman" (the update tools)

    [announce]                   # optional: start a discussion thread when an episode is out (see announce.py)
    connector = "discord"        # the instance under [connectors] that posts (default: discord)
    message = "Spotify: {spotify}\nYouTube: {youtube}"   # first message in the thread
    min_minutes = 5              # shorter episodes are treated as test uploads
    youtube_wait_minutes = 60    # how long to wait for the video before posting without its link

    [server]
    port = 8766                  # optional: another port for a second instance on the same machine

    [access]                     # optional: write the access report at every start (see access.py)
    dir = "/srv/agent-access"    # an existing directory this user may write to
    name = "bachman"             # optional: the file is <name>.json; a second instance needs another name

    [mail.podcast]               # optional, any number: a mailbox the chat agent may list, read, move in and put
    host = "imap.example.org"    # drafts into (never send, never delete); see agent_tool_base.mailtools.accounts
    user = "podcast@example.org" # the password is the content of mail-<name>.password in the config directory
    clients = ["merlin"]         # the chat clients that get this mailbox; it does not go through [clients]
    folders = ["INBOX"]          # optional: what the tools see and may move between

    [mailcheck]                  # needed with [mail]: who checks a mail's text before the chat agent reads it
    url = "http://127.0.0.1:8768/mcp"   # Gregory's endpoint (its tool gregory_check); the token: mailcheck.token

    [expert]                     # optional: a model that writes the episode texts (see writer.py)
    url = "http://127.0.0.1:8768/mcp"
    skill = "podcast/shownotes"  # optional: the skill with the show's writing rules

    [publish]
    timezone = "Europe/Berlin"   # optional: publish times without an offset are meant in this zone (default UTC)
    forbidden = ["–", "—"]       # optional: characters or words that titles and descriptions must not contain
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from agent_tool_base import tokens

PORT = 8766
CLIENT = "merlin"  # name of the one chat client; its token file is token-<name>
SORT_DIRECTIONS = ("newest_first", "oldest_first")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class UpdateConfig:
    repo: str
    publisher: str


@dataclass(frozen=True)
class AgendaConfig:
    document: str
    start: str = "START"
    end: str = "END"
    max_recent_episodes: int = 4
    sort_direction: str = "newest_first"
    template_start: str = "TEMPLATE"
    template_end: str = "TEMPLATE END"


@dataclass(frozen=True)
class PublishConfig:
    timezone: str = "UTC"
    forbidden: tuple[str, ...] = ()


@dataclass(frozen=True)
class AccessConfig:
    dir: Path
    name: str = "bachman"


@dataclass(frozen=True)
class Paths:
    conf: Path
    state: Path

    @classmethod
    def default(cls, env=os.environ, home: Path | None = None) -> "Paths":
        home = home or Path.home()

        def base(var: str, fallback: str) -> Path:
            value = env.get(var, "")
            return Path(value) if value.startswith("/") else home / fallback  # XDG: relative values are ignored

        return cls(base("XDG_CONFIG_HOME", ".config") / "bachman", base("XDG_STATE_HOME", ".local/state") / "bachman")

    @property
    def spotify(self) -> Path:
        return self.conf / "spotify"

    @property
    def token(self) -> Path:
        return self.conf / f"token-{CLIENT}"

    def token_files(self) -> dict[str, Path]:
        """{client name: its token file}, for the access report."""
        try:
            return tokens.files(self.conf)
        except tokens.TokenError as e:
            raise ConfigError(str(e)) from None

    def tokens(self) -> dict[str, str]:
        """Every chat client with a token file: {client name: token}."""
        try:
            return tokens.load_all(self.conf)
        except tokens.TokenError as e:
            raise ConfigError(str(e)) from None

    @property
    def google(self) -> Path:
        return self.conf / "google"

    @property
    def config(self) -> Path:
        return self.conf / "config.toml"


def _load(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"cannot read {path.name}: {type(e).__name__}") from None


def load_agenda(path: Path) -> AgendaConfig | None:
    """The [agenda] section with the id of the planning document, or None when it is not configured."""
    section = _load(path).get("agenda")
    if section is None:
        return None
    document = section.get("document")
    found = re.search(r"/document/d/([A-Za-z0-9_-]{20,})", document) if isinstance(document, str) else None
    doc_id = found.group(1) if found else document
    if not (isinstance(doc_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{20,}", doc_id)):
        raise ConfigError("[agenda] document must be the address or the id of a Google Doc")
    markers = {}
    for key in ("start", "end", "template_start", "template_end"):
        value = section.get(key)
        if value is None:
            continue
        if not (isinstance(value, str) and value.strip() and len(value) <= 40):
            raise ConfigError(f"[agenda] {key} must be a short text")
        markers[key] = value.strip()
    count = section.get("max_recent_episodes", 4)
    if not (type(count) is int and 1 <= count <= 100):
        raise ConfigError("[agenda] max_recent_episodes must be a whole number from 1 to 100")
    direction = section.get("sort_direction", "newest_first")
    if direction not in SORT_DIRECTIONS:
        raise ConfigError("[agenda] sort_direction must be newest_first or oldest_first")
    return AgendaConfig(doc_id, **markers, max_recent_episodes=count, sort_direction=direction)


def load_connector_tables(path: Path) -> dict:
    """The tables under [connectors] ({} when there are none). Their content is checked by the connectors."""
    tables = _load(path).get("connectors") or {}
    if not isinstance(tables, dict):
        raise ConfigError("[connectors] must hold one table per connector")
    return tables


def load_clients(path: Path) -> dict[str, frozenset[str]]:
    """{client: tool groups it may use} for the clients listed under [clients]. A client that is not listed
    may use everything."""
    out = {}
    for name, table in (_load(path).get("clients") or {}).items():
        groups = table.get("tools") if isinstance(table, dict) else None
        if not (isinstance(groups, list) and all(isinstance(g, str) and g for g in groups)):
            raise ConfigError(f"[clients.{name}] tools must be a list of tool groups")
        out[name] = frozenset(groups)
    return out


def load_announce(path: Path):
    """The [announce] section as an AnnounceConfig, or None when it is missing (the feature is off)."""
    from .announce import AnnounceConfig

    section = _load(path).get("announce")
    if section is None:
        return None
    if not isinstance(section, dict):
        raise ConfigError("[announce] must be a table")
    out = {}
    for key, kind in (("connector", str), ("message", str)):
        if key in section:
            if not (isinstance(section[key], kind) and section[key].strip() and len(section[key]) <= 1500):
                raise ConfigError(f"[announce] {key} must be text")
            out[key] = section[key]
    for key, low, high in (("min_minutes", 0, 600), ("youtube_wait_minutes", 0, 1440)):
        if key in section:
            value = section[key]
            if type(value) not in (int, float) or not low <= value <= high:
                raise ConfigError(f"[announce] {key} must be a number from {low} to {high}")
            out[key] = value
    return AnnounceConfig(**out)


def load_expert(path: Path):
    """The [expert] section as an ExpertConfig, or None when it is missing (the drafting tool is off)."""
    from .writer import ExpertConfig

    section = _load(path).get("expert")
    if section is None:
        return None
    if not isinstance(section, dict):
        raise ConfigError("[expert] must be a table")
    url = section.get("url")
    if not isinstance(url, str) or not re.fullmatch(r"http://(127\.0\.0\.1|localhost):\d{2,5}/[A-Za-z0-9/_-]*", url):
        raise ConfigError("[expert] url must be an http address on this machine, like http://127.0.0.1:8768/mcp")
    for key in ("skill", "tool", "instructions"):
        if not isinstance(section.get(key, ""), str):
            raise ConfigError(f"[expert] {key} must be text")
    timeout = section.get("timeout_seconds", 270)
    if type(timeout) is not int or not 10 <= timeout <= 1800:
        raise ConfigError("[expert] timeout_seconds must be a number from 10 to 1800")
    return ExpertConfig(url, section.get("skill", ""), section.get("tool", "gregory_ask") or "gregory_ask", timeout,
                        section.get("instructions", ""))


def load_mail(path: Path, conf: Path):
    """The mailboxes of [mail.<name>] and the check of [mailcheck] as (accounts, check), or None without [mail].
    Both are read by agent-tool-base, which the other services with a mailbox use too."""
    from agent_tool_base import mailcheck, mailtools

    data = _load(path)
    try:
        accounts = mailtools.accounts(data.get("mail"), conf)
        check = mailcheck.load(data.get("mailcheck"), conf)
    except ValueError as e:
        raise ConfigError(str(e)) from None
    if not accounts:
        return None
    if check is None:
        raise ConfigError("[mail] needs [mailcheck]: no mail is read without a check")
    return accounts, check


def load_access(path: Path) -> AccessConfig | None:
    """The [access] section, or None when no access report is wanted."""
    section = _load(path).get("access")
    if section is None:
        return None
    if not isinstance(section, dict):
        raise ConfigError("[access] must be a table")
    directory, name = section.get("dir"), section.get("name", "bachman")
    if not (isinstance(directory, str) and directory.startswith("/")):
        raise ConfigError("[access] dir must be an absolute path")
    if not (isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9-]{1,23}", name)):
        raise ConfigError("[access] name must be 2 to 24 lowercase letters, digits and hyphens")
    return AccessConfig(Path(directory), name)


def load_port(path: Path) -> int:
    port = (_load(path).get("server") or {}).get("port", PORT)
    if not (type(port) is int and 1024 <= port <= 65535):
        raise ConfigError("[server] port must be a number from 1024 to 65535")
    return port


def load_publish(path: Path) -> PublishConfig:
    """The [publish] section; the defaults when it is missing."""
    section = _load(path).get("publish") or {}
    zone = section.get("timezone", "UTC")
    try:
        ZoneInfo(zone)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        raise ConfigError("[publish] timezone must be a zone name like Europe/Berlin") from None
    forbidden = section.get("forbidden", [])
    if not (isinstance(forbidden, list) and len(forbidden) <= 50
            and all(isinstance(x, str) and 0 < len(x) <= 40 for x in forbidden)):
        raise ConfigError("[publish] forbidden must be a list of short texts")
    return PublishConfig(zone, tuple(forbidden))


def load_update(path: Path) -> UpdateConfig | None:
    """The [update] section, or None when updates are not configured."""
    section = _load(path).get("update")
    if section is None:
        return None
    repo, publisher = section.get("repo"), section.get("publisher")
    if not (isinstance(repo, str) and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo)):
        raise ConfigError("[update] repo must look like owner/name")
    if not (isinstance(publisher, str) and re.fullmatch(r"[A-Za-z0-9-]+", publisher)):
        raise ConfigError("[update] publisher must be a GitHub login")
    return UpdateConfig(repo, publisher)


def load_token(path: Path) -> str:
    try:
        return tokens.load(path)
    except tokens.TokenError as e:
        raise ConfigError(str(e)) from None
