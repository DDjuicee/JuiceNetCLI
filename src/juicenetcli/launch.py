"""Interactive destination selection. All connections still use the regular CLI entry points."""
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .errors import Error
from .ssh import validate_host, validate_user

_MENU = """  E   本机华为 eNSP     Windows，接受 Cisco IOS 和 Huawei VRP 命令
  H   SSH 连接华为      输入 Cisco IOS 命令
  C   SSH 连接 Cisco     输入 Huawei VRP 命令

  L   离线工具           模拟、预演、恢复与文件检查，原有编号 1–15 仍可用
  0   退出"""
_MENU_EN = """  E   Local Huawei eNSP   Windows, accepts Cisco IOS and Huawei VRP commands
  H   SSH to Huawei       Use Cisco IOS commands
  C   SSH to Cisco        Use Huawei VRP commands

  L   Offline tools       Simulation, preview, recovery and files. Shortcuts 1–15 still work
  0   Exit"""


@dataclass(frozen=True)
class Launch:
    argv: tuple[str, ...]
    initial: str = ""


class _Cancel(Exception):
    pass


def _answer(prompt: str) -> str:
    value = input(prompt)
    if len(value) > 1024 or not value.isprintable():
        raise Error("E1003")
    value = value.strip()
    if value.casefold() == ":exit":
        raise _Cancel
    return value


def _local_path(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
    if (not value.strip() or value.startswith("-") or '"' in value or "://" in value
            or value.replace("\\", "/").startswith("//")):
        raise Error("E1003", "local path")
    return value


def _ensp(lang: str) -> Launch:
    zh = lang == "zh"
    print("请先启动节点，保持用户视图空闲。第一次有效查询时才连接。" if zh else
          "Start the node and leave its user prompt idle. The first valid query connects.")
    project = _local_path(_answer("本机工程 (.topo) > " if zh else "Local project (.topo) > "))
    if Path(project).suffix.lower() != ".topo":
        raise Error("E1003", ".topo")
    node = _answer("画布上的节点名 > " if zh else "Node label > ")
    if not node or node.startswith("-"):
        raise Error("E1003", "eNSP node")
    print("sh ver    /    sh ip int br    /    dis ip int br    /    :exit")
    return Launch(("ensp-connect", project, "--node=" + node, "--lang", lang))


def _ssh(target: str, lang: str, terminal: str, ephemeral: bool) -> Launch:
    zh = lang == "zh"
    print("仅连接已授权的设备。请预先核对主机密钥并备妥公钥认证。不要输入密码。" if zh else
          "Authorized devices only. Verify the host key and prepare public-key authentication first. "
          "Do not enter a password.")
    host = _answer("主机名或 IP > " if zh else "Hostname or IP > ")
    validate_host(host)
    user = _answer("SSH 用户名 [默认账号] > " if zh else "SSH username [default] > ")
    if user:
        validate_user(user)
    port = _answer("SSH 端口 [22] > " if zh else "SSH port [22] > ") or "22"
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise Error("E1003", "SSH port 1–65535")
    hosts = _answer("known_hosts 文件 [默认路径] > " if zh else "known_hosts file [default] > ")
    options = ["connect", host, "--target", target, "--port", port, "--lang", lang, terminal]
    if user:
        options.extend(["--user", user])
    if hosts:
        options.append("--known-hosts=" + _local_path(hosts))
    if ephemeral:
        options.append("--ephemeral")
    address = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    direction = "Cisco IOS → Huawei VRP" if target == "huawei" else "Huawei VRP → Cisco IOS"
    print(f"\n{direction}   /   {address}")
    print("连接后只查询版本。回车取消。" if zh else
          "Only the version is read on connection. Press Enter to cancel.")
    if _answer("输入 CONNECT 或 连接 继续 > " if zh else "Type CONNECT to continue > ").casefold() not in (
            "connect", "连接"):
        raise _Cancel
    print("sh ver    /    sh ip int br    /    :exit" if target == "huawei" else
          "dis ver    /    dis ip int br    /    :exit")
    return Launch(tuple(options))


def choose(lang: str, *, basic: bool, ephemeral: bool) -> Launch | None:
    """Collect one explicit destination. Return arguments, never shell text."""
    zh = lang == "zh"
    terminal = "--basic-terminal" if basic else "--enhanced-terminal"
    while True:
        selection = ""
        print(f"JuiceNetCLI v{__version__}   /   " + ("设备连接 · 只读" if zh else "Devices · read-only"))
        print(_MENU if zh else _MENU_EN)
        try:
            selection = _answer("\n选择目标 [0] > " if zh else "\nSelect destination [0] > ").casefold()
            if selection in ("", "0", "q", "exit"):
                return None
            if selection == "l" or selection in {str(i) for i in range(1, 16)}:
                return Launch(("start", "--lang", lang, terminal), "" if selection == "l" else selection)
            if selection not in ("e", "h", "c"):
                raise Error("E1003", "E / H / C / L / 0")
            print("输入 :exit 返回。" if zh else "Enter :exit to go back.")
            if selection == "e":
                return _ensp(lang)
            return _ssh("huawei" if selection == "h" else "cisco", lang, terminal, ephemeral)
        except _Cancel:
            if selection in ("e", "h", "c"):
                continue
            return None
        except EOFError:
            return None
        except Error as exc:
            print(exc.d.render(lang, "brief"), file=sys.stderr)
