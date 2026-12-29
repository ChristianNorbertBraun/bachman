"""The access report of Bachman: which chat client may use which tool, and which credentials stand behind them.

With an [access] section in config.toml the service writes the report as JSON into a directory at
every start, where an overview page of another service reads it. `python3 -m bachman access` prints it.
The report itself (format, classes, what it may never contain) is agent_tool_base.access; this module
says what Bachman holds.
"""
from __future__ import annotations

import json
from pathlib import Path

from agent_tool_base.access import CLASSES, EXTRA_TEXT_RE, SCHEMA, Credential, report, write

__all__ = ["CLASSES", "SCHEMA", "Credential", "credentials", "report", "write"]


def _google_scopes(token_file: Path) -> tuple[str, ...]:
    """The scopes of the stored sign-in, by their short names; none without a sign-in. Only the scopes are taken
    from the file, never the token next to them."""
    try:
        granted = json.loads(token_file.read_text()).get("scopes") or []
    except (OSError, ValueError, AttributeError):
        return ()
    return tuple(sorted(s.rsplit("/", 1)[-1] for s in granted if isinstance(s, str) and EXTRA_TEXT_RE.fullmatch(s.rsplit("/", 1)[-1])))


def credentials(paths, connectors=(), expert: bool = False, mail=None) -> list[Credential]:
    """What this service holds: the built-in logins, the expert's token when it is configured, one per connector,
    and with mailboxes (`mail`: the accounts of config.load_mail) their passwords and the token for the check."""
    out = [Credential("spotify", "cookie", (paths.spotify / "sp_dc", paths.spotify / "sp_key")),
           Credential("google", "oauth", (paths.google / "token.json",), _google_scopes(paths.google / "token.json"))]
    if expert:
        out.append(Credential("expert", "bearer", (paths.conf / "expert" / "token",)))
    out += [Credential(c.instance, c.credential_kind, tuple(c.conf_dir / f for f in c.credential_files))
            for c in connectors]
    if mail:
        from agent_tool_base import mailcheck, mailtools

        out += mailtools.credentials(mail) + [mailcheck.credential(paths.conf)]
    return out
