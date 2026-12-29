"""Bachman command line (run as the service user).

  python3 -m bachman serve                  run the MCP endpoint (bachman.service)
  python3 -m bachman update [--check] [--yes] [--to vX.Y.Z] [--force]
                                            install the newest release published by you on GitHub
  python3 -m bachman google-login           sign in to the podcast's Google account (once, interactive)
  python3 -m bachman agenda [section]       print the current episode's notes, or one section (or: topics, outline)
  python3 -m bachman announce [--dry-run]   start the discussion thread for an episode that is out (run by a timer)
  python3 -m bachman access                 print the access report: which client may use which tool
  python3 -m bachman config-check           can this code read the installed config?
  python3 -m bachman version
"""
from __future__ import annotations

import argparse
import signal
import sys
import threading
from . import access, config, updater
from .connectors import ConnectorError
from .version import __version__


def _mail(paths: config.Paths, log=None):
    """The mail tools, or None without a [mail] section."""
    from agent_tool_base import mailtools

    found = config.load_mail(paths.config, paths.conf)
    return mailtools.MailTools(found[0], found[1], paths.state, log=log) if found else None


def _report(paths: config.Paths, bridge, loaded) -> dict:
    import datetime as dt

    return access.report("bachman", __version__, bridge, paths.token_files(),
                         access.credentials(paths, loaded, expert=config.load_expert(paths.config) is not None,
                                            mail=bridge.mail.accounts if bridge.mail is not None else None),
                         dt.datetime.now(dt.timezone.utc))


def _publish_access(paths: config.Paths, bridge, loaded) -> None:
    """Write the access report when [access] asks for it. A failure is said, it never stops the service."""
    try:
        cfg = config.load_access(paths.config)
        if cfg is not None:
            access.write(_report(paths, bridge, loaded), cfg.dir, cfg.name)
    except Exception as e:  # only the kind of error is said: its text could hold a path
        print(f"access report not written: {type(e).__name__}", file=sys.stderr)


def cmd_access(_: argparse.Namespace) -> int:
    import json

    from . import connectors
    from .bridge import Bridge

    paths = config.Paths.default()
    loaded = connectors.load(config.load_connector_tables(paths.config), paths.conf, None)
    bridge = Bridge(None, log=lambda *_: None, connectors=tuple(loaded), clients=config.load_clients(paths.config),
                    mail=_mail(paths))
    print(json.dumps(_report(paths, bridge, loaded), ensure_ascii=False, indent=1, sort_keys=True))
    return 0


def cmd_serve(_: argparse.Namespace) -> int:
    import requests

    from .bridge import Bridge, serve
    from . import connectors, writer
    from .google import Google
    from .spotify import Spotify

    paths = config.Paths.default()
    tokens = paths.tokens()
    expert_cfg = config.load_expert(paths.config)
    port = config.load_port(paths.config)
    spotify = Spotify(requests, paths.spotify, paths.state / "ops.json")
    loaded = tuple(connectors.load(config.load_connector_tables(paths.config), paths.conf, requests))
    bridge = Bridge(spotify, update=config.load_update(paths.config),
                    last_result=lambda: updater.last_result(paths.state),
                    google=Google(requests, paths.google), agenda=config.load_agenda(paths.config),
                    publish=config.load_publish(paths.config),
                    connectors=loaded,
                    clients=config.load_clients(paths.config),
                    expert=writer.Expert(requests, expert_cfg, paths.conf / "expert" / "token") if expert_cfg else None,
                    drafts=writer.Drafts(paths.state / "drafts.json"),
                    mail=_mail(paths, log=lambda line: print(line, flush=True)))
    server = serve(bridge, tokens, port)
    updater.mark_running(paths.state)
    _publish_access(paths, bridge, loaded)
    print(f"bachman {__version__} on 127.0.0.1:{port} for {', '.join(sorted(tokens))}")
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    stop.wait()
    server.shutdown()
    return 0


def cmd_config_check(_: argparse.Namespace) -> int:
    paths = config.Paths.default()
    paths.tokens()
    config.load_port(paths.config)
    update = config.load_update(paths.config)
    document = config.load_agenda(paths.config)
    config.load_publish(paths.config)
    config.load_expert(paths.config)
    access_cfg = config.load_access(paths.config)
    announce_cfg = config.load_announce(paths.config)
    from . import connectors

    loaded = connectors.load(config.load_connector_tables(paths.config), paths.conf, None)
    mail = config.load_mail(paths.config, paths.conf)
    if announce_cfg is not None and announce_cfg.connector not in {c.instance for c in loaded if c.name == "discord"}:
        raise config.ConfigError(f"[announce] connector = {announce_cfg.connector} is not a Discord connector under [connectors]")
    for name, groups in config.load_clients(paths.config).items():
        unknown = groups - {c.instance for c in loaded} - {"podcast", "bachman"}
        if unknown:
            raise config.ConfigError(f"[clients.{name}] names unknown tool groups: {', '.join(sorted(unknown))}")
    print(f"config ok (updates {'on' if update else 'off'}, planning document {'set' if document else 'not set'}, "
          f"connectors: {', '.join(c.instance for c in loaded) or 'none'}, "
          f"mail: {', '.join(sorted(mail[0])) if mail else 'off'}, "
          f"access report {'on' if access_cfg else 'off'})")
    return 0


def cmd_google_login(_: argparse.Namespace) -> int:
    import requests

    from .google import Google, GoogleError

    google = Google(requests, config.Paths.default().google)
    try:
        url, state, verifier = google.start_login()
        print("1. Open this address in a browser that is signed in to the podcast's Google account:\n")
        print(url)
        print("\n2. Agree. The browser then shows a page that cannot be loaded (127.0.0.1): that is expected.")
        pasted = input("3. Copy the full address of that page from the address bar and paste it here:\n> ")
        granted = google.finish_login(pasted, state, verifier)
    except GoogleError as e:
        print(f"sign-in failed: {e}", file=sys.stderr)
        return 1
    print("signed in. Granted access:")
    for scope in granted:
        print(f"  {scope}")
    return 0


def cmd_agenda(a: argparse.Namespace) -> int:
    import requests

    from .bridge import Bridge
    from .google import Google

    paths = config.Paths.default()
    bridge = Bridge(None, log=lambda *_: None, google=Google(requests, paths.google),
                    agenda=config.load_agenda(paths.config))
    result = bridge._call("podcast_get_agenda", {"section": a.section} if a.section else {})
    print(result["content"][0]["text"])
    return 1 if result["isError"] else 0


def cmd_announce(a: argparse.Namespace) -> int:
    import fcntl
    import time

    import requests

    from . import announce, connectors, youtube
    from .connectors.discord import DiscordConnector
    from .google import Google
    from .spotify import Spotify

    paths = config.Paths.default()
    cfg = config.load_announce(paths.config)
    if cfg is None:
        print("announce is off: add an [announce] section to config.toml", file=sys.stderr)
        return 2
    loaded = connectors.load(config.load_connector_tables(paths.config), paths.conf, requests)
    discord = next((c for c in loaded if c.instance == cfg.connector and isinstance(c, DiscordConnector)), None)
    if discord is None:
        print(f"config error: [announce] connector = {cfg.connector} is not a Discord connector under [connectors]", file=sys.stderr)
        return 1
    paths.state.mkdir(parents=True, exist_ok=True)
    with open(paths.state / "announce.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0  # another run is still busy
        google = Google(requests, paths.google)
        announce.run(Spotify(requests, paths.spotify, paths.state / "ops.json"), lambda: youtube.uploads(google, 20),
                     discord, cfg, paths.state / "announce.json", time.time(), dry_run=a.dry_run)
    return 0


def cmd_update(a: argparse.Namespace) -> int:
    """Install the newest release published by you on GitHub (see [update] in config.toml), together with the
    newest agent-tool-selfupdate that selfupdate.toml allows."""
    paths = config.Paths.default()
    cfg = config.load_update(paths.config)
    if cfg is None:
        print("update is off: add an [update] section (repo, publisher) to config.toml", file=sys.stderr)
        return 2
    try:
        p = updater.plan(cfg, to=a.to)
    except updater.UpdateRefused as e:
        print(f"no update: {e}", file=sys.stderr)
        return 1
    print(p.summary())
    if a.check:
        print(p.notes(500) if p.newer else "up to date")
        return 0
    if not (p.newer or a.force):
        print("nothing to do")
        return 0
    if not a.yes and input(f"install {p.target}? [y/N] ").strip().lower() != "y":
        return 1
    status = updater.update(cfg, paths.state, to=a.to, force=a.force)
    return 0 if status in ("updated", "current") else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="bachman", description="Narrow MCP tools for preparing podcast episodes.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve").set_defaults(fn=cmd_serve)
    sub.add_parser("config-check").set_defaults(fn=cmd_config_check)
    sub.add_parser("access").set_defaults(fn=cmd_access)
    sub.add_parser("google-login").set_defaults(fn=cmd_google_login)
    an = sub.add_parser("announce")
    an.add_argument("--dry-run", action="store_true", help="only say what would be posted")
    an.set_defaults(fn=cmd_announce)
    ag = sub.add_parser("agenda")
    ag.add_argument("section", nargs="?")
    ag.set_defaults(fn=cmd_agenda)
    sub.add_parser("version").set_defaults(fn=lambda _: print(__version__) or 0)
    up = sub.add_parser("update")
    up.add_argument("--check", action="store_true", help="only say what would be installed")
    up.add_argument("--yes", action="store_true", help="do not ask before installing")
    up.add_argument("--to", help="install this tag instead of the newest release (only releases with a selfupdate.toml)")
    up.add_argument("--force", action="store_true", help="also install an older version (never the installed one)")
    up.set_defaults(fn=cmd_update)
    args = parser.parse_args()
    try:
        return args.fn(args)
    except (config.ConfigError, ConnectorError) as e:
        print(f"config error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
