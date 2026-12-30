"""An extracted release collection should work without Git or an installed package."""
import io
import json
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

    def test_history_selection_checks_an_explicit_external_synthetic_directory(self):
        samples = ROOT / "examples" / "vrp-console"
        out = self.launch(f'1\n15\n1\n"{samples}"\n0\n', batch=os.name == "nt")
        self.assertIn(f"JuiceNetCLI {self.tag}  ·  已核对版本和源码", out)
        self.assertIn("独立清单一致", out)
        self.assertNotIn(str(samples), out)

    def test_numeric_selection_runs_preflight_without_example_files(self):
        out = self.launch("1\n14\n0\n", batch=os.name == "nt")
        self.assertIn(f"JuiceNetCLI {self.tag}  ·  已核对版本和源码", out)
        self.assertIn("E3004", out)
        self.assertIn("2/2 个目标通过预演，全程没有写入。", out)

    def test_download_probe_requires_all_versions_and_checks_only_selected_output(self):
        choose = runpy.run_path(str(SCRIPTS / "windows_restore.py"))["choose_history"]
        tags = [self.tag, "v0.7.0", "v0.1.0"]
        for tag in tags[1:]:
            (self.root / tag).mkdir()
        manifest = self.root / "versions.json"
        manifest.write_text(json.dumps([{"tag": tag} for tag in tags]), encoding="utf8")
        replies = ["6/6", "JuiceNetCLI v0.7.0   /   Offline lab", "default"]
        screens = [f"JuiceNetCLI {tag}  ·  已核对版本和源码\n{reply}" for tag, reply in zip(tags, replies)]
        demo = "2/2 个目标通过预演，全程没有写入。"
        screens.extend([f"JuiceNetCLI {self.tag}  ·  已核对版本和源码\n{demo}", screens[-1]])
        results = [subprocess.CompletedProcess([], 0, screen) for screen in screens]
        with patch("subprocess.run", side_effect=results) as run, patch("builtins.print"):
            choose(self.root, self.tag)
            self.assertEqual([call.kwargs["input"] for call in run.call_args_list],
                             [self.tag + "\n6\n0\n", "v0.7.0\n0\n", "v0.1.0\nshow vlan\n:exit\n",
                              "1\n14\n0\n", "3\nshow vlan\n:exit\n"])
        for index, stale in ((3, demo + "\n" + screens[0]), (4, screens[1])):
            wrong = results.copy()
            wrong[index] = subprocess.CompletedProcess([], 0, stale)
            with (patch("subprocess.run", side_effect=wrong), patch("builtins.print"),
                  self.assertRaisesRegex(SystemExit, "Could not run menu choice")):
                choose(self.root, self.tag)
        old = "6/6\n" + screens[0].splitlines()[0]
        with (
            patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, old)),
            self.assertRaisesRegex(SystemExit, "Could not select"),
        ):
            choose(self.root, self.tag)
        (self.root / "v0.6.0").mkdir()
        with patch("subprocess.run") as launch, self.assertRaisesRegex(SystemExit, "disagree"):
            choose(self.root, self.tag)
        launch.assert_not_called()

    def test_history_launcher_checks_both_entry_files_before_python(self):
        source = (self.root / "Versions.cmd").read_text("utf8")
        guard = source.index("for %%F in (versions.py versions.json)")
        self.assertLess(guard, source.index("python.exe"))
        self.assertIn('if "%%~zF"=="0" goto incomplete', source)

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_windows_history_launcher_never_succeeds_with_an_empty_entry_file(self):
        for name in ("versions.py", "versions.json"):
            path = self.root / name
            content = path.read_bytes()
            for missing in (True, False):
                with self.subTest(name=name, missing=missing):
                    if missing:
                        path.unlink()
                    else:
                        path.write_bytes(b"")
                    try:
                        out = self.launch("\n", status=1, batch=True)
                        self.assertIn("Extract the complete history ZIP", out)
                        self.assertNotIn("已核对版本和源码", out)
                    finally:
                        path.write_bytes(content)
        self.assertIn("6/6", self.launch(self.tag + "\n6\n0\n", batch=True))

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_windows_batch_starts_the_selected_tag(self):
        out = self.launch(self.tag + "\n6\n0\n", batch=True)
        self.assertIn("6/6", out)
