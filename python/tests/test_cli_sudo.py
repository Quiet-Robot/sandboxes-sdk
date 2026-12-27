import argparse
import unittest
from unittest import mock

from quietrobot_sandboxes import _cli_workspace as w
from quietrobot_sandboxes import cli


def _parse(argv):
    p = argparse.ArgumentParser()
    subs = p.add_subparsers()

    def add(name, fn, help="", aliases=()):
        s = subs.add_parser(name, aliases=list(aliases))
        s.set_defaults(fn=fn)
        return s

    with mock.patch.object(w, "create_args", lambda r: None):
        w.add_exec_and_run_parsers(add, None)
    w.add_interactive_and_port_parsers(add, argparse.ArgumentParser(add_help=False))
    return p.parse_args(argv)


class SudoFlagTests(unittest.TestCase):
    def _sent(self, *flags):
        sbx = mock.Mock()
        sbx.spawn.return_value = mock.Mock(execution={}, id="exe_1")
        a = _parse(["exec", *flags, "--background", "sbx_1", "--", "true"])
        a.json = True
        with mock.patch.object(w, "_print"):
            w._run(sbx, "true", a)
        return sbx.spawn.call_args.kwargs["sudo"]

    def test_exec(self):
        self.assertIsNone(self._sent())
        self.assertEqual(self._sent("--sudo"), "auto")
        self.assertEqual(self._sent("--sudo-keep"), "keep")
        self.assertEqual(self._sent("--sudo", "--sudo-keep"), "keep")

    def test_shell(self):
        for flags, sudo in (([], None), (["--sudo-keep"], "keep")):
            qr = mock.Mock()
            qr.get.return_value.terminal.return_value.execution = {"status": "pending_approval"}
            w.cmd_shell(qr, _parse(["shell", *flags, "sbx_1"]))
            self.assertEqual(qr.get.return_value.terminal.call_args.kwargs["sudo"], sudo)

    def test_shell_reads_its_options_after_the_id_too(self):
        for argv, cmd, sudo in (
            (["shell", "sbx_1"], None, None),
            (["shell", "sbx_1", "--sudo-keep"], None, "keep"),
            (["terminal", "sbx_1", "--sudo-keep", "--", "tmux", "new"], "tmux new", "keep"),
            (["shell", "sbx_1", "--sudo-keep", "htop", "-d", "5"], "htop -d 5", "keep"),
            # After the program's name, it is the program's.
            (["terminal", "sbx_1", "tool", "--sudo-keep"], "tool --sudo-keep", None),
        ):
            qr = mock.Mock()
            qr.get.return_value.terminal.return_value.execution = {"status": "pending_approval"}
            with mock.patch.object(cli, "Sandboxes", return_value=qr):
                cli.main(argv)
            sent = qr.get.return_value.terminal.call_args.kwargs
            self.assertEqual((sent["cmd"], sent["sudo"]), (cmd, sudo), argv)


if __name__ == "__main__":
    unittest.main()
