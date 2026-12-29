"""Exercise recovery checks without starting git or publishing any artifacts."""
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

SCRIPT = Path(__file__).parents[1] / ".github" / "scripts" / "release_history.py"
spec = importlib.util.spec_from_file_location("release_history", SCRIPT)
history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history)


class HistoryTests(unittest.TestCase):
    def test_rejects_incorrect_or_repeated_tags(self):
        with patch.object(history, "git") as git:
            for tag in ("HEAD", "v1.0", "v1.00.0", "../v1.0.0", "v0.2.0\n"):
                with self.assertRaises(SystemExit):
                    history.releases(tag)
            git.assert_not_called()
            git.side_effect = [b"", b"a\n", b"b\n", b'[project]\nversion = "0.1.0"', b"a\n",
                               b'[project]\nversion = "0.2.0"', b"wrong\n"]
            with self.assertRaisesRegex(SystemExit, "does not point"):
                history.releases("v0.2.0")

    def test_release_points_to_the_tested_fix_after_a_failed_candidate(self):
        first = b'[project]\nversion = "0.1.0"'
        second = b'[project]\nversion = "0.2.0"'
        with patch.object(history, "git", side_effect=[b"", b"a\n", b"b\nc\n", first, b"a\n",
                                                      second, b"c\n", second]):
            self.assertEqual(history.releases("v0.2.0"), {"v0.1.0": "a", "v0.2.0": "c"})
        with patch.object(history, "git", side_effect=[b"", b"a\n", b"b\nc\n", first, b"b\n", second]), \
                self.assertRaisesRegex(SystemExit, "does not point"):
            history.releases("v0.2.0")

    def test_same_version_metadata_change_is_not_a_second_release(self):
        first = b'[project]\nversion = "0.1.0"'
        with patch.object(history, "git", side_effect=[b"", b"a\n", b"b\nc\n", first, b"a\n",
                                                      first, b'[project]\nversion = "0.2.0"', b"c\n"]):
            self.assertEqual(history.releases("v0.2.0"), {"v0.1.0": "a", "v0.2.0": "c"})

    def test_malformed_source_paths_are_not_used(self):
        for name in ("../bad.py", "/outside", "C:/Windows/file"):
            data = io.BytesIO()
            with ZipFile(data, "w") as source:
                source.writestr("CHANGELOG.md", "old")
                source.writestr(name, "bad")
            with patch.object(history, "git", return_value=data.getvalue()), \
                    self.assertRaisesRegex(SystemExit, "Invalid archive path"):
                list(history.contents({"v0.1.0": "a"}))

    def test_unexpected_ref_or_wrong_content_is_rejected_before_execution(self):
        versions = {"v0.1.0": "a"}
        heads = b"annotated refs/tags/v0.1.0\na HEAD\n"
        entries = {"v0.1.0/file": b"original", "README.txt": b"index"}
        with tempfile.TemporaryDirectory() as tmp, patch.object(history, "contents", return_value=entries.items()):
            archive = Path(tmp) / "history.zip"
            with patch.object(history, "git", return_value=heads + b"b refs/heads/other\n"), \
                    self.assertRaisesRegex(SystemExit, "Unexpected bundle"):
                history.verify(versions, "repo.bundle", archive)
            for error, files in (("Wrong contents", {**entries, "v0.1.0/file": b"changed"}),
                                 ("Unexpected or duplicate", {**entries, "extra": b"unexpected"})):
                with ZipFile(archive, "w") as saved:
                    for path, content in files.items():
                        saved.writestr(path, content)
                with patch.object(history, "git", side_effect=[heads, b"annotated\n"]), \
                        self.assertRaisesRegex(SystemExit, error):
                    history.verify(versions, "repo.bundle", archive)
