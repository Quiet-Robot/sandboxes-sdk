import contextlib
import io
import os
import tarfile
import tempfile
import unittest

from quietrobot_sandboxes._cli_workspace import _extract_tar, _tar_local_dir
from quietrobot_sandboxes.cli import main
from quietrobot_sandboxes.client import SandboxesError


def _archive(add):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        add(tar)
    return buf.getvalue()


def _file(tar, name, data=b"x"):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


class ExtractTests(unittest.TestCase):
    def test_plain_archive_is_unpacked(self):
        with tempfile.TemporaryDirectory() as d:
            _extract_tar(_archive(lambda t: _file(t, "a/b.txt", b"hi")), d)
            self.assertEqual(open(os.path.join(d, "a", "b.txt"), "rb").read(), b"hi")

    def test_parent_and_absolute_paths_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("../evil.txt", "a/../../evil.txt", "/tmp/evil.txt"):
                with self.assertRaises(SandboxesError):
                    _extract_tar(_archive(lambda t, n=name: _file(t, n)), d)

    def test_link_that_leaves_the_folder_is_refused(self):
        def add(tar):
            info = tarfile.TarInfo("l")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc"
            tar.addfile(info)

        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SandboxesError):
                _extract_tar(_archive(add), d)

    def test_a_link_inside_the_folder_is_kept_and_downloading_again_still_works(self):
        def add(tar):
            _file(tar, "packages/ui/index.js", b"ui")
            info = tarfile.TarInfo("packages/app/node_modules/ui")
            info.type = tarfile.SYMTYPE
            info.linkname = "../../../packages/ui"
            tar.addfile(info)

        data = _archive(add)
        with tempfile.TemporaryDirectory() as d:
            _extract_tar(data, d)
            # The link now exists on disk; a second download must resolve it from the folder that holds it.
            _extract_tar(data, d)
            self.assertEqual(open(os.path.join(d, "packages", "app", "node_modules", "ui", "index.js"), "rb").read(), b"ui")

    def test_device_entry_is_refused(self):
        def add(tar):
            info = tarfile.TarInfo("dev")
            info.type = tarfile.CHRTYPE
            tar.addfile(info)

        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SandboxesError):
                _extract_tar(_archive(add), d)


class PackTests(unittest.TestCase):
    def test_secrets_are_left_out_unless_asked_and_nested_git_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "sub", ".git"))
            for rel in ("app.py", ".env", ".env.local", "sub/.git/config", "sub/.npmrc", "sub/ok.txt", "id_ed25519", "id_ed25519.pub", "tls.pem"):
                with open(os.path.join(d, rel), "w") as f:
                    f.write("x")
            skipped = []
            data = _tar_local_dir(d, skipped)
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
                names = sorted(tar.getnames())
            self.assertEqual(names, ["app.py", "id_ed25519.pub", "sub", "sub/.git", "sub/.git/config", "sub/ok.txt"])
            self.assertEqual(sorted(skipped), [".env", ".env.local", "id_ed25519", "sub/.npmrc", "tls.pem"])
            everything = _tar_local_dir(d, None, include_secrets=True)
            with tarfile.open(fileobj=io.BytesIO(everything), mode="r:gz") as tar:
                self.assertIn(".env", tar.getnames())


class CodeFileTests(unittest.TestCase):
    def test_a_file_that_is_not_there_is_one_line(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "nope.py")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(main(["code", "sbx_1", path, "--api-key", "qr_test"]), 2)
            self.assertEqual(err.getvalue().splitlines()[-1], f"qr: can't read {path}: No such file or directory")


if __name__ == "__main__":
    unittest.main()
