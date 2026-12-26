"""Read-only SSH exec transport. Only allowlisted queries ever reach OpenSSH."""
from __future__ import annotations

from copy import deepcopy
from ipaddress import IPv6Address
from pathlib import Path
import re
import subprocess
from typing import Protocol

from .drivers import Driver
from .errors import Error, clean
from .model import Intent, Port, Profile, State, Support
from .output import parse_brief
from .parser import QUERIES

ALLOWED = frozenset(q for group in QUERIES.values() for q in group.values())
REJECT = re.compile(
    r"(?im)^\s*(?:% *(?:invalid|incomplete|ambiguous|authorization|access denied|error|unrecognized)|"
    r"error:|unrecognized command|permission denied|command authorization failed)")
PAGER = re.compile(r"-+\s*more\s*-+", re.I)
SSH_CAUSES = {
    "E2001": ("目标可能未开机或地址不可达 / host may be down or unreachable",
              "SSH 服务可能未启用 / SSH service may be disabled",
              "防火墙或 ACL 可能拦截 / firewall or ACL may block the path",
              "路由可能不可达或设备响应过慢 / route may be missing or the device is slow"),
    "E2002": ("账号可能无权登录 / account may lack login permission",
              "密钥或 agent 可能不可用 / key or agent may be unavailable",
              "设备可能只接受其他认证方式 / device may require another authentication method"),
    "E2003": ("网络可能中断 / network may be interrupted",
              "SSH 服务可能拒绝连接 / SSH service may refuse the connection",
              "目标地址或端口可能不正确 / host or port may be wrong"),
    "E2004": ("主机密钥尚未写入 known_hosts / host key may be missing from known_hosts",
              "主机密钥可能已经变化 / host key may have changed",
              "known_hosts 文件可能不是当前目标 / known_hosts may belong to another target"),
}


def ssh_error(code: str, destination: str, hints: tuple[str, ...] = ()) -> Error:
    err = Error(code, destination, hints=hints or ("核实地址、端口、授权账户和主机指纹",))
    err.d.possible_causes = SSH_CAUSES.get(code, ())
    return err


class Transport(Protocol):
    host: str

    def query(self, command: str) -> str: ...


class OpenSSH:
    def __init__(self, host: str, port: int = 22, user: str | None = None,
                 timeout: int = 10, known_hosts: Path | None = None):
        if ":" in host:
            try:
                IPv6Address(host)
            except ValueError as exc:
                raise Error("E1003", "IPv6") from exc
        if (not re.fullmatch(r"[A-Za-z0-9:][A-Za-z0-9.:-]{0,252}", host) or
                not 1 <= port <= 65535 or not 1 <= timeout <= 120):
            raise Error("E1003", "host / port 1–65535 / timeout 1–120")
        self.host, self.timeout = host, timeout
        self.destination = f"{host}:{port}"
        args = ["ssh", "-F", "none", "-T", "-o", "StrictHostKeyChecking=yes",
                "-o", "BatchMode=yes", "-o", "UpdateHostKeys=no", "-o", "ForwardAgent=no",
                "-o", "ClearAllForwardings=yes", "-o", "PreferredAuthentications=publickey",
                "-o", f"ConnectTimeout={timeout}", "-p", str(port)]
        if known_hosts:
            path = known_hosts.resolve().as_posix()
            if not known_hosts.is_file() or re.search(r'["\r\n%$]', path):
                raise Error("E1003", "known_hosts")
            args += ["-o", f'UserKnownHostsFile="{path}"']
        if user:
            if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,127}", user):
                raise Error("E1003", "SSH user")
            args += ["-l", user]
        self.args = [*args, host]

    def query(self, command: str) -> str:
        if command not in ALLOWED:
            raise Error("E7002", "SSH query allowlist")
        try:
            result = subprocess.run([*self.args, command], stdin=subprocess.DEVNULL,
                                    capture_output=True, shell=False, timeout=self.timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ssh_error("E2001", self.destination,
                            ("检查目标地址、TCP 端口和到设备的路由",)) from exc
        except OSError as exc:
            raise ssh_error("E2003", self.destination, ("确认本机已安装 OpenSSH 客户端",)) from exc
        stderr = result.stderr.decode("utf8", "replace").lower()
        if result.returncode:
            if "host key" in stderr or "identification has changed" in stderr:
                raise ssh_error("E2004", self.destination,
                                ("通过独立可信渠道核对主机指纹，不要关闭校验",))
            if "permission denied" in stderr or "authentication failed" in stderr:
                raise ssh_error("E2002", self.destination, ("检查只读账号、密钥和 ssh-agent",))
            if "timed out" in stderr:
                raise ssh_error("E2001", self.destination, ("检查目标地址、TCP 端口和到设备的路由",))
            raise ssh_error("E2003" if result.returncode == 255 else "E5002", self.destination)
        text = clean(result.stdout.decode("utf8", "replace").replace("\r", ""))
        if match := REJECT.search(text):
            err = Error("E5002", command)
            err.d.failed_command = command
            err.d.device_raw_response = clean(text[match.start():].strip().splitlines()[0][:240])
            raise err
        if not text.strip() or PAGER.search(text):
            raise Error("E4002", "empty / paginated output")
        return text.strip("\n")


def identify(version: str) -> Profile:
    cisco = re.search(r"Cisco IOS(?:[ -]XE)? Software", version, re.I)
    huawei = re.search(r"Huawei Versatile Routing Platform|VRP \(R\) software", version, re.I)
    if bool(cisco) == bool(huawei):
        raise Error("E3003", "IOS / VRP identity")
    vendor = "cisco" if cisco else "huawei"
    if cisco:
        model = re.search(r"(?im)^(?:model number\s*:\s*|cisco +)([a-z0-9][\w.-]*\d[\w.-]*)", version)
        release = re.search(r"(?i)\bVersion\s+([\w().-]+)", version)
        system = "IOS XE" if "XE" in cisco.group().upper() else "IOS"
    else:
        model = re.search(r"(?im)^(?:Huawei +)?([a-z]+[a-z0-9.-]*\d[\w.-]*) +(?:routing |ethernet )?"
                          r"(?:switch |router )?uptime", version)
        release = re.search(r"(?i)\b(V\d{3}R\d{3}[\w.-]*|Version\s+[\d.]+)", version)
        system = "VRP"
    features = dict.fromkeys([*QUERIES[vendor], "hostname", "vlan", "vlan_name", "mode", "access_vlan",
                              "native", "allowed", "enabled", "address", "route", "description", "hsrp",
                              "license", "write_permission"], Support.UNKNOWN)
    features["version"] = Support.YES
    return Profile(vendor, model.group(1) if model else "unknown",
                   system + " " + (release.group(1) if release else "unknown"), features, {},
                   evidence="SSH · observed queries only")


def filtered_config(text: str) -> str:
    """Only show a narrow projection. Blank out free-form values, banners and secret bodies."""
    safe = re.compile(r"(?i)^(?:interface [\w./:-]+|vlan [0-9]+|(?:hostname|sysname) [\w.-]+|"
                      r"(?:no |undo )?shutdown|ip address [0-9.]+ [0-9.]+|"
                      r"(?:switchport mode|port link-type) (?:trunk|access)|"
                      r"(?:switchport access vlan|port default vlan) [0-9]+|"
                      r"switchport trunk native vlan [0-9]+|"
                      r"switchport trunk allowed vlan (?:none|(?:(?:add|remove) )?[0-9,-]+)|"
                      r"port trunk pvid vlan [0-9]+|"
                      r"(?:undo )?port trunk allow-pass vlan [0-9]+(?: (?:to )?[0-9]+)*)$")
    rows = [line for line in text.splitlines() if safe.fullmatch(line.strip())]
    return "[filtered / 仅显示白名单字段]\n" + "\n".join(rows)


class Remote:
    simulation = False
    view = "SSH exec / read-only"

    def __init__(self, transport: Transport):
        self.transport = transport
        self.connected = True
        for probe in ("show version", "display version"):
            try:
                self.profile = identify(transport.query(probe))
                break
            except Error as exc:
                if exc.d.error_code not in ("E3003", "E4002", "E5002") or probe == "display version":
                    raise
        self.state = State(transport.host)
        self.inventory_warning = ""
        try:
            self.read("brief")
        except Error as exc:
            if exc.d.error_code.startswith("E2"):
                raise
            self.inventory_warning = exc.d.error_code + " · inventory UNKNOWN"
        try:
            cfg = self.read("config")
            keyword = "hostname" if self.profile.vendor == "cisco" else "sysname"
            names = re.findall(rf"(?m)^{keyword} ([\w.-]+)$", cfg)
            if len(names) == 1:
                self.state.hostname = names[0]
        except Error as exc:
            if exc.d.error_code.startswith("E2"):
                raise

    def snapshot(self) -> State:
        return deepcopy(self.state)

    def read(self, key: str) -> str:
        if key not in QUERIES[self.profile.vendor]:
            raise Error("E7002")
        try:
            text = self.transport.query(QUERIES[self.profile.vendor][key])
        except Error as exc:
            if exc.d.error_code.startswith("E2"):
                self.connected = False
            raise
        if key == "brief":
            rows = parse_brief(text, self.profile.vendor)
            self.state.ports = {row.name: Port(0) for row in rows}
            if not rows:
                self.profile.features[key] = Support.UNKNOWN
                self.inventory_warning = "E4002 · inventory UNKNOWN"
                return text
            self.inventory_warning = ""
        self.profile.features[key] = Support.YES
        return filtered_config(text) if key == "config" else text

    def preview(self, op: Intent) -> str:
        # No synthetic baseline, no generic passthrough, no execution route.
        if op.resource != "device" or op.prop != "hostname":
            raise Error("E3003", f"{op.prop or op.resource} · SSH read-only", hints=(":capabilities",))
        c = self.profile.vendor == "cisco"
        cfg = self.read("config")
        keyword = "hostname" if c else "sysname"
        old = re.findall(rf"(?m)^{keyword} ([\w.-]+)$", cfg)
        if len(old) != 1:
            raise Error("E3003", keyword)
        driver = Driver(self.profile.vendor)
        self.profile.features["hostname"] = Support.MAYBE
        delta = driver.hostname(str(op.value)) if op.value != old[0] else "∅"
        return (f"SSH DRY-RUN · L3 · CONDITIONAL · write blocked\n{old[0]} → {op.value}\n"
                f"{delta}\nUNKNOWN · permissions / activation / rollback")
