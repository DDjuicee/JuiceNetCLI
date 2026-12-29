"""Run a numbered JuiceNetCLI release from a downloaded history ZIP, without installing it."""
import hashlib
import json
import re
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
FILE = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*\.py")


def catalogue(root):
    records = json.loads((root / "versions.json").read_text(encoding="utf8"))
    if not isinstance(records, list) or not records:
        raise ValueError("empty catalogue")
    seen = set()
    for record in records:
        tag = record["tag"]
        if not TAG.fullmatch(tag) or tag in seen or not record["title"].isprintable():
            raise ValueError("invalid release")
        seen.add(tag)
    return records


def choose(records):
    print("JuiceNetCLI  ·  选择历史版本")
    print("只启动离线模拟器，不替换已安装的程序。旧版保留当时的限制。\n")
    for index, record in enumerate(records, 1):
        print(f"{index:>3}  {record['tag']:<13}  {record['title']}")
    while True:
        try:
            prompt = "\n输入编号或版本号，例如 v0.1.0，输入 0 退出 > "
            if sys.stdin.isatty():
                line = input(prompt)
            else:
                # Leave the text decoder unused so each release can set its own pipe encoding.
                print(prompt, end="", flush=True)
                line = sys.stdin.buffer.readline(256).decode("utf-8-sig")
                if len(line) >= 256:
                    raise ValueError("invalid selection")
            key = line.strip().lower()
        except EOFError:
            return None
        if key in ("", "0", "q", "exit"):
            return None
        for index, record in enumerate(records, 1):
            if key in (str(index), record["tag"], record["tag"][1:]):
                return record
        print("没有这个版本，请按列表重新选择。")


def prepare(root, record, scratch):
    """Copy only the indexed, byte-verified modules. Ignore stale site packages and bytecode."""
    source = root / record["tag"] / "src" / "juicenetcli"
    package = scratch / "juicenetcli"
    modules = record["modules"]
    if not isinstance(modules, dict) or not {"__init__.py", "__main__.py", "main.py"} <= modules.keys():
        raise ValueError("missing entry point")
    package.mkdir()
    for name, digest in modules.items():
        if not FILE.fullmatch(name):
            raise ValueError("invalid module")
        path = source / name
        if path.resolve() != path:
            raise ValueError("redirected module")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("source mismatch")
        with (package / name).open("xb") as dest:
            dest.write(data)
    result = subprocess.run([sys.executable, "-E", "-S", "-B", "-X", "utf8", "-m", "juicenetcli", "--version"],
                            cwd=scratch, check=False, capture_output=True, timeout=20)
    if result.returncode or result.stdout.strip() != ("JuiceNetCLI " + record["tag"][1:]).encode():
        raise ValueError("wrong release")


def main():
    root = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="JuiceNetCLI ") as tmp:
        try:
            record = choose(catalogue(root))
            if record is None:
                return 0
            prepare(root, record, Path(tmp))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
            print("未启动。无法核对版本或源文件，请检查下载校验值并重新完整解压到新文件夹。", file=sys.stderr)
            return 1
        tag = record["tag"]
        print(f"\nJuiceNetCLI {tag}  ·  已核对版本和源码", flush=True)
        args = ["start"]
        if tag == "v0.1.0":
            print("第一版使用英文提示。输入 show vlan 查询，输入 :exit 退出。", flush=True)
            args = ["simulate", "--vendor", "huawei", "--syntax", "cisco", "--ephemeral"]
        # Preserve the input stream, including lines buffered after the menu choice.
        sys.path.insert(0, tmp)
        sys.argv = ["juicenetcli", *args]
        runpy.run_module("juicenetcli", run_name="__main__", alter_sys=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
