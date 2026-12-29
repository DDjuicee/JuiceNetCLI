"""An extracted release collection should work without Git or an installed package."""
import io
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from juicenetcli import __version__

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".github" / "scripts"


class HistoryMenuTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="版本;测试 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tag = "v" + __version__
        source = io.BytesIO()
        with ZipFile(source, "w") as z:
            z.writestr("CHANGELOG.md", f"## {__version__} · 离线演示\n")
            for module in (ROOT / "src" / "juicenetcli").glob("*.py"):
                z.write(module, module.relative_to(ROOT).as_posix())

        def git(action, *args):
            if action == "archive":
                return source.getvalue()
            self.assertEqual(action, "show")
            return (SCRIPTS / args[-1].split("/")[-1]).read_bytes()

        contents = runpy.run_path(str(SCRIPTS / "release_history.py"))["contents"]
        with patch.dict(contents.__globals__, {"git": git}):
            for name, data in contents({self.tag: "a" * 40}):
                path = self.root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)

    def launch(self, data, status=0, *, batch=False):
        command = (["cmd.exe", "/d", "/c", "Versions.cmd"] if batch else
                   [sys.executable, "-I", "-B", "-S", "-X", "utf8", "versions.py"])
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), JNCLI_HOME=str(self.root / "audit"))
        env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
        result = subprocess.run(command, check=False, cwd=self.root, env=env, timeout=40,
                                input=data, encoding="utf8", errors="replace", capture_output=True)
        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, status, out)
        self.assertFalse((self.root / "audit").exists())
        self.assertNotIn("Traceback", out)
        return out

    def test_selection_keeps_buffered_input_and_ignores_unlisted_code(self):
        (self.root / self.tag / "src" / "juicenetcli" / "extra.py").write_text("raise RuntimeError()")
        out = self.launch("\ufeff../x\n1\n6\n0\n")
        self.assertIn("没有这个版本", out)
        self.assertIn("离线演示", out)
        self.assertIn("已核对版本和源码", out)
        self.assertIn("6/6", out)
        self.assertNotIn("已核对版本和源码", self.launch("0\n"))

    def test_missing_module_or_changed_bytes_never_start_an_installed_copy(self):
        module = self.root / self.tag / "src" / "juicenetcli" / "__main__.py"
        module.write_text("raise RuntimeError('modified source')", encoding="utf8")
        self.assertIn("未启动", self.launch(self.tag + "\n", 1))
        module.unlink()
        self.assertIn("未启动", self.launch(__version__ + "\n", 1))

    def test_inventory_mismatch_and_directory_escape(self):
        path = self.root / "versions.json"
        raw = path.read_text(encoding="utf8")
        for candidate in ("v9999.0.0", "../x"):
            path.write_text(raw.replace(self.tag, candidate), encoding="utf8")
            if candidate.startswith("v"):
                (self.root / self.tag).rename(self.root / candidate)
            self.assertIn("未启动", self.launch("1\n", 1))

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_windows_batch_starts_the_selected_tag(self):
        out = self.launch(self.tag + "\n6\n0\n", batch=True)
        self.assertIn("6/6", out)
