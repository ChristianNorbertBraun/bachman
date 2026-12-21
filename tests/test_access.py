import contextlib
import datetime as dt
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bachman import __main__ as cli
from bachman import access, config
from bachman.bridge import ACCESS, BUILTIN, Bridge
from bachman.connectors import Connector, Tool, registry
from bachman.connectors.discord import DiscordConnector
from bachman.connectors.trello import TrelloConnector

NOW = dt.datetime(2026, 12, 14, 8, 0, 0, tzinfo=dt.timezone.utc)
SECRETS = ("DC-SECRET", "SPKEY-SECRET", "REFRESH-SECRET", "EXPERT-SECRET", "TRELLO-KEY-SECRET", "TRELLO-TOKEN-SECRET",
           "DISCORD-SECRET", "CLIENT-TOKEN-SECRET")
BOARD, CHANNEL = "abc12345", "123456789012345678"   # ids from the private config: they must not leak either


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.paths = config.Paths(root / "conf", root / "state")
        self.out = root / "out"
        for d in (self.paths.conf, self.out):
            d.mkdir()

    def put(self, relative: str, text: str) -> Path:
        path = self.paths.conf / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n")
        return path

    def set_up_everything(self):
        self.put("spotify/sp_dc", "DC-SECRET")
        self.put("spotify/sp_key", "SPKEY-SECRET")
        self.put("google/token.json", json.dumps({"refresh_token": "REFRESH-SECRET", "scopes": [
            "https://www.googleapis.com/auth/youtube.force-ssl", "https://www.googleapis.com/auth/documents"]}))
        self.put("expert/token", "EXPERT-SECRET")
        self.put("trello/key", "TRELLO-KEY-SECRET")
        self.put("trello/token", "TRELLO-TOKEN-SECRET")
        self.put("discord/token", "DISCORD-SECRET")
        for client in ("merlin", "anton"):
            self.put(f"token-{client}", "CLIENT-TOKEN-SECRET" * 3 + f"-{client}")  # each client its own

    def connectors(self, write=True):
        return (TrelloConnector({"board": f"https://trello.com/b/{BOARD}/x", "write": write}, self.paths.conf / "trello", None, "trello"),
                DiscordConnector({"channel": CHANNEL, "write": write}, self.paths.conf / "discord", None, "discord"))

    def report(self, clients=None, write=True, expert=True):
        loaded = self.connectors(write)
        bridge = Bridge(None, log=lambda *_: None, connectors=loaded, clients=clients)
        return access.report("bachman", "9.9.9", bridge, self.paths.token_files(),
                             access.credentials(self.paths, loaded, expert=expert), NOW)


class ClassTests(Base):
    def test_every_built_in_tool_has_a_class(self):
        self.assertEqual(set(ACCESS), set(BUILTIN))
        self.assertLessEqual(set(ACCESS.values()), set(access.CLASSES))

    def test_every_connector_tool_has_a_class_that_fits_its_writes_flag(self):
        for kind, cls in registry().items():
            connector = cls({"channel": CHANNEL, "write": True}, self.paths.conf / kind, None, kind)
            for tool in connector.tools():
                with self.subTest(tool=tool.name):
                    self.assertIn(tool.access, access.CLASSES)
                    self.assertEqual(tool.writes, tool.access.endswith("-write"))
            self.assertTrue(cls.credential_kind and cls.credential_files, kind)

    def test_a_connector_tool_without_a_fitting_class_is_refused(self):
        for tool in (Tool("x_read", "d", {}, lambda a: "", access=""),
                     Tool("x_read", "d", {}, lambda a: "", access="internal-write"),
                     Tool("x_write", "d", {}, lambda a: "", writes=True, access="own-read")):
            class Broken(Connector):
                name = "broken"

                def all_tools(self, tool=tool):
                    return [tool]

            with self.subTest(tool=tool), self.assertRaises(ValueError):
                Broken({"write": True}, self.paths.conf, None).tools()


class ReportTests(Base):
    def tools(self, report, client):
        return {t["name"]: (t["group"], t["class"]) for c in report["clients"] if c["name"] == client for t in c["tools"]}

    def test_a_client_that_is_not_limited_gets_every_tool_with_its_class(self):
        self.set_up_everything()
        report = self.report()
        self.assertEqual((report["schema"], report["service"], report["version"], report["written"]),
                         (1, "bachman", "9.9.9", "2026-12-14T08:00:00Z"))
        self.assertEqual([c["name"] for c in report["clients"]], ["anton", "merlin"])
        merlin = self.tools(report, "merlin")
        self.assertEqual(len(merlin), len(BUILTIN) + 6 + 2)
        self.assertEqual(merlin["podcast_schedule_spotify"], ("podcast", "outward-write"))
        self.assertEqual(merlin["bachman_update_check"], ("bachman", "own-read"))
        self.assertEqual(merlin["trello_move_card"], ("trello", "internal-write"))
        self.assertEqual(merlin["discord_get_channel"], ("discord", "foreign-read"))
        self.assertEqual(merlin["discord_create_thread"], ("discord", "outward-write"))

    def test_the_report_follows_the_client_limits_and_the_write_switch(self):
        self.set_up_everything()
        report = self.report(clients={"anton": frozenset({"trello"})}, write=False)
        self.assertEqual(sorted(self.tools(report, "anton")), ["trello_get_board", "trello_get_card"])
        merlin = self.tools(report, "merlin")
        self.assertIn("podcast_list_episodes", merlin)
        self.assertNotIn("trello_move_card", merlin)        # write = false: the tool does not exist
        self.assertNotIn("discord_create_thread", merlin)

    def test_credentials_are_named_but_never_shown(self):
        self.set_up_everything()
        os.utime(self.paths.conf / "trello/token", (0, dt.datetime(2026, 10, 11, 12, tzinfo=dt.timezone.utc).timestamp()))
        os.utime(self.paths.conf / "trello/key", (0, dt.datetime(2026, 9, 1, 12, tzinfo=dt.timezone.utc).timestamp()))
        report = self.report()
        by_name = {c["name"]: c for c in report["credentials"]}
        self.assertEqual(sorted(by_name), ["discord", "expert", "google", "spotify", "trello"])
        self.assertEqual(by_name["trello"], {"name": "trello", "kind": "api-key", "present": True, "changed": "2026-10-11",
                                             "scopes": []})
        self.assertEqual((by_name["google"]["kind"], by_name["google"]["scopes"]), ("oauth", ["documents", "youtube.force-ssl"]))
        text = json.dumps(report)
        for marker in SECRETS + (BOARD, CHANNEL, str(self.paths.conf), "token-merlin"):
            with self.subTest(marker=marker):
                self.assertNotIn(marker, text)

    def test_the_scopes_are_those_of_the_stored_sign_in(self):
        self.set_up_everything()
        scopes = lambda: {c["name"]: c for c in self.report()["credentials"]}["google"]["scopes"]  # noqa: E731
        self.put("google/token.json", json.dumps({"refresh_token": "REFRESH-SECRET",
                                                  "scopes": ["https://www.googleapis.com/auth/documents", "bad scope", 7]}))
        self.assertEqual(scopes(), ["documents"])   # an older sign-in with fewer scopes is not shown as more
        self.put("google/token.json", "not json REFRESH-SECRET")
        self.assertEqual(scopes(), [])
        self.assertNotIn("REFRESH-SECRET", json.dumps(self.report()))

    def test_the_report_lists_exactly_what_the_bridge_offers_each_client(self):
        self.set_up_everything()
        for clients, write in ((None, True), ({"anton": frozenset({"trello", "podcast"}), "merlin": frozenset()}, False)):
            loaded = self.connectors(write)
            bridge = Bridge(None, log=lambda *_: None, connectors=loaded, clients=clients)
            report = access.report("bachman", "9.9.9", bridge, self.paths.token_files(), [], NOW)
            for client in report["clients"]:
                listed = bridge.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, client["name"])["result"]["tools"]
                with self.subTest(client=client["name"], limited=clients is not None):
                    self.assertEqual([t["name"] for t in client["tools"]], [t["name"] for t in listed])

    def test_a_missing_credential_is_reported_as_missing(self):
        self.put("token-merlin", "CLIENT-TOKEN-SECRET" * 3)
        self.put("trello/key", "TRELLO-KEY-SECRET")           # the token file is missing: not present
        report = self.report(expert=False)
        by_name = {c["name"]: c for c in report["credentials"]}
        self.assertNotIn("expert", by_name)
        for name in ("spotify", "google", "trello", "discord"):
            with self.subTest(name=name):
                self.assertEqual((by_name[name]["present"], by_name[name]["changed"]), (False, None))
        self.assertRegex(report["clients"][0]["token_changed"], r"^\d{4}-\d\d-\d\d$")


class WriteTests(Base):
    def test_the_file_is_replaced_in_one_step_and_readable_by_everyone(self):
        (self.out / "bachman.json").write_text("old")
        target = access.write({"schema": 1, "service": "bachman", "note": "Grüße"}, self.out, "bachman")
        self.assertEqual(json.loads(target.read_text()), {"schema": 1, "service": "bachman", "note": "Grüße"})
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)
        self.assertEqual([p.name for p in self.out.iterdir()], ["bachman.json"])   # no temporary file is left

    def test_a_failure_leaves_no_temporary_file(self):
        with self.assertRaises(TypeError):
            access.write({"bad": object()}, self.out, "bachman")
        self.assertEqual(list(self.out.iterdir()), [])


class ConfigTests(Base):
    def load(self, text):
        self.paths.config.write_text(text)
        return config.load_access(self.paths.config)

    def test_the_section_is_optional_and_checked(self):
        self.assertIsNone(self.load(""))
        self.assertEqual(self.load('[access]\ndir = "/srv/agent-access"'), config.AccessConfig(Path("/srv/agent-access"), "bachman"))
        self.assertEqual(self.load('[access]\ndir = "/x"\nname = "bachman-2"').name, "bachman-2")
        for bad in ('access = 1', '[access]', '[access]\ndir = "relative"', '[access]\ndir = 3',
                    '[access]\ndir = "/x"\nname = "../etc"', '[access]\ndir = "/x"\nname = "A"'):
            with self.subTest(bad=bad), self.assertRaises(config.ConfigError):
                self.load(bad)


class PublishTests(Base):
    def publish(self, text):
        self.set_up_everything()
        self.paths.config.write_text(text)
        loaded = self.connectors()
        bridge = Bridge(None, log=lambda *_: None, connectors=loaded)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cli._publish_access(self.paths, bridge, loaded)
        return err.getvalue()

    def test_the_report_is_written_when_the_section_is_there(self):
        self.assertEqual(self.publish(f'[access]\ndir = "{self.out}"'), "")
        report = json.loads((self.out / "bachman.json").read_text())
        self.assertEqual((report["service"], [c["name"] for c in report["clients"]]), ("bachman", ["anton", "merlin"]))
        self.assertEqual({c["name"] for c in report["credentials"]}, {"spotify", "google", "trello", "discord"})

    def test_nothing_is_written_without_the_section(self):
        self.assertEqual(self.publish(""), "")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_a_directory_that_cannot_be_written_is_said_and_does_not_stop_the_service(self):
        message = self.publish(f'[access]\ndir = "{self.out}/missing"')
        self.assertEqual(message, "access report not written: FileNotFoundError\n")
        self.assertNotIn(str(self.out), message)

    def test_no_failure_stops_the_service(self):
        self.assertEqual(self.publish('[access]\ndir = "relative"'), "access report not written: ConfigError\n")
        with mock.patch.object(Bridge, "access", side_effect=KeyError("a tool without a class")):
            self.assertEqual(self.publish(f'[access]\ndir = "{self.out}"'), "access report not written: KeyError\n")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_the_command_prints_what_the_service_writes(self):
        from bachman import connectors

        self.set_up_everything()
        self.paths.config.write_text(f'[access]\ndir = "{self.out}"\n[connectors.trello]\nwrite = true\n'
                                     f'[connectors.discord]\nchannel = "{CHANNEL}"\n[clients.anton]\ntools = ["trello"]\n')
        loaded = tuple(connectors.load(config.load_connector_tables(self.paths.config), self.paths.conf, None))
        serving = Bridge(None, log=lambda *_: None, connectors=loaded, clients=config.load_clients(self.paths.config))
        cli._publish_access(self.paths, serving, loaded)   # what `serve` does after it built its bridge
        written = json.loads((self.out / "bachman.json").read_text())
        out = io.StringIO()
        with mock.patch.object(config.Paths, "default", return_value=self.paths), contextlib.redirect_stdout(out):
            self.assertEqual(cli.cmd_access(None), 0)
        printed = json.loads(out.getvalue())
        for report in (written, printed):
            report.pop("written")
        self.assertEqual(printed, written)
        self.assertEqual([t["name"] for t in printed["clients"][0]["tools"]],
                         ["trello_get_board", "trello_get_card", "trello_create_card", "trello_move_card",
                          "trello_update_card", "trello_add_comment"])

    def test_config_check_says_whether_the_report_is_on(self):
        self.set_up_everything()
        with mock.patch.object(config.Paths, "default", return_value=self.paths):
            for text, said in (("", "access report off)"), (f'[access]\ndir = "{self.out}"', "access report on)")):
                self.paths.config.write_text(text)
                out = io.StringIO()
                with self.subTest(text=text), contextlib.redirect_stdout(out):
                    self.assertEqual(cli.cmd_config_check(None), 0)
                self.assertIn(said, out.getvalue())
        self.assertEqual(list(self.out.iterdir()), [])   # the check never writes the report


if __name__ == "__main__":
    unittest.main()
