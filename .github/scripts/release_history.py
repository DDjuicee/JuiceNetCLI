"""Build or independently verify a collection of numbered JuiceNetCLI releases."""
import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

VERSION = re.compile(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")


def git(*args):
    return subprocess.check_output(["git", *args], timeout=60)


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def releases(tag):
    """Find version bumps on the release line. A missing or moved tag is an error."""
    require(VERSION.fullmatch(tag), "Invalid release tag")
    first = "refs/tags/v0.1.0"
    last = "refs/tags/" + tag
    git("merge-base", "--is-ancestor", first, last)
    original = git("rev-parse", first + "^{commit}").decode().strip()
    commits = git("log", "--first-parent", "--reverse", "--format=%H", first + ".." + last).decode().splitlines()
    versions = {}
    previous = None
    pinned_here = False
    for commit in (original, *commits):
        manifest = tomllib.loads(git("show", commit + ":pyproject.toml").decode("utf8"))
        version = "v" + manifest["project"]["version"]
        if version != previous:
            require(previous is None or pinned_here, f"{previous} does not point to a matching commit")
            require(VERSION.fullmatch(version) and version not in versions, "Invalid version history")
            versions[version] = git("rev-parse", "refs/tags/" + version + "^{commit}").decode().strip()
            previous, pinned_here = version, False
        # The tested commit can follow an unsuccessful candidate with the same manifest version.
        if versions[version] == commit:
            pinned_here = True
    require(pinned_here, f"{previous} does not point to a matching commit")
    require(previous == tag and "v0.1.0" in versions, f"Incomplete history through {tag}")
    return versions


def contents(versions):
    """Generate file names and bytes directly from each tagged tree, never from the workspace."""
    index = [
        "JuiceNetCLI 版本合集",
        "",
        "请先完整解压到新文件夹，保留手头的项目和审计数据。",
        "需要 Python 3.11 或更高版本。Windows 用户双击最外层的 Versions.cmd，按编号或版本号选择。",
        "也可以运行 python -I -B -S -X utf8 versions.py。输入 0 退出。",
        "从 v0.8.0 开始，可在菜单选 6 运行离线自检。v0.1.0 会直接进入英文提示的模拟会话。",
        "所有版本仅供隔离实验。切换程序不会恢复设备配置或以前的练习进度。",
        "",
        "版本文件夹、对应的 Git 提交和功能",
    ]
    records = []
    for tag, commit in reversed(versions.items()):
        data = git("archive", "--format=zip", commit)
        with ZipFile(io.BytesIO(data)) as source:
            notes = source.read("CHANGELOG.md").decode("utf-8-sig")
            title = next((line.split(" · ", 1)[1] for line in notes.splitlines()
                          if line.startswith(f"## {tag[1:]} · ")), tag)
            if tag == "v0.1.0":
                title = "原始版本，英文模拟会话"
            index.append(f"{tag}  {commit}  {title}")
            modules = {}
            records.append({"tag": tag, "title": title, "modules": modules})
            for item in source.infolist():
                if item.is_dir():
                    continue
                name = item.filename
                path = PurePosixPath(name)
                require(not path.is_absolute() and ".." not in path.parts and "\\" not in name
                        and ":" not in name and path.as_posix() == name, "Invalid archive path")
                content = source.read(item)
                if path.parent == PurePosixPath("src/juicenetcli") and path.suffix == ".py":
                    modules[path.name] = hashlib.sha256(content).hexdigest()
                yield f"{tag}/{name}", content
            require({"__init__.py", "__main__.py", "main.py"} <= modules.keys(), f"Incomplete package {tag}")
    latest = versions[next(reversed(versions))]
    for name in ("Versions.cmd", "versions.py"):
        yield name, git("show", f"{latest}:.github/scripts/{name}")
    yield "versions.json", json.dumps(records, ensure_ascii=False, sort_keys=True).encode("utf8")
    yield "README.txt", ("\r\n".join(index) + "\r\n").encode("utf-8-sig")


def verify(versions, bundle, archive):
    heads = {ref: sha for sha, ref in (row.split() for row in
             git("bundle", "list-heads", str(bundle)).decode().splitlines())}
    expected = {"refs/tags/" + tag for tag in versions}
    require(set(heads) == expected | {"HEAD"}, "Unexpected bundle references")
    for ref in expected | {"HEAD"}:
        expected_id = versions[next(reversed(versions))] if ref == "HEAD" else git("rev-parse", ref).decode().strip()
        require(heads[ref] == expected_id, f"Bundle mismatch for {ref}")
    with ZipFile(archive) as saved:
        seen = set()
        for path, content in contents(versions):
            require(path.casefold() not in seen, f"Ambiguous Windows path {path}")
            seen.add(path.casefold())
            require(saved.read(path) == content, f"Wrong contents for {path}")
        require(len(saved.infolist()) == len(seen), "Unexpected or duplicate archive entry")
    print(f"Verified {len(versions)} version tags and {len(seen)} archive files")


def smoke(versions, archive):
    """Run only in the separate read-only recovery job after content verification."""
    with tempfile.TemporaryDirectory() as tmp:
        with ZipFile(archive) as saved:
            saved.extractall(tmp)
        for tag, commit in versions.items():
            folder = Path(tmp) / tag
            require((folder / "JuiceNetCLI.cmd").is_file(), f"Missing launcher for {tag}")
            args = [sys.executable, "-E", "-B", "-S", "-m", "juicenetcli"]
            actual = subprocess.check_output([*args, "--version"], cwd=folder / "src", timeout=15)
            require(actual.decode().strip() == "JuiceNetCLI " + tag[1:], f"Version mismatch for {tag}")
            for vendor, syntax, query in (("cisco", "huawei", "display vlan"),
                                          ("huawei", "cisco", "show vlan")):
                result = subprocess.run([*args, "simulate", "--ephemeral", "--vendor", vendor,
                                         "--syntax", syntax], input=query + "\n:exit\n",
                                        cwd=folder / "src", encoding="utf8", capture_output=True,
                                        timeout=20, check=True)
                require("default" in result.stdout, f"VLAN check failed for {tag} {vendor}")
            print(f"Recovered {tag} {commit} and verified both simulated directions")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build", "verify"))
    parser.add_argument("tag")
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    versions = releases(args.tag)
    name = args.folder / ("JuiceNetCLI-" + args.tag)
    bundle = Path(str(name) + ".bundle")
    archive = Path(str(name) + "-history.zip")
    if args.action == "build":
        require(git("rev-parse", "HEAD").decode().strip() == versions[args.tag], "Build from tag tip only")
        git("bundle", "create", str(bundle), *("refs/tags/" + v for v in versions), "HEAD")
        with ZipFile(archive, "x", compression=ZIP_DEFLATED) as saved:
            for path, content in contents(versions):
                saved.writestr(path, content)
    verify(versions, bundle, archive)
    if args.action == "verify":
        smoke(versions, archive)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf8") as out:
            print(f"History {args.action} · {len(versions)} releases through {args.tag}", file=out)


if __name__ == "__main__":
    main()
