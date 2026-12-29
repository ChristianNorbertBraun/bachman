"""Mail in Bachman: the four tools of agent-tool-base as the tool group "mail" behind this service's endpoint.
What the tools do with a mail is tested in agent-tool-base; here: that they are wired in, only when asked for,
and only for a client that may use the group."""
import contextlib
import datetime as dt
import hashlib
import io
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

from agent_tool_base import mailtools
from agent_tool_base.testing import FakeImap

from bachman import __main__ as cli
from bachman import access, config
from bachman.bridge import Bridge
from bachman.connectors import Connector, Tool

NOW = dt.datetime(2026, 12, 29, 8, 0, 0, tzinfo=dt.timezone.utc)
SECRETS = ("MAILBOX-PASSWORD", "CHECK-TOKEN-0123456789", "imap.example.org", "podcast@example.org")
CONFIG = ('[mail.podcast]\nhost = "imap.example.org"\nuser = "podcast@example.org"\nclients = ["merlin"]\nfolders = ["INBOX", "Sponsoren"]\n'
          '[mailcheck]\nurl = "http://127.0.0.1:8768/mcp"\n')


def mid(uid, folder="INBOX"):
    return f"7-{uid}-{hashlib.sha256(folder.encode()).hexdigest()[:4]}"


def raw(subject, body):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "Sam <sam@sponsor.example>", "podcast@example.org", subject
    msg["Date"] = "Tue, 29 Dec 2026 09:00:00 +0100"
    msg["Message-ID"] = "<m1@sponsor.example>"
    msg.set_content(body)
    return msg.as_bytes()


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.conf = self.root / "bachman"
        self.conf.mkdir()
        (self.conf / "mail-podcast.password").write_text("MAILBOX-PASSWORD")
        accounts = mailtools.accounts({"podcast": {"host": "imap.example.org", "user": "podcast@example.org", "clients": ["merlin"],
                                                   "folders": ["INBOX", "Sponsoren"]}}, self.conf)
        self.fake = FakeImap({"INBOX": {1: raw("Sponsoring Folge 150", "Wir würden gern Folge 150 sponsern."),
                                        2: raw("Ihr Bestätigungscode", "Der Code lautet 123456")},
                              "Sponsoren": {}, "Drafts": {}}, password="MAILBOX-PASSWORD", flags={"Drafts": "\\Drafts"})
        self.verdict, self.logged = "ok", []
        self.mail = mailtools.MailTools(accounts, lambda text: self.verdict, self.root, connect=self.fake.connect,
                                        log=self.logged.append)

    def bridge(self, **kw):
        return Bridge(None, log=self.logged.append, mail=self.mail, **kw)

    def names(self, bridge, who="merlin"):
        return [t["name"] for t in bridge.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, who)["result"]["tools"]]

    def call(self, bridge, name, who="merlin", **args):
        out = bridge.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}, who)
        if "error" in out:
            return out["error"]["message"], None
        return out["result"]["content"][0]["text"], out["result"]["isError"]


class BridgeTests(Base):
    def test_the_tools_are_listed_and_work(self):
        bridge = self.bridge()
        self.assertEqual(self.names(bridge)[-4:], ["mail_liste", "mail_lesen", "mail_verschieben", "mail_entwurf"])
        text, error = self.call(bridge, "mail_liste", konto="podcast")
        self.assertFalse(error)
        self.assertIn("Sam <sam@sponsor.example> | Sponsoring Folge 150", text)
        text, error = self.call(bridge, "mail_lesen", konto="podcast", id=mid(1))
        self.assertIn("Wir würden gern Folge 150 sponsern.", text)
        text, error = self.call(bridge, "mail_verschieben", konto="podcast", id=mid(1), ziel="Sponsoren")
        self.assertFalse(error)
        text, error = self.call(bridge, "mail_entwurf", konto="podcast", an=["sam@sponsor.example"], betreff="Re: Sponsoring", text="Gern.")
        self.assertIn("NICHT gesendet", text)
        self.assertEqual(len(self.fake.appended), 1)

    def test_a_code_mail_and_a_suspicious_mail_stay_out(self):
        bridge = self.bridge()
        text, error = self.call(bridge, "mail_lesen", konto="podcast", id=mid(2))
        self.assertIn("Inhalt zurückgehalten", text)
        self.assertNotIn("123456", text)
        self.verdict = "suspicious"
        text, error = self.call(bridge, "mail_lesen", konto="podcast", id=mid(1))
        self.assertIn(mailtools.HELD["suspicious"], text)
        self.assertNotIn("sponsern", text)

    def test_only_a_client_the_mailbox_names_gets_them(self):
        # anton may use everything (no entry under [clients]), phone is limited to a group: neither gets the mailbox
        bridge = self.bridge(clients={"phone": frozenset({"podcast"})})
        self.assertIn("mail_lesen", self.names(bridge, "merlin"))
        for who in ("anton", "phone"):
            self.assertFalse([n for n in self.names(bridge, who) if n.startswith("mail")])
            self.assertEqual(self.call(bridge, "mail_liste", who=who, konto="podcast"), ("unknown tool", None))
            self.assertFalse([t for t in bridge.access(who) if t["group"] == "mail"])
        self.assertIn("podcast_list_episodes", self.names(bridge, "anton"))
        self.assertEqual(self.fake.commands, [])
        self.assertEqual([(t["name"], t["class"]) for t in bridge.access("merlin") if t["group"] == "mail"],
                         [("mail_liste", "foreign-read"), ("mail_lesen", "foreign-read"),
                          ("mail_verschieben", "internal-write"), ("mail_entwurf", "internal-write")])

    def test_a_limit_under_clients_does_not_take_the_mailbox_away(self):
        bridge = self.bridge(clients={"merlin": frozenset({"podcast"})})
        self.assertIn("mail_lesen", self.names(bridge, "merlin"))

    def test_without_mail_there_are_no_mail_tools(self):
        bridge = Bridge(None, log=self.logged.append)
        self.assertFalse([n for n in self.names(bridge) if n.startswith("mail")])
        self.assertEqual(self.call(bridge, "mail_liste", konto="podcast"), ("unknown tool", None))

    def test_a_connector_tool_cannot_take_the_name_of_a_mail_tool(self):
        class Clash(Connector):
            name = "clash"

            def tools(self):
                return [Tool("mail_lesen", "x", {"type": "object", "properties": {}}, lambda args: "x", "own-read")]
        with self.assertRaises(ValueError):
            self.bridge(connectors=(Clash("clash", {}, self.conf, None),))

    def test_the_log_has_no_mail_text_and_no_address(self):
        bridge = self.bridge()
        self.call(bridge, "mail_liste", konto="podcast")
        self.call(bridge, "mail_lesen", konto="podcast", id=mid(1))
        for gone in ("Sponsoring", "sponsern", "sam@", "example", "MAILBOX-PASSWORD"):
            self.assertNotIn(gone, "\n".join(self.logged))
        self.assertIn("mail_lesen: ok", "\n".join(self.logged))

    def test_the_access_report_names_the_passwords_by_name_only(self):
        paths = config.Paths(self.conf, self.root)
        found = {c.name: c.kind for c in access.credentials(paths, mail=self.mail.accounts)}
        self.assertEqual(found["mail-podcast"], "password")
        self.assertEqual(found["mailcheck"], "bearer")
        self.assertNotIn("mail-podcast", {c.name for c in access.credentials(paths)})
        report = access.report("bachman", "9.9.9", self.bridge(), {}, access.credentials(paths, mail=self.mail.accounts), NOW)
        for secret in SECRETS:
            self.assertNotIn(secret, str(report))


class ConfigTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name)
        self.conf = self.home / "bachman"
        self.conf.mkdir()
        (self.conf / "token-merlin").write_text("m" * 40)

    def load(self, text):
        (self.conf / "config.toml").write_text(text)
        return config.load_mail(self.conf / "config.toml", self.conf)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        env = {"XDG_CONFIG_HOME": str(self.home), "XDG_STATE_HOME": str(self.home)}
        with mock.patch.dict("os.environ", env), mock.patch("sys.argv", ["bachman", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main()
        return code, out.getvalue(), err.getvalue()

    def test_without_the_section_mail_is_off(self):
        self.assertIsNone(self.load(""))
        self.assertIsNone(self.load('[mailcheck]\nurl = "http://127.0.0.1:8768/mcp"\n'))

    def test_mailboxes_and_the_check(self):
        accounts, check = self.load(CONFIG)
        self.assertEqual(accounts["podcast"].folders, ("INBOX", "Sponsoren"))
        self.assertEqual(accounts["podcast"].password_file, self.conf / "mail-podcast.password")
        self.assertEqual(check.token_file, self.conf / "mailcheck.token")

    def test_no_mail_without_a_check_and_other_errors(self):
        for text, expected in ((CONFIG.split("[mailcheck]")[0], "needs \\[mailcheck\\]"),
                               (CONFIG.replace('"INBOX", "Sponsoren"', '"INBOX", "Trash"'), "trash folder"),
                               (CONFIG.replace("127.0.0.1", "gregory.example.org"), "on this machine")):
            with self.subTest(expected=expected), self.assertRaisesRegex(config.ConfigError, expected):
                self.load(text)

    def test_config_check_names_the_mailboxes(self):
        (self.conf / "config.toml").write_text(CONFIG)
        code, out, err = self.run_cli("config-check")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("mail: podcast, access report off)", out)
        for secret in SECRETS:
            self.assertNotIn(secret, out)
        (self.conf / "config.toml").write_text(CONFIG + '[clients.merlin]\ntools = ["podcast", "mail"]\n')
        code, out, err = self.run_cli("config-check")
        self.assertEqual(code, 1)
        self.assertIn("names unknown tool groups: mail", err)   # a mailbox is not given through [clients]
        (self.conf / "config.toml").write_text(CONFIG.replace('clients = ["merlin"]\n', ""))
        code, out, err = self.run_cli("config-check")
        self.assertEqual(code, 1)
        self.assertIn("clients must name the chat clients", err)


if __name__ == "__main__":
    unittest.main()
