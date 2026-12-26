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
            err = Error("E2001", self.destination, hints=("SSH / TCP / ACL",))
            err.d.possible_causes = ("network", "SSH service", "ACL", "slow device")
            raise err from exc
        except OSError as exc:
            raise Error("E2003", self.destination, hints=("OpenSSH client",)) from exc
        stderr = result.stderr.decode("utf8", "replace").lower()
        if result.returncode:
            if "host key" in stderr or "identification has changed" in stderr:
                raise Error("E2004", self.destination)
            if "permission denied" in stderr or "authentication failed" in stderr:
                raise Error("E2002", self.destination)
            if "timed out" in stderr:
                raise Error("E2001", self.destination)
            raise Error("E2003" if result.returncode == 255 else "E5002", self.destination)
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
                      r"(?:switchport access vlan|port default vlan) [0-9]+)$")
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
