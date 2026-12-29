"""Check public release downloads in a read-only Windows CI job."""
import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile


def verified(path: Path) -> Path:
    lines = (path.parent / "SHA256SUMS.txt").read_text(encoding="utf8").splitlines()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if lines.count(f"{digest}  {path.name}") != 1:
        raise SystemExit(f"Checksum mismatch for {path.name}")
    return path


def launch(folder: Path, tag: str) -> None:
    result = subprocess.run(["cmd.exe", "/d", "/c", "JuiceNetCLI.cmd", "--basic-terminal", "--lang", "en"],
                            cwd=folder, check=True, input="\n0\n", capture_output=True,
                            encoding="utf8", errors="replace", timeout=40)
    if f"JuiceNetCLI {tag}" not in result.stdout or "Restored and verified" not in result.stdout:
        raise SystemExit(f"Failed to launch the downloaded {tag} demo")
    print(f"Restored {tag} using {folder.name}/JuiceNetCLI.cmd")


def choose_history(folder: Path, latest: str) -> None:
    for tag in ("v0.1.0", "v0.18.3", latest):
        first = tag == "v0.1.0"
        data = tag + ("\nshow vlan\n:exit\n" if first else "\n6\n0\n")
        result = subprocess.run(["cmd.exe", "/d", "/c", "Versions.cmd"], cwd=folder, input=data,
                                check=True, capture_output=True, encoding="utf8", errors="replace", timeout=40)
        marker = f"JuiceNetCLI {tag}  ·  已核对版本和源码"
        if marker not in result.stdout or ("default" if first else "6/6") not in result.stdout:
            raise SystemExit(f"Could not select {tag} from the downloaded history")
        print(f"Selected {tag} from the downloaded Windows history")


def main() -> None:
    tag = os.environ["VERSIONS"].split()[0]
    version = tag.removeprefix("v")
    source = Path.cwd() / "published"
    name = f"JuiceNetCLI-{tag}"
    wheel = verified(source / f"juicenetcli-{version}-py3-none-any.whl")
    with tempfile.TemporaryDirectory(prefix="离线 测试 ") as tmp:
        root = Path(tmp)
        extracted = root / "ZIP;解压"
        for suffix, folder in ((".zip", name), ("-history.zip", tag)):
            with ZipFile(verified(source / (name + suffix))) as archive:
                archive.extractall(extracted)
            launch(extracted / folder, tag)
        choose_history(extracted, tag)
        clean = root / "empty"
        clean.mkdir()
        scripts = root / "venv" / "Scripts"
        subprocess.run([sys.executable, "-I", "-m", "venv", scripts.parent],
                       cwd=clean, timeout=120, check=True)
        subprocess.run([scripts / "python.exe", "-I", "-m", "pip", "install", "--no-index",
                        "--disable-pip-version-check", "--no-deps", wheel], cwd=clean, timeout=60, check=True)
        for command in ("jncli", "juicenetcli"):
            exe = scripts / f"{command}.exe"
            out = subprocess.check_output([exe, "--version"], cwd=clean, encoding="utf8", timeout=20)
            if out.strip() != f"JuiceNetCLI {version}":
                raise SystemExit(f"Installed {command} version mismatch")
            subprocess.run([exe, "check", "--json"], cwd=clean, timeout=60, check=True)
        print(f"Verified Windows offline installation of {wheel.name}")


if __name__ == "__main__":
    main()
