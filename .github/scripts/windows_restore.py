"""Check public release downloads in a read-only Windows CI job."""
import hashlib
import json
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
    # Feed both shipped lessons to the same menu, just like a redirected answer file.
    answers = ["", "9", "14"]
    check_ensp = tuple(map(int, tag[1:].split("."))) >= (0, 39, 0)
    if check_ensp:
        # Exercise Explorer-style quotes, spaces and UTF-8 via stdin, never as a shell command.
        samples = folder.resolve() / "examples" / "vrp-console"
        answers.extend(("15", "1", f'"{samples}"'))
    for choice, target in (("12", "huawei"), ("13", "cisco")):
        example = folder / "examples" / f"practice-trunk-{target}.jncli"
        answers.extend((choice, example.read_text(encoding="utf8").rstrip("\n")))
    answers.append("0")
    with tempfile.TemporaryFile("w+b") as stream:
        stream.write(("\n".join(answers) + "\n").encode("utf-8-sig"))
        stream.seek(0)
        result = subprocess.run(["cmd.exe", "/d", "/c", "JuiceNetCLI.cmd", "--basic-terminal", "--lang", "en"],
                                cwd=folder, check=True, stdin=stream, capture_output=True,
                                encoding="utf8", errors="replace", timeout=40)
    if f"JuiceNetCLI {tag}" not in result.stdout or "Restored and verified" not in result.stdout:
        raise SystemExit(f"Failed to launch the downloaded {tag} demo")
    if "Offline installation check" not in result.stdout or "6/6 simulator checks passed" not in result.stdout:
        raise SystemExit(f"Failed to check the downloaded {tag} installation from the menu")
    if (result.stdout.count("Actual VLANs remain 10, 20, 30. No writes.") != 2
            or "port trunk allow-pass vlan 40" not in result.stdout
            or "switchport trunk allowed vlan add 40" not in result.stdout):
        raise SystemExit(f"Failed to complete both trunk lessons for {tag}")
    if "2/2 targets passed preflight. No writes." not in result.stdout or "E3004" not in result.stdout:
        raise SystemExit(f"Dual-target preflight walkthrough failed for {tag}")
    if check_ensp:
        if ("2 interfaces · 1 page" not in result.stdout or "All four status counts match." not in result.stdout
                or "interfaces match the independent reference." not in result.stdout
                or str(samples) in result.stdout or "EXAMPLE-SW" in result.stdout):
            raise SystemExit(f"Offline Huawei console check failed for {tag}")
        print(f"Verified menu option 15 with synthetic Huawei files in {folder.name}")
    print(f"Verified menu option 14 in {folder.name}")
    print(f"Verified both trunk lessons in {folder.name}")
    print(f"Verified menu option 9 in {folder.name}")
    print(f"Restored {tag} using {folder.name}/JuiceNetCLI.cmd")


def choose_history(folder: Path, latest: str) -> None:
    records = json.loads((folder / "versions.json").read_text(encoding="utf8"))
    tags = [item["tag"] for item in records]
    folders = {p.name for p in folder.glob("v*") if p.is_dir()}
    if (not tags or tags[0] != latest or tags[-1] != "v0.1.0" or len(tags) != len(folders)
            or set(tags) != folders):
        raise SystemExit("Windows selector and version folders disagree")
    for tag in tags:
        if tag == "v0.1.0":
            commands, expected = "show vlan\n:exit\n", "default"
        elif tuple(map(int, tag[1:].split("."))) < (0, 8, 0):
            commands, expected = "0\n", f"JuiceNetCLI {tag}   /"
        else:
            commands, expected = "6\n0\n", "6/6"
        data = tag + "\n" + commands
        result = subprocess.run(["cmd.exe", "/d", "/c", "Versions.cmd"], cwd=folder, input=data,
                                check=True, capture_output=True, encoding="utf8", errors="replace", timeout=40)
        marker = f"JuiceNetCLI {tag}  ·  已核对版本和源码"
        _, found, output = result.stdout.partition(marker)
        if not found or expected not in output:
            raise SystemExit(f"Could not select {tag} from the downloaded history")
        print(f"Selected {tag} from the downloaded Windows history")
    print(f"Verified {len(tags)} releases through Versions.cmd on Windows")
    # Check the menu by number too. Run the built-in demo from the isolated
    # module copy, where working-tree scripts and examples are unavailable.
    for number, tag, commands, expected in (
        (1, latest, "14\n0\n", "2/2 个目标通过预演，全程没有写入。"),
        (len(tags), "v0.1.0", "show vlan\n:exit\n", "default"),
    ):
        result = subprocess.run(["cmd.exe", "/d", "/c", "Versions.cmd"], cwd=folder,
                                input=f"{number}\n{commands}", check=True, capture_output=True,
                                encoding="utf8", errors="replace", timeout=40)
        _, found, output = result.stdout.partition(f"JuiceNetCLI {tag}  ·  已核对版本和源码")
        if not found or expected not in output:
            raise SystemExit(f"Could not run menu choice {number} for {tag}")
        print(f"Verified numeric selection {number} for {tag}")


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
        scripts = root / f".venv-{version}" / "Scripts"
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
            subprocess.run([exe, "doctor", "--require-metadata", "--json"], cwd=clean, timeout=60, check=True)
        print(f"Verified Windows offline installation of {wheel.name}")


if __name__ == "__main__":
    main()
