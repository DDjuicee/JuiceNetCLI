import tomllib
import unittest
from pathlib import Path

from juicenetcli import __version__


class PackageTests(unittest.TestCase):
    def test_release_identity(self):
        root = Path(__file__).parents[1]
        self.assertRegex(__version__, r"^(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}$")
        latest = (root / "CHANGELOG.md").read_text("utf8").split("\n## ", 2)[1]
        heading, notes = latest.split("\n", 1)
        self.assertTrue(heading.startswith(f"{__version__} · "))
        self.assertIn("\n- ", notes)
        self.assertIn(f"JuiceNetCLI-v{__version__}.zip", (root / "README.md").read_text("utf8"))
        self.assertIn(f"juicenetcli-{__version__}-py3-none-any.whl", (root / "README.md").read_text("utf8"))

    def test_metadata(self):
        project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text("utf8"))["project"]
        self.assertEqual(project["version"], __version__)
        self.assertEqual(set(project["scripts"]), {"jncli", "juicenetcli"})
        self.assertEqual(set(project["scripts"].values()), {"juicenetcli.main:main"})
