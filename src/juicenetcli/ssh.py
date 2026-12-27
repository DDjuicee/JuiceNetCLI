"""Read-only SSH exec transport. Only allowlisted queries ever reach OpenSSH."""
from __future__ import annotations

import re
import subprocess
from copy import deepcopy
from ipaddress import IPv6Address
from pathlib import Path
from typing import Protocol

from .drivers import Driver
from .errors import Error, clean
from .model import Intent, Port, Profile, State, Support, Vendor
from .output import Row, parse_inventory
from .parser import QUERIES

ALLOWED = frozenset(q for group in QUERIES.values() for q in group.values())
REJECT = re.compile(
    r"(?im)^\s*(?:% *(?:invalid|incomplete|ambiguous|authorization|access denied|error|unrecognized)|"
    r"error:|unrecognized command|permission denied|command authorization failed)")
PAGER = re.compile(r"-+\s*more\s*-+", re.IGNORECASE)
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
    err = Error(code, hints=hints or ("核实地址、端口、授权账户和主机指纹",))
    err.d.destination = destination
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
        self.destination = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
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
        return checked_output(command, result.stdout.decode("utf8", "replace")).strip("\n")


def checked_output(command: str, output: str) -> str:
    """Apply the same rejection, paging and redaction checks to live and saved output."""
    text = clean(output.replace("\r\n", "\n").replace("\r", "\n"))
    if match := REJECT.search(text):
        err = Error("E5002", command)
        err.d.failed_command = command
        err.d.device_raw_response = clean(text[match.start():].strip().splitlines()[0][:240])
        raise err
    if not text.strip() or PAGER.search(text):
        raise Error("E4002", "empty / paginated output")
    return text


def identify(version: str) -> Profile:
    cisco = re.search(r"Cisco IOS(?:[ -]XE)? Software", version, re.IGNORECASE)
    huawei = re.search(r"Huawei Versatile Routing Platform|VRP \(R\) software", version, re.IGNORECASE)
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


def _outside_banners(text: str):
    """Skip common delimited banners. Stop if a banner has no observable boundary."""
    delimiter = ""
    for line in text.splitlines():
        stripped = line.strip()
        if delimiter:
            if stripped.endswith(delimiter):
                delimiter = ""
            continue
        match = re.match(r"(?i)^(?:banner\s+\S+|header\s+\S+\s+information)(?:\s+(.*))?$", stripped)
        if not match:
            yield line
            continue
        body = match.group(1)
        if not body:
            return
        marker = body[:2] if body.startswith("^") else body[0]
        if not body[len(marker):].endswith(marker):
            delimiter = marker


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
    rows = [line for line in _outside_banners(text) if safe.fullmatch(line.strip())]
    return "[filtered / 仅显示白名单字段]\n" + "\n".join(rows)


def unique_hostname(config: str, vendor: Vendor) -> str | None:
    """Extract a single unambiguous name from the filtered configuration."""
    keyword = "hostname" if vendor == "cisco" else "sysname"
    names = re.findall(rf"(?im)^{keyword} ([\w.-]+)$", config)
    return names[0] if len(names) == 1 else None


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
        self.brief_rows: list[Row] = []
        self.inventory_warning = ""
        for key in ("brief", "config"):
            try:
                self.read(key)
            except Error as exc:
                # An unavailable optional query must not hide a transport or policy failure.
                if exc.d.error_code not in ("E4002", "E5002"):
                    raise

    def snapshot(self) -> State:
        return deepcopy(self.state)

    def read(self, key: str) -> str:
        if key not in QUERIES[self.profile.vendor]:
            raise Error("E7002")
        # Invalidate old evidence before refreshing it, including when the query fails.
        self.profile.features[key] = Support.UNKNOWN
        if key == "brief":
            self.state.ports.clear()
            self.brief_rows = []
            self.inventory_warning = "E4002 · inventory UNKNOWN"
        elif key == "config":
            self.profile.features["hostname"] = Support.UNKNOWN
            self.state.hostname = self.transport.host
        try:
            text = self.transport.query(QUERIES[self.profile.vendor][key])
        except Error as exc:
            exc.d.target_vendor = self.profile.vendor
            exc.d.target_model = self.profile.model
            exc.d.target_os_version = self.profile.os_version
            if key == "brief":
                self.inventory_warning = exc.d.error_code + " · inventory UNKNOWN"
            if exc.d.error_code.startswith("E2"):
                self.connected = False
            raise
        if key == "brief":
            self.brief_rows, skipped = parse_inventory(text, self.profile.vendor)
            self.state.ports = {row.name: Port(0) for row in self.brief_rows}
            if skipped:
                self.inventory_warning += f" · skipped {skipped}"
            if not self.brief_rows or skipped:
                return text
            self.inventory_warning = ""
        elif key == "config":
            text = filtered_config(text)
            if hostname := unique_hostname(text, self.profile.vendor):
                self.state.hostname = hostname
                self.profile.features["hostname"] = Support.MAYBE
        self.profile.features[key] = Support.YES
        return text

    def preview(self, op: Intent) -> str:
        # No synthetic baseline, no generic passthrough, no execution route.
        if op.resource != "device" or op.prop != "hostname":
            raise Error("E3003", f"{op.prop or op.resource} · SSH read-only", hints=(":capabilities",))
        self.read("config")
        if self.profile.support("hostname") != Support.MAYBE:
            raise Error("E3003", "hostname / sysname")
        old = self.state.hostname
        driver = Driver(self.profile.vendor)
        delta = driver.hostname(str(op.value)) if op.value != old else "∅"
        return (f"SSH DRY-RUN · L3 · CONDITIONAL · write blocked\n{old} → {op.value}\n"
                f"{delta}\nUNKNOWN · permissions / activation / rollback")
