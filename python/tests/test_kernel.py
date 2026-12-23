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
        return int(Path(self.tmp.name, ".qr", "kernel3.pid").read_text())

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
        self.assertEqual(self.cell("x + 1")["results"], [{"text": "21"}])
        self.assertEqual(self.cell("1/0")["error"]["name"], "ZeroDivisionError")
        self.assertEqual(self.cell("import sys; sys.exit(3)")["error"]["name"], "SystemExit")
        self.assertEqual(self.cell("x")["results"], [{"text": "20"}])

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
        self.assertEqual((r["results"], r["error"]), ([{"text": "J"}], None))
        r = self.cell("class R:\n  def __repr__(self): raise ValueError('no')\nR()")
        self.assertEqual(r["error"]["name"], "ValueError")
        self.assertEqual(self.cell("x")["results"], [{"text": "5"}])
        os.kill(self.pid(), 0)

    def test_a_picture_may_come_with_metadata(self):
        r = self.cell("class P:\n  def __repr__(self): return 'P'\n  def _repr_png_(self): return b'png', {'width': 9}\nP()")
        self.assertEqual(r["results"], [{"text": "P", "png": "cG5n"}])
        r = self.cell("class P:\n  def __repr__(self): return 'P'\n  def _repr_png_(self): return 7\nP()")
        self.assertEqual(r["results"], [{"text": "P"}])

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
        self.assertEqual(r["results"], [{"text": "True"}])
        self.assertEqual(self.cell("pid > 0", timeout=5)["results"], [{"text": "True"}])

    def test_restart_ends_the_processes_a_cell_started(self):
        pid = int(self.cell("import subprocess; subprocess.Popen(['sleep', '60']).pid")["results"][0]["text"])
        self.restart()
        state = Path("/proc", str(pid), "stat")
        for _ in range(50):
            # Z: ended, and waiting for whoever adopted it.
            if not state.exists() or state.read_text().split(") ")[1][0] == "Z":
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
            self.assertEqual((r["results"], r["stderr"]), ([{"text": "5"}], ""))
            self.assertLess(time.time() - t, 5)

    def test_code_that_ignores_the_interrupt_ends_with_the_kernel_and_the_next_cell_says_so(self):
        self.cell("x = 5")
        self.assertIsNone(self.cell("import signal; signal.signal(signal.SIGINT, signal.SIG_IGN)\nwhile True: pass", timeout=1))
        r = self.cell("'x' in globals()")
        self.assertEqual(r["results"], [{"text": "False"}])
        self.assertIn("variables from earlier cells are gone", r["stderr"])
        self.assertEqual(self.cell("1")["stderr"], "")

    def test_a_kernel_that_dies_in_a_cell_is_told_once(self):
        self.cell("x = 5")
        r = self.cell("import os, signal; os.kill(os.getpid(), signal.SIGKILL)")
        self.assertEqual(r["error"]["name"], "KernelDied")
        r = self.cell("'x' in globals()")
        self.assertEqual((r["results"], r["stderr"]), ([{"text": "False"}], ""))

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
        self.assertEqual((r["results"], r["stderr"]), ([{"text": "False"}], ""))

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
