"""Broker tests: sqlguard, configuration, integration (pipe + MCP over HTTP + audit).
Run:  .venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from mcp_ssms_broker.broker import Broker
from mcp_ssms_broker.config import ConfigStore, parse_config
from mcp_ssms_broker.server import run_server
from mcp_ssms_broker.sqlguard import check_destructive, check_readonly
from tests import fake_ssms

ALLOW = ("sp_help", "sp_who")


class TrimTests(unittest.TestCase):
    def test_total_cap(self):
        from mcp_ssms_broker.tools import _trim
        res = {"resultSets": [{"rows": [["x" * 100] for _ in range(50)]}, {"rows": [["y" * 100] for _ in range(50)]}]}
        _trim(res, 1000, 4000, 2000)
        n = sum(len(rs["rows"]) for rs in res["resultSets"])
        self.assertLess(n, 25)
        self.assertTrue(res["resultSets"][0].get("truncatedByChars"))


class GuardTests(unittest.TestCase):
    def ok(self, s):
        r = check_readonly(s, ALLOW)
        self.assertTrue(r.ok, f"{s!r}: {r.reason}")

    def bad(self, s):
        r = check_readonly(s, ALLOW)
        self.assertFalse(r.ok, f"{s!r} should have been rejected")

    def test_allowed(self):
        for s in ["SELECT 1", "select * from dbo.t where a = 'delete from x'", "WITH c AS (SELECT 1 a) SELECT * FROM c",
                  "SELECT 1; SELECT 2", "-- insert\nSELECT 1", "/* drop table x */ SELECT 1", "SELECT [update] FROM [delete].[drop]",
                  "DECLARE @a int = 1; SELECT @a", "USE master; SELECT 1", "EXEC sp_help 'dbo.t'", "exec dbo.sp_who", "SELECT 1\nGO\nSELECT 2",
                  "SET NOCOUNT ON; SELECT 1", "IF 1=1 BEGIN SELECT 1 END"]:
            self.ok(s)

    def test_blocked(self):
        for s in ["INSERT INTO t VALUES (1)", "UPDATE t SET a=1", "DELETE FROM t", "SELECT * INTO #t FROM x", "DROP TABLE t", "TRUNCATE TABLE t",
                  "EXEC sp_configure 'x'", "EXEC('delete from t')", "EXEC (@sql)", "EXEC xp_cmdshell 'dir'", "EXECUTE AS USER = 'x'",
                  "SELECT 1; DELETE FROM t", "SELECT 1\nGO\nDROP TABLE t", "CREATE TABLE #t (a int)", "MERGE t USING s ON 1=1 WHEN MATCHED THEN DELETE;",
                  "SELECT * FROM OPENROWSET('x','y','z')", "WAITFOR DELAY '00:00:10'", "BACKUP DATABASE x TO DISK='y'", "", "   ", "GRANT SELECT ON t TO u",
                  "ALTER TABLE t ADD c int", "DBCC CHECKDB", "/* x */ UPDATE t SET a=1", "sELeCt 1; uPdAtE t set a=1", "KILL 55", "EXEC @r = sp_help"]:
            self.bad(s)


class DestructiveTests(unittest.TestCase):
    def test_blocked(self):
        for q in ["DROP TABLE t", "truncate table t", "DELETE FROM t", "DELETE t", "UPDATE t SET a=1", "DELETE FROM t WHERE 1=1", "UPDATE t SET a=1 WHERE 1 = 1",
                  "DELETE FROM t\nSELECT 1 WHERE 1=0", "EXEC('drop table t')", "EXEC (@s)", "EXEC sp_executesql @s", "EXEC xp_cmdshell 'dir'", "ALTER TABLE t DROP COLUMN c",
                  "MERGE t USING s ON 1=1 WHEN MATCHED THEN DELETE;", "SHUTDOWN", "KILL 55", "SELECT 1; DROP TABLE t", "/*x*/ DELETE FROM t", "BACKUP DATABASE x TO DISK='y'",
                  "GRANT SELECT ON t TO u", "EXEC sp_rename 'a','b'", "DBCC SHRINKDATABASE(x)", "DELETE FROM t WHERE a IN (SELECT 1) OR 1=1\nDELETE FROM u"]:
            r = check_destructive(q)
            if q.endswith("OR 1=1\nDELETE FROM u"):
                self.assertFalse(r.ok, q)  # drugi DELETE nima WHERE
            else:
                self.assertFalse(r.ok, f"{q!r} should have been rejected")

    def test_allowed(self):
        for q in ["SELECT 1", "INSERT INTO t VALUES (1)", "UPDATE t SET a=1 WHERE id=5", "DELETE FROM t WHERE id=5", "DELETE TOP (10) FROM t WHERE x < 3",
                  "UPDATE t SET a=(SELECT 1) FROM t JOIN u ON 1=1 WHERE t.id=2", "CREATE TABLE #t (a int)", "SELECT * INTO #t FROM x", "UPDATE STATISTICS t",
                  "SELECT 'drop table x', [drop] FROM t", "-- DELETE FROM t\nSELECT 1", "EXEC dbo.my_proc 1", "DELETE FROM t WHERE id=1; DELETE FROM u WHERE id=2"]:
            r = check_destructive(q)
            self.assertTrue(r.ok, f"{q!r}: {r.reason}")


class ConfigTests(unittest.TestCase):
    def test_rules_and_modes(self):
        c = parse_config({"execute": "readonly", "rules": [{"server": "*test*", "database": "*", "execute": "full"}, {"server": "prod-*", "execute": "off"}]})
        self.assertEqual(c.effective_mode("SQL-TEST-1", "db")[0], "full")
        self.assertEqual(c.effective_mode("prod-1", "x")[0], "off")
        self.assertEqual(c.effective_mode("other", "x")[0], "readonly")
        with self.assertRaises(ValueError):
            parse_config({"execute": "yes"})
        with self.assertRaises(ValueError):
            parse_config({"rules": [{"execute": "bad"}]})


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class GuideTests(unittest.TestCase):
    def test_help_topics(self):
        from mcp_ssms_broker import guide
        self.assertIn("list_instances", guide.text(None)["text"])
        self.assertIn("readonly", guide.text("execution")["text"])
        self.assertIn("## safety", guide.text("all")["text"])
        self.assertIn("error", guide.text("nope"))


class UpdateTests(unittest.TestCase):
    def test_check_and_install_guards(self):
        from unittest import mock
        from mcp_ssms_broker import update
        self.assertFalse(update.check("")["configured"])
        self.assertFalse(update.check("not a repo")["configured"])
        fake = mock.MagicMock()
        fake.__enter__.return_value = fake
        fake.read.return_value = json.dumps({"tag_name": "v99.0.0", "html_url": "u", "assets": [{"name": "a.zip"}]}).encode()
        with mock.patch("urllib.request.urlopen", return_value=fake):
            r = update.check("o/r")
        self.assertTrue(r["updateAvailable"] and r["latest"] == "99.0.0")
        # installing: invalid repo / missing script are refused, nothing is started
        with mock.patch("subprocess.run") as run:
            self.assertIn("update.repo", update.install("", Path("."), False))
            self.assertIn("not found", update.install("o/r", Path(tempfile.gettempdir()) / "no-such-dir", False))
            run.assert_not_called()

    def test_config_flag(self):
        self.assertFalse(parse_config({}).update_allow_install)
        self.assertTrue(parse_config({"update": {"allowInstall": True}}).update_allow_install)


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.port = free_port()
        self.pipe = "mcp-ssms-test-" + uuid.uuid4().hex[:8]
        self.cfg_path = d / "config.json"
        self.write_cfg({"execute": "readonly"})
        self.token = "tok-" + uuid.uuid4().hex
        os.environ["MCP_SSMS_PIPE_KEY_FILE"] = str(d / "pipe.key")
        self.store = ConfigStore(self.cfg_path)
        self.broker = Broker(self.store)
        self.stop = asyncio.Event()
        self.task = asyncio.create_task(run_server(self.broker, self.token, self.stop))
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    break
            except OSError:
                await asyncio.sleep(0.1)
        self.url = f"http://127.0.0.1:{self.port}/mcp"
        self.pipe_path = "\\\\.\\pipe\\" + self.pipe

    def write_cfg(self, extra: dict):
        base = {"listen": {"host": "127.0.0.1", "port": self.port}, "pipeName": self.pipe, "logDir": str(Path(self.tmp.name) / "logs")}
        self.cfg_path.write_text(json.dumps({**base, **extra}), encoding="utf-8")

    async def asyncTearDown(self):
        self.stop.set()
        await asyncio.wait_for(self.task, 10)
        self.tmp.cleanup()

    async def tool(self, name: str, args: dict | None = None, token: str | None = None):
        async with streamablehttp_client(self.url, headers={"Authorization": f"Bearer {token or self.token}"}) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                res = await s.call_tool(name, args or {})
                text = res.content[0].text if res.content else ""
                return res.isError, text

    async def test_safeguards(self):
        a = await fake_ssms.connect(self.pipe_path, 1111, label="")
        # 1) destructive commands are rejected even in full mode
        self.write_cfg({"execute": "full"})
        for q in ["DROP TABLE t", "DELETE FROM t", "UPDATE t SET a=1"]:
            err, text = await self.tool("execute", {"instance": "1111", "tab": "t2", "code": q})
            self.assertTrue(err, q)
            self.assertIn("destructive", text)
        self.assertNotEqual(a.tabs["t2"]["code"], "DROP TABLE t", "rejected code must not be written")
        err, text = await self.tool("execute", {"instance": "1111", "tab": "t2", "code": "INSERT INTO t VALUES (1)"})
        self.assertFalse(err, text)
        # ... also the tab content without 'code'
        a.tabs["t1"]["code"] = "TRUNCATE TABLE t"
        err, text = await self.tool("execute", {"instance": "1111", "tab": "t1"})
        self.assertTrue(err)
        # the safeguard can be turned off in config.json (the user's decision)
        self.write_cfg({"execute": "full", "safety": {"blockDestructive": False, "destructiveInEditor": "allow"}})
        err, text = await self.tool("execute", {"instance": "1111", "tab": "t2", "code": "DELETE FROM t"})
        self.assertFalse(err, text)
        # 2) neverExecute: F5 is never executed, not even with a full rule
        executed = []
        orig = a.handlers.get("execute") if hasattr(a, "handlers") else None
        self.write_cfg({"execute": "full", "rules": [{"server": "*", "execute": "full"}], "safety": {"neverExecute": True, "blockDestructive": False}})
        before = dict(a.tabs["t2"])
        err, text = await self.tool("execute", {"instance": "1111", "tab": "t2", "code": "SELECT 1"})
        self.assertTrue(err)
        self.assertIn("disabled", text)
        self.assertEqual(a.tabs["t2"], before, "with neverExecute the code must not be written at all")
        err, text = await self.tool("get_settings")
        self.assertFalse(err, text)
        self.assertIn('"off"', text)
        lines = [json.loads(l) for l in (Path(self.tmp.name) / "logs" / "commands.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(l.get("decision") == "blocked-destructive" for l in lines))
        self.assertTrue(any(l.get("decision") == "blocked-never" for l in lines))
        a.transport.close()

    async def test_registered_servers(self):
        a = await fake_ssms.connect(self.pipe_path, 1111, label="")
        for _ in range(50):
            if self.broker.registry.instances:
                break
            await asyncio.sleep(0.1)
        err, text = await self.tool("list_registered_servers", {"instance": "1111"})
        self.assertFalse(err, text)
        self.assertIn("Production", text)
        self.assertNotIn("password", text.lower())
        err, text = await self.tool("new_tab", {"instance": "1111", "name": "r1", "registered_server": "Production\\Prod"})
        self.assertFalse(err, text)
        self.assertEqual(a.tabs[max(a.tabs)]["server"], "srv-prod")
        err, text = await self.tool("new_tab", {"instance": "1111", "registered_server": "nope"})
        self.assertTrue(err)
        err, text = await self.tool("new_tab", {"instance": "1111", "registered_server": "Test", "trust_server_certificate": True})
        self.assertTrue(err)
        self.assertIn("allowTrustCertificate", text)
        err, text = await self.tool("connect_object_explorer", {"instance": "1111", "registered_server": "Production\\Prod"})
        self.assertFalse(err, text)
        self.assertIn("srv-prod", text)
        # patterns restrict
        self.write_cfg({"registeredServers": {"patterns": ["Test"]}})
        err, text = await self.tool("new_tab", {"instance": "1111", "registered_server": "srv-prod"})
        self.assertTrue(err)
        self.assertIn("allowed list", text)
        err, text = await self.tool("list_registered_servers", {"instance": "1111"})
        self.assertNotIn("Prod", text.replace("Production", "") if False else text.split("connectAllowed")[0].replace("srv-test", ""))
        # allow=false
        self.write_cfg({"registeredServers": {"allow": False}})
        err, text = await self.tool("new_tab", {"instance": "1111", "registered_server": "Test"})
        self.assertTrue(err)
        err, text = await self.tool("connect_object_explorer", {"instance": "1111", "registered_server": "Test"})
        self.assertTrue(err)
        a.transport.close()

    async def test_pipe_key_and_token(self):
        # wrong pipe key: hello is rejected
        with self.assertRaises(RuntimeError):
            await fake_ssms.connect(self.pipe_path, 2222, label="", key="wrong")
        self.assertFalse(self.broker.registry.instances)
        a = await fake_ssms.connect(self.pipe_path, 1111, label="")
        for _ in range(50):
            if self.broker.registry.instances:
                break
            await asyncio.sleep(0.1)
        self.assertEqual(list(self.broker.registry.instances), ["1111"])
        err, text = await self.tool("list_instances")
        self.assertFalse(err, text)
        # token rotation: the old one stops working, the new one works
        old = self.token
        self.broker.tokens = type(self.broker.tokens)(self.cfg_path.parent / ".env")
        t1 = self.broker.tokens.get()
        t2 = self.broker.tokens.rotate()
        self.assertNotEqual(t1, t2)
        with self.assertRaises(BaseException):
            await self.tool("list_instances", token=old)
        err, text = await self.tool("list_instances", token=t2)
        self.assertFalse(err, text)
        a.transport.close()

    async def test_extras(self):
        a = await fake_ssms.connect(self.pipe_path, 1111, label="")
        self.write_cfg({"execute": "full"})
        # execute with plan and client statistics; options are restored after execution
        err, text = await self.tool("execute", {"instance": "1111", "tab": "t2", "code": "SELECT 1", "include_plan": True, "include_client_statistics": True})
        self.assertFalse(err, text)
        self.assertIn("ShowPlanXML", text)
        self.assertIn("Trial 1", text)
        self.assertFalse(a.tabs["t2"].get("plan"))
        self.assertFalse(a.tabs["t2"].get("stats"))
        err, text = await self.tool("estimated_plan", {"instance": "1111", "tab": "t2", "code": "SELECT 2"})
        self.assertFalse(err, text)
        self.assertIn("estimated", text)
        err, text = await self.tool("set_execution_options", {"instance": "1111", "tab": "t2", "actual_plan": True})
        self.assertFalse(err, text)
        self.assertTrue(a.tabs["t2"]["plan"])
        # zapiranje: umazan tab zahteva discard
        a.tabs["t2"]["dirty"] = True
        err, text = await self.tool("close_tab", {"instance": "1111", "tab": "t2"})
        self.assertTrue(err)
        err, text = await self.tool("close_tab", {"instance": "1111", "tab": "t2", "discard_changes": True})
        self.assertFalse(err, text)
        self.assertNotIn("t2", a.tabs)
        self.write_cfg({"safety": {"allowCloseTabs": False}})
        err, text = await self.tool("close_tab", {"instance": "1111", "tab": "t1"})
        self.assertTrue(err)
        self.assertIn("allowCloseTabs", text)
        # files: disabled by default
        d = Path(self.tmp.name) / "sql"
        d.mkdir()
        (d / "a.sql").write_text("SELECT 42", encoding="utf-8")
        err, text = await self.tool("open_file", {"instance": "1111", "path": str(d / "a.sql")})
        self.assertTrue(err)
        self.assertIn("allowedDirs", text)
        self.write_cfg({"files": {"allowedDirs": [str(d)]}})
        err, text = await self.tool("open_file", {"instance": "1111", "path": str(d / "a.sql")})
        self.assertFalse(err, text)
        self.assertTrue(any(t["code"] == "SELECT 42" for t in a.tabs.values()))
        err, text = await self.tool("open_file", {"instance": "1111", "path": str(d / "a.sql"), "bind": True})
        self.assertFalse(err, text)
        self.assertIn('"bound": true', text)
        self.assertTrue(any(t.get("file") and os.path.samefile(t["file"], d / "a.sql") for t in a.tabs.values()))
        err, text = await self.tool("open_file", {"instance": "1111", "path": str(d / "a.sql"), "bind": True, "name": "x"})
        self.assertTrue(err)
        err, text = await self.tool("open_file", {"instance": "1111", "path": str(d / ".." / "x.sql")})
        self.assertTrue(err)
        err, text = await self.tool("open_file", {"instance": "1111", "path": str(d / "a.txt")})
        self.assertTrue(err)
        err, text = await self.tool("save_tab", {"instance": "1111", "tab": "t1", "path": str(d / "a.sql")})
        self.assertTrue(err)
        self.assertIn("already exists", text)
        err, text = await self.tool("save_tab", {"instance": "1111", "tab": "t1", "path": str(d / "b.sql")})
        self.assertFalse(err, text)
        self.assertEqual(a.saved, str(d / "b.sql"))
        err, text = await self.tool("save_tab", {"instance": "1111", "tab": "t1", "path": str(Path(self.tmp.name) / "evil.sql")})
        self.assertTrue(err)
        a.transport.close()

    async def test_about(self):
        a = await fake_ssms.connect(self.pipe_path, 1111, label="")
        for _ in range(50):
            if self.broker.registry.instances:
                break
            await asyncio.sleep(0.1)
        err, text = await self.tool("about")
        self.assertFalse(err, text)
        self.assertIn("brokerVersion", text)
        self.assertIn("extUpToDate", text)
        self.assertNotIn(self.token, text)
        err, text = await self.tool("get_version")
        self.assertFalse(err, text)
        d = json.loads(text)
        from mcp_ssms_broker import EXPECTED_VSIX, __version__
        self.assertEqual(d["brokerVersion"], __version__)
        self.assertEqual(d["expectedExtensionVersion"], EXPECTED_VSIX)
        self.assertEqual(len(d["instances"]), 1)
        self.assertIn("installedExtension", d)
        a.transport.close()

    def test_extension_status(self):
        from unittest import mock
        from mcp_ssms_broker import EXPECTED_VSIX, update
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            with mock.patch("mcp_ssms_broker.about.installed_extensions", return_value=[{"hive": "21.0_x", "version": EXPECTED_VSIX}, {"hive": "22.0_y", "version": "0.0.1"}]):
                s = update.extension_status(base)
                self.assertTrue(s["needsInstall"])
                self.assertIsNone(s["package"])
                ok, err = update.install_extension(base, False)
                self.assertFalse(ok)
                self.assertIn("not found", err)
            (base / "dist").mkdir()
            (base / "dist" / "SsmsMcp.vsix").write_bytes(b"x")
            with mock.patch("mcp_ssms_broker.about.installed_extensions", return_value=[{"hive": "22.0_y", "version": EXPECTED_VSIX}]):
                s = update.extension_status(base)
                self.assertFalse(s["needsInstall"])
                self.assertTrue(s["package"])

    def test_version_compare(self):
        from mcp_ssms_broker.about import same_version
        self.assertTrue(same_version("0.3.15.0", "0.3.15"))
        self.assertFalse(same_version("0.3.1", "0.3.15"))
        self.assertFalse(same_version("", "0.3.15"))

    async def test_stop_ssms(self):
        from unittest import mock
        from mcp_ssms_broker import launcher
        a = await fake_ssms.connect(self.pipe_path, 1111, label="")
        for _ in range(50):
            if self.broker.registry.instances:
                break
            await asyncio.sleep(0.1)
        a.tabs["t2"]["dirty"] = True
        a.tabs["t2"]["code"] = "SELECT 'my work'"
        # pid 1111 is fictitious: prevent a real taskkill
        state = {"alive": True, "closed": []}

        def fake_close(pid, force):
            state["closed"].append((pid, force))
            state["alive"] = False

        with mock.patch.object(launcher, "close_pid", fake_close), mock.patch.object(launcher, "pid_alive", lambda pid: state["alive"]):
            err, text = await self.tool("stop_ssms", {"instance": "1111"})
            self.assertTrue(err)
            self.assertIn("Unsaved tabs", text)
            self.assertEqual(state["closed"], [])
            err, text = await self.tool("stop_ssms", {"instance": "1111", "discard_changes": True})
            self.assertFalse(err, text)
            self.assertIn('"stopped": true', text.replace('"stopped":true', '"stopped": true'))
            self.assertEqual(state["closed"], [(1111, False)])
        backups = list(Path(self.broker.cfg.log_dir).glob("tab-backups/*/*.sql"))
        self.assertEqual(len(backups), 1)
        self.assertIn("my work", backups[0].read_text(encoding="utf-8"))
        self.assertNotIn("t2", a.tabs)
        a.transport.close()

    async def test_modal(self):
        a = await fake_ssms.connect(self.pipe_path, 1111, label="")
        for _ in range(50):
            if self.broker.registry.instances:
                break
            await asyncio.sleep(0.1)
        self.write_cfg({"execute": "full"})
        err, text = await self.tool("get_modal_state", {"instance": "1111"})
        self.assertFalse(err, text)
        self.assertIn('"modal": false', text)
        a.modal_windows = [{"title": "Connect to Server", "class": "#32770", "text": "certificate chain not trusted", "buttons": ["OK"], "enabled": True, "ours": False}]
        err, text = await self.tool("set_code", {"instance": "1111", "tab": "t2" if "t2" in a.tabs else "t1", "code": "SELECT 1"})
        self.assertTrue(err)
        self.assertIn("modal window", text)
        err, text = await self.tool("get_modal_state", {"instance": "1111"})
        self.assertIn("certificate", text)
        # reading is allowed
        err, text = await self.tool("list_tabs", {"instance": "1111"})
        self.assertFalse(err, text)
        # our own confirmation dialog does not count
        a.modal_windows[0]["ours"] = True
        err, text = await self.tool("list_tabs", {"instance": "1111"})
        self.assertFalse(err, text)
        a.transport.close()

    async def test_editor_guard(self):
        a = await fake_ssms.connect(self.pipe_path, 1111, label="")
        code = "DROP TABLE dbo.t"
        # block (privzeto)
        self.write_cfg({"execute": "full"})
        for tool, args in [("set_code", {"tab": "t2", "code": code}), ("append_code", {"tab": "t2", "code": code}), ("new_tab", {"code": code})]:
            err, text = await self.tool(tool, {"instance": "1111", **args})
            self.assertTrue(err, tool)
            self.assertIn("prohibited", text)
        self.assertEqual(a.tabs["t2"]["code"], "")
        self.assertNotIn("t3", a.tabs)
        err, text = await self.tool("set_code", {"instance": "1111", "tab": "t2", "code": "SELECT 1"})
        self.assertFalse(err, text)
        # ask: the user declines
        self.write_cfg({"execute": "full", "safety": {"destructiveInEditor": "ask"}})
        a.approve = False
        err, text = await self.tool("set_code", {"instance": "1111", "tab": "t2", "code": code})
        self.assertTrue(err)
        self.assertIn("did not allow", text)
        self.assertEqual(a.tabs["t2"]["code"], "SELECT 1")
        self.assertEqual(len(a.asked), 1)
        self.assertIn("DROP TABLE", a.asked[0])
        # ask: timeout
        a.timeout = True
        err, text = await self.tool("set_code", {"instance": "1111", "tab": "t2", "code": code})
        self.assertTrue(err)
        self.assertIn("timeout", text)
        self.assertEqual(a.tabs["t2"]["code"], "SELECT 1")
        a.timeout = False
        # ask: the user allows -> written, but not executed
        a.approve = True
        err, text = await self.tool("set_code", {"instance": "1111", "tab": "t2", "code": code})
        self.assertFalse(err, text)
        self.assertEqual(a.tabs["t2"]["code"], code)
        self.assertFalse(a.tabs["t2"]["executing"])
        # harmless code does not trigger a prompt
        n = len(a.asked)
        err, text = await self.tool("set_code", {"instance": "1111", "tab": "t2", "code": "SELECT 2"})
        self.assertFalse(err, text)
        self.assertEqual(len(a.asked), n)
        # allow
        self.write_cfg({"execute": "full", "safety": {"destructiveInEditor": "allow"}})
        err, text = await self.tool("append_code", {"instance": "1111", "tab": "t2", "code": "\nTRUNCATE TABLE t"})
        self.assertFalse(err, text)
        # neveljavna vrednost se zavrne
        self.write_cfg({"execute": "full", "safety": {"destructiveInEditor": "x"}})
        await asyncio.sleep(0.05)
        self.assertEqual(self.broker.cfg.destructive_in_editor, "allow")
        lines = [json.loads(l) for l in (Path(self.tmp.name) / "logs" / "commands.jsonl").read_text(encoding="utf-8").splitlines()]
        decs = {l.get("decision") for l in lines}
        self.assertTrue({"blocked-editor", "denied-by-user"} <= decs)
        self.assertTrue(any(l.get("editorApproval") == "approved-by-user" for l in lines))
        a.transport.close()

    async def test_start_ssms(self):
        d = Path(self.tmp.name)
        py = Path(sys.executable)  # the interpreter running the tests (works in CI without .venv)
        cmd = d / "fake_ssms_launcher.cmd"
        cmd.write_text(f'@echo off\r\ncd /d "{Path(__file__).resolve().parent.parent}"\r\n"{py}" -m tests.fake_ssms --pid 9090 --pipe "\\\\.\\pipe\\{self.pipe}"\r\n', encoding="ascii")
        self.write_cfg({"execute": "readonly", "ssms": {"path": str(cmd), "maxInstances": 2}})
        err, text = await self.tool("start_ssms", {"server": "srv-x", "database": "db-x", "label": "Novo", "wait_seconds": 20})
        self.assertFalse(err, text)
        res = json.loads(text)
        self.assertTrue(res["started"])
        self.assertEqual(res["pid"], 9090)
        self.assertEqual(res["label"], "Novo")
        # neveljavni argumenti
        err, text = await self.tool("start_ssms", {"server": "x; calc"})
        self.assertTrue(err)
        # prepoved
        self.write_cfg({"execute": "readonly", "ssms": {"path": str(cmd), "allowStart": False}})
        err, text = await self.tool("start_ssms", {})
        self.assertTrue(err)
        self.assertIn("disabled", text)
        lines = [json.loads(l) for l in (d / "logs" / "commands.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(l["tool"] == "start_ssms" and l.get("decision") == "started" for l in lines))
        for i in list(self.broker.registry.instances.values()):
            i.conn.close()
        await asyncio.sleep(0.3)
        import subprocess
        subprocess.run(["taskkill", "/F", "/FI", "WINDOWTITLE eq nonexistent"], capture_output=True)

    async def test_auth(self):
        async with httpx.AsyncClient() as c:
            r = await c.post(self.url, json={}, headers={"Content-Type": "application/json"})
            self.assertEqual(r.status_code, 401)
            r = await c.post(self.url, json={}, headers={"Authorization": "Bearer wrong"})
            self.assertEqual(r.status_code, 401)

    async def test_full_flow(self):
        a = await fake_ssms.connect(self.pipe_path, 1111, label="")
        err, text = await self.tool("list_tabs")
        self.assertFalse(err, text)
        self.assertEqual(len(json.loads(text)["tabs"]), 2)
        # multiple instances: error without 'instance', works with 'instance'
        b = await fake_ssms.connect(self.pipe_path, 2222, label="Prod")
        err, text = await self.tool("list_tabs")
        self.assertTrue(err)
        self.assertIn("instance", text)
        err, text = await self.tool("list_tabs", {"instance": "2222"})
        self.assertFalse(err, text)
        # readonly: SELECT gre, DELETE ne
        err, text = await self.tool("execute", {"instance": "1111", "tab": "t2", "code": "SELECT 1 AS a"})
        self.assertFalse(err, text)
        res = json.loads(text)
        self.assertTrue(res["finished"])
        self.assertEqual(res["resultSets"][0]["rows"][0], [1, "x"])
        self.assertEqual(a.tabs["t2"]["code"], "SELECT 1 AS a")
        err, text = await self.tool("execute", {"instance": "1111", "tab": "t2", "code": "DELETE FROM t"})
        self.assertTrue(err)
        self.assertIn("readonly", text)
        self.assertEqual(a.tabs["t2"]["code"], "SELECT 1 AS a", "rejected code must not be written to the tab")
        # execute brez 'code' izvede trenutno vsebino taba (tudi preveri jo)
        a.tabs["t1"]["code"] = "UPDATE t SET a=1"
        err, text = await self.tool("execute", {"instance": "1111", "tab": "t1"})
        self.assertTrue(err)
        # off prek config (samodejno ponovno branje)
        await asyncio.sleep(0.05)
        self.write_cfg({"execute": "off"})
        err, text = await self.tool("execute", {"instance": "1111", "tab": "t2", "code": "SELECT 1"})
        self.assertTrue(err)
        self.assertIn("turned off", text)
        # per-server rule: full for srv-a
        self.write_cfg({"execute": "off", "rules": [{"server": "srv-a", "execute": "full"}]})
        err, text = await self.tool("execute", {"instance": "1111", "tab": "t2", "code": "INSERT INTO t VALUES (1)"})
        self.assertFalse(err, text)
        # window rename, new tab, database
        err, text = await self.tool("set_window_title", {"instance": "2222", "title": "PROD-A"})
        self.assertFalse(err, text)
        self.assertEqual(b.label, "PROD-A")
        err, text = await self.tool("list_instances")
        self.assertIn("PROD-A", text)
        err, text = await self.tool("new_tab", {"instance": "1111", "name": "moj.sql", "database": "db2", "code": "SELECT 5"})
        self.assertFalse(err, text)
        self.assertEqual(a.tabs["t3"]["database"], "db2")
        err, text = await self.tool("set_database", {"instance": "1111", "tab": "t3", "database": "master"})
        self.assertFalse(err, text)
        self.write_cfg({"execute": "full", "allowSetDatabase": False})
        err, text = await self.tool("set_database", {"instance": "1111", "tab": "t3", "database": "x"})
        self.assertTrue(err)
        # odklop instance
        b.transport.close()
        await asyncio.sleep(0.3)
        self.assertEqual(sorted(self.broker.registry.instances), ["1111"])
        # audit: all commands are logged, including rejected ones, with the decision
        lines = [json.loads(l) for l in (Path(self.tmp.name) / "logs" / "commands.jsonl").read_text(encoding="utf-8").splitlines()]
        tools = [l["tool"] for l in lines]
        self.assertIn("execute", tools)
        blocked = [l for l in lines if l.get("decision") == "blocked-readonly"]
        self.assertTrue(blocked and not blocked[0]["ok"])
        self.assertTrue(any(l.get("decision") == "blocked-off" for l in lines))
        self.assertTrue(all("client" in l and "ms" in l for l in lines))
        a.transport.close()


if __name__ == "__main__":
    unittest.main()
