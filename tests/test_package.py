import tomllib
import unittest
from pathlib import Path

from juicenetcli import __version__


class PackageTests(unittest.TestCase):
    def test_metadata(self):
        project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text("utf8"))["project"]
        self.assertEqual(project["version"], __version__)
        self.assertEqual(set(project["scripts"]), {"jncli", "juicenetcli"})
        self.assertEqual(set(project["scripts"].values()), {"juicenetcli.main:main"})
