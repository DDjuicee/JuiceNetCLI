"""Compare visible package versions with this interpreter's running simulator."""
import json
import re
import sys
from importlib.metadata import distributions

from . import __version__
from .check import basic_checks


def _records() -> tuple[str, list[str]]:
    versions = set()
    try:
        for item in distributions(name="juicenetcli"):
            value = item.version
            # Only the project's numeric release format may appear in a diagnostic.
            if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2}", value):
                return "unreadable", []
            versions.add(value)
    except Exception:  # noqa: BLE001 - Metadata providers may include private paths in their errors.
        return "unreadable", []
    if not versions:
        return "not_found", []
    return ("matching" if versions == {__version__} else "mismatch"), sorted(versions)


def run_doctor(lang: str, *, as_json: bool = False, require_metadata: bool = False) -> int:
    zh = lang == "zh"
    python = ".".join(map(str, sys.version_info[:3]))
    venv = sys.prefix != sys.base_prefix
    state, versions = _records()
    valid = state == "matching" or (state == "not_found" and not require_metadata)
    if not as_json:
        print("安装检查 · 全程离线" if zh else "Offline installation check")
        print(("运行版本" if zh else "Running") + f"   JuiceNetCLI {__version__}   Python {python}")
        if zh:
            print("虚拟环境   " + ("已检测到" if venv else "未检测到"))
        else:
            print("Virtual environment   " + ("detected" if venv else "not detected"))
        if versions:
            print(("安装记录" if zh else "Package records") + "   " + ", ".join(versions))
        if state == "matching":
            print("安装记录与运行版本一致。" if zh else "Package records match the running version.")
        elif state == "mismatch":
            print("安装记录与运行版本不一致。" if zh else "Package records differ from the running version.")
        elif state == "unreadable":
            print("无法读取或识别安装记录。" if zh else "Could not read or recognize package records.")
        elif require_metadata:
            print("要求提供安装记录，但没有找到。" if zh else "Required package records are missing.")
        else:
            print("没有找到安装记录。直接运行解压包时可以继续。" if zh else
                  "No package records found. This is normal when running from an extracted ZIP.")
        if not valid:
            print("请将 ZIP 解压到新文件夹，或在新的独立虚拟环境中安装所需版本。" if zh else
                  "Extract the ZIP to a new folder or install the desired version in a new virtual environment.")
    checks = basic_checks(lang, quiet=as_json)
    passed = sum(item["ok"] for item in checks)
    ok = valid and passed == len(checks)
    if as_json:
        print(json.dumps({
            "scope": "installation", "version": __version__, "python": python,
            "virtual_environment": venv, "metadata": state, "metadata_required": require_metadata,
            "installed_versions": versions, "checks": checks, "ok": ok,
        }))
    else:
        print(f"{passed}/{len(checks)} " + ("项模拟检查通过" if zh else "simulator checks passed"))
        if not ok:
            print("检查未通过，请保留以上结果。" if zh else "Check failed. Keep the details above.")
    return 0 if ok else 1
