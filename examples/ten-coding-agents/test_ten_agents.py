"""Checks ten_agents.py against a stand-in for the API: no key, no sandbox, no network."""

import contextlib
import io
import json
import os
import unittest
from unittest import mock

import ten_agents


class FakeSandbox:
    def __init__(self, api, info):
        self.api, self.info, self.id = api, info, info["id"]
        self.files = self.ports = self

    def write(self, path, data):
        self.api.log.append(("write", path))

    def expose(self, port, access, expires_in):
        self.api.log.append(("expose", self.id, port, access, expires_in))
        return {"url": f"https://{self.id}.example", "shareUrl": f"https://s.example/{self.id}"}

    def exec(self, cmd, **options):
        self.api.log.append(("exec", self.id, cmd, options.get("env") or {}))
        if self.id in self.api.broken and "agent.sh" in cmd:
            return {"exitCode": 1, "stdout": "", "stderr": "T3 Code didn't start:\nport in use"}
        name = self.info["name"]
        return {"exitCode": 0, "stderr": "", "stdout": "noise\n" + json.dumps({"name": name, "address": "a", "pair": f"pair-{name}"}) + "\n"}

    def fork(self, count, name, timeout_sec):
        self.api.log.append(("fork", self.id, count, timeout_sec))
        return {"sandboxes": [self.api.add(f"{name}-{i + 1}") for i in range(count)], "errors": self.api.fork_errors}

    def release(self, confirm):
        self.api.log.append(("release", self.id, confirm))

    def pause(self):
        self.info["status"] = "paused"

    def destroy(self):
        self.info["status"] = "stopped"


class FakeApi:
    def __init__(self, saved=("ANTHROPIC_API_KEY",)):
        self.saved, self.log, self.all, self.broken, self.fork_errors = saved, [], [], set(), []

    def add(self, name, status="running", metadata=None):
        s = FakeSandbox(self, {"id": f"sbx_{len(self.all) + 1}", "name": name, "status": status, "metadata": metadata or ten_agents.TAG})
        self.all.append(s)
        return s

    def secrets(self):
        return [{"name": n} for n in self.saved]

    def create(self, **options):
        self.log.append(("create", options))
        return self.add(options["name"])

    def get(self, sandbox_id):
        return next(s for s in self.all if s.id == sandbox_id)

    def list(self, metadata, limit):
        return [s.info for s in self.all if s.info["metadata"] == metadata]

    def destroy_many(self, ids):
        self.log.append(("destroy_many", ids))
        for i in ids:
            self.get(i).destroy()
        return {"destroyed": ids, "failed": []}

    def logged(self, kind):
        return [e for e in self.log if e[0] == kind]


class TenAgents(unittest.TestCase):
    def go(self, api, *argv, key=""):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(ten_agents, "Sandboxes", lambda timeout: api), mock.patch.dict(os.environ, {"TS_AUTHKEY": key}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ten_agents.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_first_start_sets_up_forks_and_pauses_the_original(self):
        api = FakeApi()
        code, out, err = self.go(api, "start", "3", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)), 3)
        self.assertEqual(api.logged("create")[0][1]["secrets"], ["ANTHROPIC_API_KEY"])
        self.assertIn("No secret named OPENAI_API_KEY", err)
        self.assertEqual(api.all[0].info["status"], "paused")
        self.assertEqual(api.logged("fork"), [("fork", "sbx_1", 3, 8 * 3600)])

    def test_second_start_reuses_the_original(self):
        api = FakeApi()
        api.add("ten-agents", "paused")
        self.go(api, "start", "2")
        self.go(api, "start", "2")
        self.assertEqual(api.logged("create"), [])
        names = [s.info["name"] for s in api.all]
        self.assertEqual(len(names), len(set(names)))

    def test_an_original_left_running_stays_running(self):
        api = FakeApi()
        api.add("ten-agents")
        self.go(api, "start", "1")
        self.assertEqual(api.all[0].info["status"], "running")

    def test_tailscale_key_is_only_in_the_environment_and_opens_no_port(self):
        api = FakeApi()
        api.add("ten-agents", "paused")
        _, out, err = self.go(api, "start", "2", key="tskey-auth-made-up")
        opened = [e for e in api.logged("exec") if "agent.sh" in e[2]]
        self.assertEqual([e[3] for e in opened], [{"TS_AUTHKEY": "tskey-auth-made-up"}] * 2)
        self.assertNotIn("tskey", " ".join(e[2] for e in opened) + out + err)
        self.assertEqual(api.logged("expose"), [])

    def test_without_a_key_the_port_is_private_and_ends_with_the_fork(self):
        api = FakeApi()
        api.add("ten-agents", "paused")
        _, out, _ = self.go(api, "start", "1", "--hours", "2")
        self.assertEqual(api.logged("expose"), [("expose", "sbx_2", 3773, "private", 7200)])
        self.assertIn("https://s.example/sbx_2", out)

    def test_forks_are_made_temporary_and_the_original_is_not(self):
        api = FakeApi()
        self.go(api, "start", "2")
        self.assertEqual(sorted(api.logged("release")), [("release", "sbx_2", True), ("release", "sbx_3", True)])

    def test_setup_puts_the_tools_back_in_an_original_that_is_there(self):
        api = FakeApi()
        api.add("ten-agents", "paused")
        self.go(api, "setup")
        self.assertEqual([e[2] for e in api.logged("exec")], ["bash ~/.ten-agents/tools.sh"])
        self.assertEqual(api.logged("create"), [])

    def test_one_broken_fork_is_reported_and_the_rest_are_returned(self):
        api = FakeApi()
        api.add("ten-agents", "paused")
        api.broken = {"sbx_3"}
        code, out, err = self.go(api, "start", "3", "--json")
        self.assertEqual((code, len(json.loads(out))), (1, 2))
        self.assertIn("port in use", err)

    def test_a_failed_setup_leaves_nothing_behind(self):
        api = FakeApi()
        with mock.patch.object(ten_agents, "run", side_effect=RuntimeError("npm failed")):
            code, _, err = self.go(api, "start", "1")
        self.assertEqual((code, api.all[0].info["status"]), (1, "stopped"))
        self.assertIn("npm failed", err)

    def test_stop_deletes_only_our_forks(self):
        api = FakeApi()
        api.add("ten-agents", "paused")
        fork, other = api.add("agent-abc-1"), api.add("agent-abc-2", metadata={"team": "someone else"})
        self.assertEqual(self.go(api, "stop")[0], 0)
        self.assertEqual(api.logged("destroy_many"), [("destroy_many", [fork.id])])
        self.assertEqual((api.all[0].info["status"], other.info["status"]), ("paused", "running"))

    def test_stop_refuses_a_name_it_does_not_know(self):
        api = FakeApi()
        api.add("ten-agents", "paused")
        api.add("agent-abc-1")
        with self.assertRaises(SystemExit):
            self.go(api, "stop", "ten-agents")
        self.assertEqual(api.logged("destroy_many"), [])

    def test_start_refuses_more_than_ten(self):
        api = FakeApi()
        with self.assertRaises(SystemExit):
            self.go(api, "start", "11")
        self.assertEqual(api.log, [])

    def test_delete_takes_the_original_too(self):
        api = FakeApi()
        api.add("ten-agents", "paused")
        api.add("agent-abc-1")
        self.assertEqual(self.go(api, "delete", "--yes")[0], 0)
        self.assertEqual({s.info["status"] for s in api.all}, {"stopped"})


if __name__ == "__main__":
    unittest.main()
