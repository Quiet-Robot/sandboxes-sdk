"""The kernel behind run_code(), run here as a sandbox runs it: one command per cell."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

KERNEL = Path(__file__).resolve().parents[1] / "src" / "quietrobot_sandboxes" / "_kernel.py"


@unittest.skipUnless(sys.platform.startswith("linux"), "the kernel runs in a Linux sandbox")
class KernelTest(unittest.TestCase):
    def setUp(self):
        # A short path: a unix socket's address holds about 100 characters.
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.env = {**os.environ, "HOME": self.tmp.name}

    def tearDown(self):
        self.restart()
        self.tmp.cleanup()

    def restart(self):
        subprocess.run([sys.executable, str(KERNEL), "restart"], env=self.env, check=True, timeout=10)

    def pid(self):
        return int(Path(self.tmp.name, ".qr", "kernel5.pid").read_text())

    def run_cell(self, code, timeout=30):
        """The answer and the raw output; None when the cell ran past timeout and its command was killed."""
        p = subprocess.Popen([sys.executable, str(KERNEL), "run"], env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            out, _ = p.communicate(code.encode(), timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            return None, b""
        r = json.loads(out)
        return (json.loads(Path(r["file"]).read_text()) if "file" in r else r), out

    def cell(self, code, timeout=30):
        return self.run_cell(code, timeout)[0]

    def test_variables_stay_and_errors_are_told(self):
        self.assertEqual(self.cell("x = 20\nprint('hi')")["stdout"], "hi\n")
        self.assertEqual(self.cell("x + 1")["results"], [{"text": "21", "main": True}])
        self.assertEqual(self.cell("1/0")["error"]["name"], "ZeroDivisionError")
        self.assertEqual(self.cell("import sys; sys.exit(3)")["error"]["name"], "SystemExit")
        self.assertEqual(self.cell("x")["results"], [{"text": "20", "main": True}])

    def test_shell_lines_run_and_can_use_the_cells_values(self):
        self.assertEqual(self.cell("n = 3\n!echo {n + 1} $n ${HOME:+home} '{print $1}'\nprint('after')")["stdout"], "4 3 home {print $1}\nafter\n")
        self.assertEqual(self.cell("for i in range(2):\n    !echo {i}")["stdout"], "0\n1\n")
        self.assertEqual(self.cell("out = !printf 'a\\nb'\nout")["results"], [{"text": "['a', 'b']", "main": True}])
        self.assertEqual(self.cell("!echo one \\\n  two\n!exit 3\n_exit_code")["results"], [{"text": "3", "main": True}])
        self.assertEqual(self.cell("!echo it's \n!echo fine")["stdout"].splitlines()[-1], "fine")
        self.assertIn(" pip ", " " + self.cell("%pip --version")["stdout"])
        self.assertEqual(self.cell("%%bash\nx=5\necho $x {n}")["stdout"], "5 {n}\n")
        self.assertEqual(self.cell("%matplotlib inline\n%cd /tmp\n%pwd")["results"], [{"text": "'/tmp'", "main": True}])
        self.assertIn("isn't supported here", self.cell("%lsmagic")["error"]["value"])

    def test_python_that_looks_like_a_shell_line_is_left_alone(self):
        self.assertEqual(self.cell("s = '''\n!ls\n%pip\n'''\ns")["results"][0]["text"], "'\\n!ls\\n%pip\\n'")
        self.assertEqual(self.cell("(7\n% 4)")["results"][0]["text"], "3")
        self.assertEqual(self.cell("x = (1")["error"]["name"], "SyntaxError")

    def test_code_indented_as_a_whole_runs(self):
        self.assertEqual(self.cell("\n    x = 1\n    if x:\n        print(x)\n")["stdout"], "1\n")
        self.assertEqual(self.cell("x = 1\n    y = 2")["error"]["name"], "IndentationError")

    def test_a_cell_can_await(self):
        self.cell("import asyncio\nasync def f():\n    await asyncio.sleep(0)\n    return 7")
        self.assertEqual(self.cell("v = await f()\nawait f() + v")["results"], [{"text": "14", "main": True}])
        self.assertEqual(self.cell("asyncio.run(f())")["results"], [{"text": "7", "main": True}])
        self.assertIsNone(self.cell("await asyncio.sleep(30)\nprint('never')", timeout=2))
        self.assertEqual(self.cell("await f()")["results"], [{"text": "7", "main": True}])

    def test_what_child_processes_print_is_the_cells(self):
        r = self.cell("import os, subprocess\nprint('a')\nos.system('echo b; echo c >&2')\nsubprocess.run(['echo', 'd'])\nNone")
        self.assertEqual((r["stdout"], r["stderr"]), ("a\nb\nd\n", "c\n"))

    def test_display_adds_results_and_the_last_value_is_the_main_one(self):
        self.cell("class V:\n    def __repr__(self): return 'V'\n    def _repr_svg_(self): return '<svg/>'\n    def _repr_mimebundle_(self, **k): return {'text/html': '<b>v</b>'}")
        self.assertEqual(self.cell("display(V())\n1")["results"], [{"text": "V", "html": "<b>v</b>", "svg": "<svg/>"}, {"text": "1", "main": True}])
        self.assertEqual(self.cell("2;")["results"], [])

    def test_a_long_answer_goes_through_a_file(self):
        r, raw = self.run_cell("print('a' * 300_000)")
        self.assertLess(len(raw), 65_536)
        self.assertEqual(len(r["stdout"]), 300_001)
        r, _ = self.run_cell("print('a' * 9_000_000)")
        self.assertIn("output cut", r["stdout"][-200:])

    def test_output_is_cut_by_its_size_not_its_characters(self):
        r = self.cell("import sys\nprint('\u754c' * 8_000_000); print('\U0001f600' * 8_000_000, file=sys.stderr)")
        self.assertIsNone(r["error"])
        for s, c in ((r["stdout"], "\u754c"), (r["stderr"], "\U0001f600")):
            self.assertTrue(s.startswith(c * 500_000))
            self.assertIn("output cut", s[-200:])

    def test_an_answer_file_is_its_owners_alone(self):
        self.cell("print('a' * 300_000)")
        (path,) = Path(self.tmp.name, ".qr").glob("reply-*.json")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_a_short_cell_does_not_wait_for_its_watcher(self):
        self.cell("1")
        t = time.time()
        for _ in range(10):
            self.cell("1")
        self.assertLess(time.time() - t, 2)

    def test_a_value_that_cannot_be_shown_is_an_answer_and_the_kernel_stays(self):
        self.cell("x = 5")
        r = self.cell("class E(Exception):\n  def __str__(self): raise ValueError('no')\nraise E()")
        self.assertEqual(r["error"]["name"], "E")
        r = self.cell("class J:\n  def __repr__(self): return 'J'\n  def _repr_json_(self): return {(1, 2): 3}\nJ()")
        self.assertEqual((r["results"], r["error"]), ([{"text": "J", "main": True}], None))
        r = self.cell("class R:\n  def __repr__(self): raise ValueError('no')\nR()")
        self.assertEqual(r["error"]["name"], "ValueError")
        self.assertEqual(self.cell("x")["results"], [{"text": "5", "main": True}])
        os.kill(self.pid(), 0)

    def test_a_picture_may_come_with_metadata(self):
        r = self.cell("class P:\n  def __repr__(self): return 'P'\n  def _repr_png_(self): return b'png', {'width': 9}\nP()")
        self.assertEqual(r["results"], [{"text": "P", "png": "cG5n", "main": True}])
        r = self.cell("class P:\n  def __repr__(self): return 'P'\n  def _repr_png_(self): return 7\nP()")
        self.assertEqual(r["results"], [{"text": "P", "main": True}])

    def test_a_forked_process_does_not_hold_the_answer(self):
        fork = "import multiprocessing as m, time\np = m.get_context('fork').Process(target=time.sleep, args=(60,)); p.start()\np.pid"
        self.assertIsNotNone(self.cell(fork, timeout=5))
        # Nor does it stand in for a kernel that died.
        os.kill(self.pid(), signal.SIGKILL)
        r = self.cell("1", timeout=5)
        self.assertIsNotNone(r)
        self.assertIn("variables from earlier cells are gone", r["stderr"])

    def test_a_copy_of_the_kernel_made_by_fork_does_not_answer(self):
        r = self.cell("import os\npid = os.fork()\nif pid: os.waitpid(pid, 0)\npid > 0", timeout=5)
        self.assertEqual(r["results"], [{"text": "True", "main": True}])
        self.assertEqual(self.cell("pid > 0", timeout=5)["results"], [{"text": "True", "main": True}])

    def test_a_timed_expression_still_shows_its_value(self):
        cell = "import asyncio\nasync def g(n):\n    await asyncio.sleep(0)\n    return n\na = await g(1)\n%time b = await g(2)\nc = await g(3)\na, b, c"
        r = self.cell(cell)
        self.assertEqual((r["error"], r["results"]), (None, [{"text": "(1, 2, 3)", "main": True}]))
        for cell in ("%%time\nx = 3\nx + 1", "%time 2 + 2"):
            r = self.cell(cell)
            self.assertEqual(r["results"], [{"text": "4", "main": True}])
            self.assertIn("Wall time: ", r["stdout"])
        self.assertEqual(self.cell("%%capture\n5")["results"], [])

    def test_restart_ends_the_processes_a_cell_started(self):
        pid = int(self.cell("import subprocess; subprocess.Popen(['sleep', '60']).pid")["results"][0]["text"])
        self.restart()
        self.assert_ended(pid)

    def test_restart_ends_a_running_shell_line_and_what_it_started(self):
        p = subprocess.Popen([sys.executable, str(KERNEL), "run"], env=self.env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        p.stdin.write(b"!sleep 60 & echo $$ $! > ~/pids; wait")
        p.stdin.close()
        pids = Path(self.tmp.name, "pids")
        for _ in range(200):
            if pids.exists() and len(pids.read_text().split()) == 2:
                break
            time.sleep(0.05)
        self.restart()
        p.wait(10)
        for pid in pids.read_text().split():
            self.assert_ended(int(pid))

    def assert_ended(self, pid):
        state = Path("/proc", str(pid), "stat")
        for _ in range(50):
            try:
                # Z: ended, and waiting for whoever adopted it.
                if state.read_text().split(") ")[1][0] == "Z":
                    return
            except (FileNotFoundError, ProcessLookupError):
                return
            time.sleep(0.05)
        self.fail("the cell's process is still running")

    def test_an_answer_too_large_to_return_says_so(self):
        r = self.cell("class P:\n  def _repr_html_(self): return 'a' * 50_000_000\nP()")
        self.assertEqual(r["error"]["name"], "OutputTooLarge")

    def test_a_cell_past_its_time_is_stopped_and_variables_stay(self):
        self.cell("x = 5")
        for slow in ("import time; time.sleep(60)", "while True: pass"):
            t = time.time()
            self.assertIsNone(self.cell(slow, timeout=1))
            r = self.cell("x")
            self.assertEqual((r["results"], r["stderr"]), ([{"text": "5", "main": True}], ""))
            self.assertLess(time.time() - t, 5)

    def test_code_that_ignores_the_interrupt_ends_with_the_kernel_and_the_next_cell_says_so(self):
        self.cell("x = 5")
        self.assertIsNone(self.cell("import signal; signal.signal(signal.SIGINT, signal.SIG_IGN)\nwhile True: pass", timeout=1))
        r = self.cell("'x' in globals()")
        self.assertEqual(r["results"], [{"text": "False", "main": True}])
        self.assertIn("variables from earlier cells are gone", r["stderr"])
        self.assertEqual(self.cell("1")["stderr"], "")

    def test_a_kernel_that_dies_in_a_cell_is_told_once(self):
        self.cell("x = 5")
        r = self.cell("import os, signal; os.kill(os.getpid(), signal.SIGKILL)")
        self.assertEqual(r["error"]["name"], "KernelDied")
        r = self.cell("'x' in globals()")
        self.assertEqual((r["results"], r["stderr"]), ([{"text": "False", "main": True}], ""))

    def test_a_kernel_that_died_between_cells_is_told(self):
        self.cell("x = 5")
        os.kill(self.pid(), signal.SIGKILL)
        self.assertIn("variables from earlier cells are gone", self.cell("1")["stderr"])

    def test_restart_does_not_wait_for_a_running_cell(self):
        self.cell("x = 5")
        p = subprocess.Popen([sys.executable, str(KERNEL), "run"], env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        p.stdin.write(b"while True: pass")
        p.stdin.close()
        time.sleep(0.5)
        t = time.time()
        self.restart()
        self.assertLess(time.time() - t, 3)
        self.assertEqual(json.loads(p.stdout.read())["error"]["name"], "KernelDied")
        p.stdout.close()
        p.wait()
        r = self.cell("'x' in globals()")
        self.assertEqual((r["results"], r["stderr"]), ([{"text": "False", "main": True}], ""))

    def test_cells_sent_together_share_one_kernel(self):
        ps = [subprocess.Popen([sys.executable, str(KERNEL), "run"], env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) for _ in range(5)]
        for p in ps:
            p.stdin.write(b"import os; os.getpid()")
            p.stdin.close()
        pids = set()
        for p in ps:
            pids.add(json.loads(p.stdout.read())["results"][0]["text"])
            p.stdout.close()
            p.wait()
        self.assertEqual(len(pids), 1)


if __name__ == "__main__":
    unittest.main()
