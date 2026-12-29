"""Checks against a fake Herdr Core and a disposable HOME.

Run with: python3 -m unittest discover -s tests -v
"""
import base64
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import pty
import select
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

CLI = Path(__file__).resolve().parents[1] / "herdr-space-manager"
SID = "11111111-1111-4111-8111-11111111111%d"
sys.dont_write_bytecode = True


def pane(name, terminal=None, weight=None, mod=None):
    node = {"id": name, "type": "block", "content": {"terminal": terminal} if terminal else {"mod": mod, "props": {}}}
    return dict(node, size={"weight": weight}) if weight else node


def tab(name, *kids, title="", kind="row"):
    return {"id": name, "name": title, "root": {"id": name, "type": kind, "children": list(kids)}}


def space(name, *tabs, title="", folder="/work"):
    return {"id": name, "name": title, "folder": folder, "tabs": list(tabs)}


def terminal(address, app=None, session=None, argv=None, cwd="/work", turn=1, pid=100, where="work / 1"):
    program = {"codex": "codex", "claude-code": "claude"}.get(app, "zsh")
    return {"address": address, "state": "live", "pid": pid, "cwd": cwd, "turn": turn, "title": "",
            "labels": {"where": where}, "status": {"app": app, "state": "idle"} if app else None,
            "foreground": {"pid": pid, "name": program, "argv": argv or [program], "cwd": cwd},
            "_session": session}


class FakeCore:
    """Enough of Core for one Mac and its machines. `on` picks the layout."""

    def __init__(self, path):
        self.docs = {None: [{"spaces": []}, 1]}
        self.terminals, self.machines, self.calls = {}, [], []
        self.busy, self.gone_folders, self.fail = {}, set(), {}
        self.conflicts, self.on_set, self.next = 0, None, 100
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(path)
        self.server.listen(32)
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                connection = self.server.accept()[0]
            except OSError:
                return
            threading.Thread(target=self.serve, args=(connection,), daemon=True).start()

    def serve(self, connection):
        with connection, connection.makefile("rwb") as f:
            for line in f:
                request = json.loads(line)
                reply = {"jsonrpc": "2.0", "id": request["id"]}
                try:
                    reply["result"] = self.answer(request["method"], request["params"])
                except KeyError as e:
                    reply["error"] = {"code": -32000, "message": str(e.args[0]), "data": {"kind": e.args[0]}}
                f.write(json.dumps(reply).encode() + b"\n")
                f.flush()

    def answer(self, method, p):
        self.calls.append((method, p))
        on = p.get("on")
        if method in self.fail:
            raise KeyError(self.fail[method])
        if method == "terminal.list":
            return {"terminals": list(self.terminals.values()), "machines": self.machines, "hidden_finished": 0}
        if method == "machine.list":
            return {"machines": self.machines}
        if method == "doc.get":
            if on is not None and on not in self.docs:
                raise KeyError("unavailable")
            value, version = self.docs[on]
            return {"value": copy.deepcopy(value), "version": version}
        if method == "doc.set":
            if self.on_set:
                self.on_set()
            if self.conflicts:
                self.conflicts -= 1
                self.docs[on][1] += 1
            if p["version"] != self.docs[on][1]:
                raise KeyError("conflict")
            self.docs[on] = [p["value"], p["version"] + 1]
            return {"version": p["version"] + 1}
        if method == "machine.exec":
            request = json.loads(base64.b64decode(p["input"]))
            panes = {}
            for ask in request["panes"]:
                t = self.terminals[f"{on}/{ask['address']}" if on else ask["address"]]
                panes[ask["address"]] = {"session": t["_session"], "sure": True} if t["_session"] else {}
            busy = {s: self.busy[s] for s in request["sessions"] if s in self.busy}
            return {"stdout": base64.b64encode(json.dumps({"panes": panes, "busy": busy}).encode()).decode()}
        if method == "terminal.run":
            if p.get("cwd") in self.gone_folders:
                raise KeyError("spawn_failed")
            self.next += 1
            address = f"{on}/t{self.next}" if on else f"t{self.next}"
            self.terminals[address] = terminal(address, cwd=p.get("cwd") or "/home/me")
            return self.terminals[address]
        t = self.terminals.get(p.get("terminal"))
        if t is None:
            raise KeyError("not_found")
        if method == "terminal.send":
            t["status"] = {"app": "codex" if p["text"].startswith("codex") else "claude-code", "state": "idle"}
        elif method == "terminal.kill":
            del self.terminals[p["terminal"]]
        elif method == "terminal.label":
            t["labels"].update(p["labels"])
        return t

    def close(self, where, on=None):
        """Drop a space, or "space/tab", ending its terminals."""
        doc, sid, tid = self.docs[on][0], *(where.split("/") + [None])[:2]
        def addresses(node):
            for n in [node] + node.get("children", []):
                if n is not node:
                    yield from addresses(n)
                elif n.get("content", {}).get("terminal"):
                    yield n["content"]["terminal"]
        s = next(s for s in doc["spaces"] if s["id"] == sid)
        for t in [t for t in s["tabs"] if tid in (None, t["id"])]:
            for a in addresses(t["root"]):
                self.terminals.pop(f"{on}/{a}" if on else a, None)
            s["tabs"].remove(t)
        if not s["tabs"]:
            doc["spaces"].remove(s)
        self.docs[on][1] += 1

    def sent(self, method):
        return [p for m, p in self.calls if m == method]


class Case(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="hsm", dir="/tmp"))  # socket paths must be short
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.env = {"HOME": str(self.home), "HC_TERMINAL_SOCKET": str(self.home / "s"), "PATH": os.environ["PATH"],
                    "TERM": "xterm-256color", "LC_ALL": "en_US.UTF-8", "HERDR_APP_HOME": str(self.home / "app")}
        self.core = FakeCore(str(self.home / "s"))
        self.addCleanup(self.core.server.close)
        with mock.patch.dict(os.environ, self.env, clear=True):
            loader = importlib.machinery.SourceFileLoader("hsm", str(CLI))
            self.m = importlib.util.module_from_spec(importlib.util.spec_from_loader("hsm", loader))
            loader.exec_module(self.m)
        self.m.SETTLE = 0

    def open(self, *spaces, terminals=(), on=None):
        self.core.docs[on] = [{"spaces": list(spaces)}, 1]
        for t in terminals:
            self.core.terminals[t["address"]] = t

    def layout(self, on=None):
        return self.core.docs[on][0]["spaces"]

    def reopen(self, r, **options):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.m.reopen(r, **options)
        return code, out.getvalue() + err.getvalue()

    def agents(self):
        """A space with a 3:1 split holding two agents, and a second tab with a shell and a view."""
        self.open(space("sp1", tab("tb1", pane("p1", "t1", 3), pane("p2", "t2", 1), title="main"),
                        tab("tb2", pane("p3", "t3"), pane("p4", mod="preview")), title="API"),
                  terminals=[terminal("t1", "codex", SID % 1, ["codex", "--yolo", "--no-daemon", "fix it all"]),
                             terminal("t2", "claude-code", SID % 2, ["claude", "--resume", SID % 9, "--model", "opus"]),
                             terminal("t3", cwd="/work/docs")])
        self.m.sync_once()

    def closed_agents(self):
        self.agents()
        self.core.close("sp1")
        return self.m.entries()[0]


class Recording(Case):
    def test_closed_space_and_tab(self):
        self.agents()
        self.assertEqual(self.m.entries(), [])
        self.core.close("sp1/tb2")
        [r] = self.m.entries()
        self.assertEqual((r["kind"], self.m.title_of(r), self.m.badges(r)), ("tab", "API › tab 2", "tab  1T  1 view"))
        self.core.close("sp1")
        newest, older = self.m.entries()
        self.assertEqual((newest["kind"], self.m.badges(newest)), ("space", "1 tab  2AI"))
        self.assertEqual(older["id"], r["id"])
        self.assertEqual(newest["panes"]["t1"]["session"], SID % 1)

    def test_a_poorer_close_points_to_a_fuller_one(self):
        r = self.closed_agents()
        self.reopen(r, plain=True)
        self.m.sync_once()
        self.core.close("sp1")
        [newest] = self.m.entries()
        self.assertEqual(self.m.badges(newest), f"2 tabs  3T  1 view  more agents in {r['id']}")
        self.assertEqual(len(self.m.entries(True)), 2)

    def test_moved_panes_are_not_closed(self):
        self.agents()
        doc = self.layout()
        doc.append(space("sp2", tab("tb9", *doc[0]["tabs"].pop(0)["root"]["children"])))
        self.assertEqual(self.m.entries(), [])
        doc.append(space("sp3", doc[0]["tabs"].pop(0)))  # the same tab in another space
        doc.pop(0)
        self.assertEqual(self.m.entries(), [])

    def test_only_the_panes_that_went_are_saved(self):
        self.agents()
        moved = self.layout()[0]["tabs"][0]["root"]["children"][1]
        self.core.docs[None][0] = {"spaces": [space("sp2", tab("tb9", moved))]}
        [r] = self.m.entries()
        self.assertEqual(self.m.terminals(r["tabs"]), ["t1", "t3"])

    def test_unreadable_machine_is_not_a_close(self):
        self.core.machines = [{"id": "m1", "name": "mini", "state": "connected"}]
        self.open(space("sp1", tab("tb1", pane("p1", "t1"))), on="mini", terminals=[terminal("mini/t1")])
        self.m.sync_once()
        doc = self.core.docs.pop("mini")
        self.assertEqual(self.m.entries(), [])
        self.core.machines[0]["state"] = "connecting"
        self.assertEqual(self.m.entries(), [])
        self.core.docs["mini"], self.core.machines[0]["state"] = [{"spaces": "new format"}, 9], "connected"
        self.assertEqual(self.m.entries(), [])
        self.core.docs["mini"] = [{"spaces": []}, 10]
        [r] = self.m.entries()
        self.assertEqual((r["machine"], r["machine_id"]), ("mini", "m1"))
        self.assertTrue(doc)

    def test_temporary_machines_are_skipped(self):
        self.core.machines = [{"id": "m1", "name": "box", "state": "connected", "temporary": True}]
        self.m.sync_once()
        self.assertNotIn("box", [p.get("on") for p in self.core.sent("doc.get")])

    def test_core_not_running_keeps_history(self):
        r = self.closed_agents()
        self.core.server.close()
        os.unlink(self.home / "s")
        notices = []
        self.assertEqual([x["id"] for x in self.m.entries(notices=notices)], [r["id"]])
        self.assertIn("not running", notices[0])

    def test_time_is_approximate_after_a_gap(self):
        for gap, approximate in ((3600, True), (self.m.INTERVAL + 5, False)):
            self.agents()
            beat = self.m.read_json(self.m.HEARTBEAT)
            beat["checked"]["local"] -= gap
            self.m.write_heartbeat(beat)
            self.core.close("sp1")
            self.assertEqual(self.m.when_of(self.m.entries()[0]).startswith("~"), approximate, gap)
            os.unlink(self.m.CLOSED)  # the next close reuses these terminals, which Core never does

    def test_crash_before_saving_state_does_not_repeat_a_close(self):
        self.agents()
        before = Path(self.m.OPEN).read_bytes()
        self.core.close("sp1")
        self.m.sync_once()
        Path(self.m.OPEN).write_bytes(before)
        self.m.sync_once()
        self.assertEqual(len(self.m.load_closed()[0]), 1)

    def test_sessions_are_asked_for_only_when_something_changed(self):
        self.agents()
        self.m.sync_once()
        self.assertEqual(len(self.core.sent("machine.exec")), 1)
        self.core.terminals["t1"].update(turn=2, _session=SID % 5)
        state, _ = self.m.sync_once()
        self.assertEqual(state["machines"]["local"]["panes"]["t1"]["session"], SID % 5)
        self.assertEqual(len(self.core.sent("machine.exec")), 2)

    def test_exited_and_suspended_agents(self):
        self.agents()
        self.core.terminals["t1"]["foreground"] = {"pid": 7, "name": "vim", "argv": ["vim"], "cwd": "/tmp"}
        facts = self.m.sync_once()[0]["machines"]["local"]["panes"]["t1"]
        self.assertEqual((facts["session"], facts["argv"][1], facts["cwd"]), (SID % 1, "--yolo", "/work"))
        self.core.terminals["t1"].update(status=None)
        facts = self.m.sync_once()[0]["machines"]["local"]["panes"]["t1"]
        self.assertNotIn("app", facts)
        self.assertEqual(facts["past"]["session"], SID % 1)

    def test_guesses_are_checked_again_after_a_while(self):
        self.open(space("sp1", tab("tb1", pane("p1", "t1"))),
                  terminals=[terminal("t1", "codex", argv=["codex", "resume", SID % 3])])
        self.m.sync_once()
        self.core.terminals["t1"]["_session"] = SID % 4
        self.m.sync_once()
        self.assertEqual(len(self.core.sent("machine.exec")), 1)
        with mock.patch.object(self.m, "RETRY_SESSION", 0):
            state, _ = self.m.sync_once()
        facts = state["machines"]["local"]["panes"]["t1"]
        self.assertEqual((facts["session"], facts["sure"]), (SID % 4, True))

    def test_session_from_the_command_line_is_a_guess(self):
        self.core.fail["machine.exec"] = "unavailable"
        self.open(space("sp1", tab("tb1", pane("p1", "t1"))),
                  terminals=[terminal("t1", "codex", argv=["codex", "resume", SID % 3, "--yolo"])])
        self.m.sync_once()
        self.core.close("sp1")
        r = self.m.entries()[0]
        self.assertEqual(self.m.badges(r), "1 tab  1AI?")
        self.assertEqual(self.m.resume_command(r["panes"]["t1"]), f"codex --yolo resume {SID % 3}")

    def test_malformed_history_is_skipped_and_kept(self):
        r = self.closed_agents()
        good = Path(self.m.CLOSED).read_text()
        bad = ['{"v":2,"future":true}', "not json", json.dumps(dict(r, tabs=[{"id": "x"}])), "[]"]
        Path(self.m.CLOSED).write_text("\n".join(bad) + "\n" + good)
        self.assertEqual([x["id"] for x in self.m.entries()], [r["id"]])
        self.m.forget(r)
        self.assertEqual(self.m.load_closed(), ([], bad))
        Path(self.m.OPEN).write_text('{"machines":{"local":{"spaces":5}}}')
        self.assertEqual(self.m.entries(), [])

    def test_history_is_bounded_and_private(self):
        r = self.closed_agents()
        with mock.patch.object(self.m, "KEEP_CLOSED", 3):
            self.m.save_closed([dict(r, id=f"c{i}") for i in range(9)], [])
        self.assertEqual([x["id"] for x in self.m.load_closed()[0]], ["c6", "c7", "c8"])
        for path in (self.m.CLOSED, self.m.OPEN, self.m.HEARTBEAT):
            self.assertEqual(os.stat(path).st_mode & 0o077, 0)
        self.assertEqual(os.stat(self.m.STATE).st_mode & 0o077, 0)


class Reopening(Case):
    def test_space_comes_back_with_layout_and_agents(self):
        r = self.closed_agents()
        code, text = self.reopen(r)
        self.assertEqual(code, 0, text)
        [s] = self.layout()
        self.assertEqual((s["id"], s["name"], [t["id"] for t in s["tabs"]]), ("sp1", "API", ["tb1", "tb2"]))
        self.assertEqual([k["size"]["weight"] for k in s["tabs"][0]["root"]["children"]], [3, 1])
        self.assertEqual(s["tabs"][1]["root"]["children"][1]["content"]["mod"], "preview")
        self.assertNotIn("shown", s)
        self.assertNotIn("index", s["tabs"][0])
        self.assertEqual(self.m.terminals(s["tabs"]), ["t101", "t102", "t103"])
        self.assertEqual({p["terminal"]: p["text"] for p in self.core.sent("terminal.send")}, {
            "t101": f"codex --yolo --no-daemon resume {SID % 1}",
            "t102": f"claude --model opus --resume {SID % 2}"})
        self.assertTrue(all(p["keep"] and p["no_parent"] for p in self.core.sent("terminal.run")))
        self.assertEqual(self.core.terminals["t103"]["labels"]["herdr.tab"], "tb2")
        self.assertEqual(self.m.entries(), [])  # open again, so no longer listed

    def test_plain_starts_no_agents(self):
        code, _ = self.reopen(self.closed_agents(), plain=True)
        self.assertEqual((code, self.core.sent("terminal.send")), (0, []))

    def test_tab_returns_to_its_space_in_place(self):
        self.agents()
        self.core.close("sp1/tb1")
        code, text = self.reopen(self.m.entries()[0])
        self.assertEqual(code, 0, text)
        self.assertEqual([t["id"] for t in self.layout()[0]["tabs"]], ["tb1", "tb2"])

    def test_tab_without_its_space_gets_its_own(self):
        self.agents()
        self.core.close("sp1/tb1")
        self.m.sync_once()
        self.core.close("sp1")
        whole, lone = self.m.entries()
        self.assertEqual(self.reopen(lone)[0], 0)
        [s] = self.layout()
        self.assertNotEqual(s["id"], "sp1")
        self.assertEqual([x["id"] for x in self.m.entries()], [whole["id"]])  # still reopenable
        self.assertEqual(self.reopen(whole)[0], 0)
        self.assertEqual(self.m.entries(), [])

    def test_remote_space_uses_that_machine(self):
        self.core.machines = [{"id": "m1", "name": "mini", "state": "connected"}]
        self.open(space("sp1", tab("tb1", pane("p1", "t1"))), on="mini",
                  terminals=[terminal("mini/t1", "codex", SID % 1)])
        self.m.sync_once()
        self.core.close("sp1", on="mini")
        r = self.m.entries()[0]
        self.core.machines[0]["name"] = "studio"  # renamed since: the ID still finds it
        self.core.docs["studio"] = self.core.docs.pop("mini")
        code, text = self.reopen(r)
        self.assertEqual(code, 0, text)
        self.assertEqual(self.m.terminals(self.layout("studio")[0]["tabs"]), ["t101"])
        self.assertEqual(self.core.sent("terminal.send")[0]["terminal"], "studio/t101")
        self.assertEqual(self.layout(), [])

    def test_disconnected_machine_is_an_error(self):
        r = dict(self.closed_agents(), machine_id="m1", machine="mini")
        self.core.machines = [{"id": "m1", "name": "mini", "state": "connecting"}]
        code, text = self.reopen(r)
        self.assertEqual(code, 1)
        self.assertIn("mini is not connected", text)
        self.assertEqual(self.core.sent("terminal.run"), [])

    def test_conflicts_are_retried_on_the_latest_layout(self):
        r = self.closed_agents()
        self.core.conflicts = 2
        self.assertEqual(self.reopen(r)[0], 0)
        self.assertEqual(len(self.core.sent("doc.set")), 3)

    def test_other_changes_survive_a_conflict(self):
        r = self.closed_agents()
        def someone_else():
            self.core.on_set = None
            self.layout().append(space("sp7", tab("tb7", pane("p7", "t7"))))
            self.core.docs[None][1] += 1
        self.core.on_set = someone_else
        self.assertEqual(self.reopen(r)[0], 0)
        self.assertEqual({s["id"] for s in self.layout()}, {"sp1", "sp7"})

    def test_failed_write_ends_only_its_own_shells(self):
        r = self.closed_agents()
        self.core.terminals["t50"] = terminal("t50")
        for failure in ({"conflicts": 9}, {"fail": {"doc.set": "internal"}}):
            with mock.patch.multiple(self.core, **failure):
                code, text = self.reopen(r)
            self.assertEqual(code, 1, text)
            self.assertEqual(list(self.core.terminals), ["t50"])
            self.assertEqual(self.layout(), [])

    def test_lost_reply_to_a_saved_write_is_a_success(self):
        r = self.closed_agents()
        answer = self.core.answer
        def flaky(method, p):
            result = answer(method, p)
            if method == "doc.set":
                raise KeyError("disconnected")
            return result
        with mock.patch.object(self.core, "answer", flaky):
            code, text = self.reopen(r)
        self.assertEqual(code, 0, text)
        self.assertEqual(len(self.layout()), 1)
        self.assertIn("t101", self.core.terminals)

    def test_failure_to_start_a_shell_cleans_up(self):
        r = self.closed_agents()
        answer, count = self.core.answer, []
        def flaky(method, p):
            if method == "terminal.run":
                count.append(1)
                if len(count) == 3:
                    raise KeyError("unavailable")
            return answer(method, p)
        with mock.patch.object(self.core, "answer", flaky):
            self.assertEqual(self.reopen(r)[0], 1)
        self.assertEqual((self.core.terminals, self.core.sent("doc.set")), ({}, []))

    def test_missing_folder_falls_back_without_the_agent(self):
        self.agents()
        self.core.terminals["t1"]["foreground"]["cwd"] = "/work/gone"
        self.m.sync_once()
        self.core.close("sp1")
        self.core.gone_folders = {"/work/gone"}
        code, text = self.reopen(self.m.entries()[0])
        self.assertEqual(code, 0)
        self.assertEqual(self.core.terminals["t101"]["cwd"], "/work")
        self.assertEqual([p["terminal"] for p in self.core.sent("terminal.send")], ["t102"])
        self.assertIn("/work/gone is gone", text)
        self.assertIn(f"resume {SID % 1}", text)

    def test_running_or_repeated_sessions_are_not_resumed_twice(self):
        self.agents()
        self.core.terminals["t2"]["_session"] = SID % 1
        self.core.terminals["t2"]["turn"] = 2
        self.m.sync_once()
        self.core.close("sp1")
        r = self.m.entries()[0]
        code, text = self.reopen(r)
        self.assertEqual(len(self.core.sent("terminal.send")), 1)
        self.assertIn("same session as another pane", text)
        self.core.close("sp1")
        self.core.calls.clear()
        self.core.busy = {SID % 1: "program"}
        with mock.patch.object(self.m.time, "sleep"):
            code, text = self.reopen(r)
        self.assertEqual((code, self.core.sent("terminal.send")), (0, []))
        self.assertIn("already running", text)

    def test_codex_service_holding_a_lock_does_not_block_its_own_panes(self):
        def attempt(address, *argv):
            self.open(space("sp1", tab("tb1", pane("p1", address))),
                      terminals=[terminal(address, "codex", SID % 1, list(argv))])
            self.m.sync_once()
            self.core.close("sp1")
            r = self.m.entries()[0]
            self.core.busy = {SID % 1: "daemon"}
            self.core.calls.clear()
            return self.reopen(r)[1], len(self.core.sent("terminal.send"))
        self.assertEqual(attempt("t1", "codex", "--yolo")[1], 1)
        self.assertEqual(attempt("t2", "codex", "--yolo", "--no-daemon")[1], 0)
        with mock.patch.object(self.m, "who_has", return_value="t9"):
            text, sent = attempt("t3", "codex", "--yolo")
        self.assertEqual(sent, 0)
        self.assertIn("already running in t9", text)

    def test_agent_that_quits_at_once_is_not_reported_as_resumed(self):
        r = self.closed_agents()
        answer = self.core.answer
        def quits(method, p):
            if method == "terminal.get":
                shown = dict(self.core.terminals[p["terminal"]])
                self.core.terminals[p["terminal"]]["status"] = None
                return shown
            return answer(method, p)
        with mock.patch.object(self.core, "answer", quits), mock.patch.object(self.m, "SETTLE", 9):
            code, text = self.reopen(r)
        self.assertEqual((code, text.count("could not resume")), (0, 2))

    def test_window_is_pointed_at_the_result(self):
        (self.home / "app").mkdir()
        (self.home / "app/herdr-app.sock").touch()
        app = self.home / "herdr-app"
        app.write_text(f'#!/bin/sh\necho "$@" >> {self.home}/log\n')
        app.chmod(0o755)
        self.agents()
        self.core.close("sp1/tb1")
        with mock.patch.object(self.m.shutil, "which", return_value=str(app)):
            self.reopen(self.m.entries()[0])
            self.assertEqual((self.home / "log").read_text(), "do space.select --id sp1\ndo tab.select --id tb1\n")
            self.core.close("sp1/tb1")
            self.reopen(self.m.entries()[0], show_it=False)
        self.assertEqual(len((self.home / "log").read_text().splitlines()), 2)

    def test_unknown_session_state_leaves_a_shell(self):
        r = self.closed_agents()
        self.core.fail["machine.exec"] = "unavailable"
        code, text = self.reopen(r)
        self.assertEqual((code, self.core.sent("terminal.send")), (0, []))
        self.assertIn(f"resume {SID % 1}", text)

    def test_unfamiliar_layout_is_never_written(self):
        r = self.closed_agents()
        for doc in ({"spaces": {}}, {"spaces": [{"id": "x", "tabs": [{"id": "a", "root": {"id": "b"}}]}]},
                    {"spaces": [space("x", tab("a", {"id": "p", "type": "grid", "children": [pane("q", "t1")]}))]}):
            self.core.docs[None] = [doc, 5]
            code, text = self.reopen(r)
            self.assertEqual(code, 1)
            self.assertIn("unfamiliar layout", text)
        self.assertEqual((self.core.sent("doc.set"), self.core.sent("terminal.run")), ([], []))

    def test_already_open(self):
        r = self.closed_agents()
        self.reopen(r)
        self.core.calls.clear()
        code, text = self.reopen(r)
        self.assertEqual((code, self.core.sent("terminal.run")), (0, []))
        self.assertIn("already open", text)

    def test_ids_taken_elsewhere_are_replaced(self):
        r = self.closed_agents()
        self.open(space("sp8", tab("tb8", pane("p1", "t8"))))
        self.assertEqual(self.reopen(r)[0], 0)
        self.m.check_layout(self.core.docs[None][0])

    def test_layout_is_backed_up_first(self):
        r = self.closed_agents()
        with mock.patch.object(self.m, "KEEP_BACKUPS", 2):
            for _ in range(3):
                self.reopen(r)
                self.core.close("sp1")
        saved = sorted(Path(self.m.BACKUPS).iterdir())
        self.assertEqual(len(saved), 2)
        self.assertEqual(json.loads(saved[-1].read_text()), {"spaces": []})


class Commands(Case):
    def flags(self, app, *argv):
        return self.m.saved_flags(app, list(argv))

    def test_codex_flags(self):
        self.assertEqual(self.flags("codex", "/opt/x/codex", "fork", "--yolo", "--no-daemon", SID % 1),
                         (["--yolo", "--no-daemon"], []))
        self.assertEqual(self.flags("codex", "codex", "-m", "gpt", "-cKey=1", "--config=a=b", "delete it", "-i", "a.png"),
                         (["-m", "gpt", "-cKey=1", "--config=a=b"], []))
        self.assertEqual(self.flags("codex", "codex", "--new-thing", "x", "--worktree", "--", "--yolo"),
                         ([], ["--new-thing"]))
        self.assertEqual(self.flags("codex", "node", "/x/codex.js", "--yolo"), (["--yolo"], []))

    def test_claude_flags(self):
        self.assertEqual(self.flags("claude-code", "claude", "--dangerously-skip-permissions", "-r", SID % 1, "do it"),
                         (["--dangerously-skip-permissions"], []))
        self.assertEqual(self.flags("claude-code", "claude", "--add-dir", "/a", "/b", "--model", "opus", "-c",
                                    "--fork-session", "--remote-control", "-w", "tree", "-p"),
                         (["--add-dir", "/a", "/b", "--model", "opus", "--remote-control"], ["-p"]))

    def test_commands_are_quoted_and_free_of_control_characters(self):
        agent = {"app": "codex", "session": SID % 1, "argv": ["codex", "-m", "a; rm -rf ~\x1b[201~\r"]}
        self.assertEqual(self.m.resume_command(agent), f"codex -m 'a; rm -rf ~[201~' resume {SID % 1}")
        self.assertEqual(self.m.resume_command(dict(agent, session="x; reboot")), "")
        self.assertEqual(self.m.resume_command({"app": "pi", "session": SID % 1}), "")

    def cli(self, *args, **options):
        return subprocess.run([sys.executable, str(CLI), *args], env=self.env, capture_output=True, text=True,
                              timeout=60, stdin=subprocess.DEVNULL, **options)

    def test_help_and_errors_touch_nothing(self):
        self.assertEqual(self.cli("--help").returncode, 0)
        self.assertEqual(self.cli("--nope").returncode, 2)
        self.assertEqual(self.cli("record", "maybe").returncode, 2)
        self.assertEqual((self.core.calls, os.path.exists(self.m.STATE)), ([], False))

    def test_list_show_and_reopen(self):
        r = self.closed_agents()
        text = self.cli().stdout
        self.assertRegex(text, r"(?m)^ +1  .*API +this Mac +/work  \(2 tabs  1T  2AI  1 view\)$")
        self.assertIn(r["id"], self.cli("--all").stdout)
        self.assertIn(f"codex --yolo --no-daemon resume {SID % 1}", self.cli("show", "1").stdout)
        self.assertEqual(self.cli("show", "7").returncode, 2)
        self.assertEqual(self.cli("delete", "1").returncode, 2)  # needs a terminal
        self.assertEqual(self.cli("reopen", r["id"]).returncode, 0)
        self.assertIn("No closed spaces", self.cli().stdout)
        self.assertIn("open", self.cli("--all").stdout)

    def drive(self, *steps, args=()):
        """Run the picker in a terminal; each step waits for text, then types."""
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(sys.executable, [sys.executable, str(CLI), *args], self.env)
        import fcntl, struct, termios
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
        seen = b""
        def read(until, seconds=15):
            nonlocal seen
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                if select.select([fd], [], [], 0.1)[0]:
                    try:
                        chunk = os.read(fd, 65536)
                    except OSError:
                        return
                    if not chunk:
                        return
                    seen += chunk
                elif until is not None and until.encode() in seen:
                    return
            self.fail(f"never saw {until!r} in {seen[-2000:]!r}")
        for wait, keys in steps:
            read(wait)
            seen = b""
            os.write(fd, keys.encode())
        read(None)
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), seen.decode(errors="replace")

    def test_picker(self):
        self.closed_agents()
        code, _ = self.drive(("API", "?"), ("best guess", " "), ("PI", "/zzz\r"), ("No match", "\x1b"), ("PI", "q"))
        self.assertEqual((code, len(self.m.entries())), (0, 1))
        code, _ = self.drive(("API", "d"), ("Forget", "n"), ("Nothing deleted", "q"))
        self.assertEqual((code, len(self.m.entries())), (0, 1))
        code, text = self.drive(("API", "\r"))
        self.assertEqual(code, 0)
        self.assertIn("Reopened API", text)
        self.core.close("sp1")
        code, _ = self.drive(("API", "d"), ("Forget", "y"), ("Forgotten", "q"))
        self.assertEqual((code, self.m.entries()), (0, []))

    def test_recorder_counts_as_running_between_checks(self):
        for age, running in ((self.m.INTERVAL + 20, True), (3 * self.m.INTERVAL, False)):
            self.m.os.makedirs(self.m.STATE, exist_ok=True)
            self.m.write_heartbeat({"recorder": time.time() - age})
            self.assertEqual(self.m.recorder_running(), running, age)

    def test_recorder_waits_by_the_clock(self):
        clock, checks = [1000.0], []
        def check(recorder):
            checks.append(clock[0])
            if len(checks) == 3:
                raise SystemExit
        def sleep(seconds):
            # The Mac sleeps for an hour during the second wait.
            clock[0] += seconds + (3600 if len(checks) == 2 else 0)
        with mock.patch.object(self.m, "sync_once", check), mock.patch.object(self.m.signal, "signal"), \
                mock.patch.object(self.m, "time", mock.Mock(time=lambda: clock[0], sleep=sleep)):
            self.assertRaises(SystemExit, self.m.record_run)
        self.assertEqual([b - a for a, b in zip(checks, checks[1:])], [self.m.INTERVAL, 3630])

    def test_recorder_loop(self):
        self.agents()
        process = subprocess.Popen([sys.executable, str(CLI), "record", "run"], env=self.env)
        try:
            deadline = time.monotonic() + 10
            while not self.m.recorder_running() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(self.m.recorder_running())
        finally:
            process.terminate()
            self.assertEqual(process.wait(10), 0)


class Launchd(Case):
    def configure(self, install, works):
        calls = []
        def launchctl(*args):
            calls.append(args[0])
            return works.get(args[0], True)
        with mock.patch.object(self.m, "launchctl", launchctl), mock.patch.object(self.m.time, "sleep"), \
                mock.patch.object(self.m.sys, "platform", "darwin"), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return self.m.configure_recorder(install), calls

    def test_install_and_uninstall(self):
        self.assertEqual(self.configure(True, {"print": False}), (0, ["print", "bootstrap"]))
        self.assertEqual(Path(self.m.SCRIPT).read_bytes(), CLI.read_bytes())
        self.closed_agents()
        self.assertEqual(self.configure(False, {})[0], 0)
        self.assertFalse(os.path.exists(self.m.PLIST) or os.path.exists(self.m.SCRIPT))
        self.assertEqual(len(self.m.entries()), 1)

    def test_failed_install_leaves_nothing_behind(self):
        self.assertEqual(self.configure(True, {"print": False, "bootstrap": False})[0], 1)
        self.assertFalse(os.path.exists(self.m.PLIST) or os.path.exists(self.m.SCRIPT))

    def test_someone_elses_plist_is_left_alone(self):
        self.m.atomic_write(self.m.PLIST, self.m.plistlib.dumps({"Label": "other"}))
        self.assertEqual(self.configure(True, {}), (1, []))


class Probe(Case):
    """The script that runs on each machine, against real files and locks."""

    def ask(self, panes=(), sessions=()):
        env = dict(self.env, CODEX_HOME=str(self.home / "codex"), CLAUDE_CONFIG_DIR=str(self.home / "claude"))
        out = subprocess.run([sys.executable, "-c", self.m.PROBE], env=env, capture_output=True, text=True, check=True,
                             input=json.dumps({"panes": list(panes), "sessions": list(sessions)})).stdout
        return json.loads(out)

    def codex(self, *rows, held=()):
        locks = self.home / "codex/thread-writer-locks"
        locks.mkdir(parents=True)
        for sid in held:
            f = open(locks / f"{sid}.lock", "w")
            self.addCleanup(f.close)
            self.m.fcntl.flock(f, self.m.fcntl.LOCK_EX)
        (locks / f"{SID % 8}.lock").touch()  # left behind by a dead process
        with contextlib.closing(sqlite3.connect(self.home / "codex/state_5.sqlite")) as db:
            db.execute("CREATE TABLE threads (id, source, cwd, name, archived, updated_at)")
            db.executemany("INSERT INTO threads VALUES (?,?,?,?,0,?)", rows)
            db.commit()

    def pane(self, program, title="", pid=None):
        return {"address": "t1", "program": program, "root": 1, "pid": pid or os.getpid(), "title": title}

    def test_nothing_installed(self):
        self.assertEqual(self.ask([self.pane("codex")], [SID % 1]), {"panes": {"t1": {}}, "busy": {}})

    def test_claude(self):
        (self.home / "claude/sessions").mkdir(parents=True)
        path = self.home / f"claude/sessions/{os.getpid()}.json"
        path.write_text(json.dumps({"pid": os.getpid(), "sessionId": SID % 1, "cwd": "/w"}))
        (self.home / "claude/sessions/bad.json").write_text("{")
        reply = self.ask([self.pane("claude")], [SID % 1, SID % 2])
        self.assertEqual(reply["panes"]["t1"], {"session": SID % 1, "sure": True, "cwd": "/w"})
        self.assertEqual(reply["busy"], {SID % 1: "program"})

    def test_codex_lock(self):
        self.codex((SID % 1, "cli", "/w/app", "Fix", 5), held=[SID % 1])
        reply = self.ask([self.pane("codex")], [SID % 1, SID % 8])
        self.assertEqual(reply["panes"]["t1"], {"session": SID % 1, "sure": True, "cwd": "/w/app"})
        self.assertEqual(reply["busy"], {SID % 1: "program"})

    def test_codex_service_is_recognized(self):
        self.codex((SID % 1, "cli", "/w/app", "Fix", 5))
        lock = self.home / f"codex/thread-writer-locks/{SID % 1}.lock"
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; f = open(sys.argv[1], 'w'); "
                                   "fcntl.flock(f, fcntl.LOCK_EX); print(flush=True); time.sleep(60)", str(lock),
                                   "--managed-daemon"], stdout=subprocess.PIPE)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        holder.stdout.readline()
        self.assertEqual(self.ask(sessions=[SID % 1])["busy"], {SID % 1: "daemon"})

    def test_codex_sub_agents_do_not_count(self):
        self.codex((SID % 1, "cli", "/w/app", "Fix", 5), (SID % 2, '{"subagent":{}}', "/w/app", None, 9),
                   held=[SID % 1, SID % 2])
        self.assertEqual(self.ask([self.pane("codex")])["panes"]["t1"]["session"], SID % 1)

    def test_codex_with_two_conversations_uses_the_title(self):
        self.codex((SID % 1, "cli", "/w/app", "Fix", 5), (SID % 2, "cli", "/w/app", "Other", 9),
                   held=[SID % 1, SID % 2])
        found = self.ask([self.pane("codex", "Fix | app")])["panes"]["t1"]
        self.assertEqual((found["session"], found["sure"]), (SID % 1, False))
        found = self.ask([self.pane("codex")])["panes"]["t1"]
        self.assertEqual((found["session"], found["sure"]), (SID % 2, False))

    def test_codex_behind_a_daemon_uses_a_unique_title(self):
        self.codex((SID % 1, "cli", "/w/my-long-app", "Fix", 5), (SID % 2, "cli", "/w/other", "Fix", 9),
                   (SID % 3, "cli", "/w/app", "Twice", 1), (SID % 4, "cli", "/w/app", "Twice", 2))
        found = self.ask([self.pane("codex", "Fix | my-long-...")])["panes"]["t1"]
        self.assertEqual(found, {"session": SID % 1, "sure": False, "cwd": "/w/my-long-app"})
        for title in ("Twice | app", "Fix", "", "Unknown | app"):
            self.assertEqual(self.ask([self.pane("codex", title)])["panes"]["t1"], {}, title)


if __name__ == "__main__":
    unittest.main()
