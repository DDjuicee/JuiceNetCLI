"""Read-only SSH exec transport. Only allowlisted queries ever reach OpenSSH."""
from __future__ import annotations

import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from ipaddress import IPv4Interface, IPv6Address
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from .capture import VRP_BANNER, CaptureError, check_terminal, normalize, pager_prompt, ssh_vrp_number
from .drivers import Driver
from .errors import Error, clean
from .model import Context, Intent, Port, Profile, State, Support, Vendor
from .output import Row, has_brief_header, review_inventory
from .parser import QUERIES, interface_aliases, interface_key, parse, vlan_set
from .port_status import PortStatus, read_overview, read_status
from .route_status import Route, read_routes
from .vlan_status import Vlan, read_vlan, read_vlans

if TYPE_CHECKING:
    from .query_report import LiveReport

ALLOWED = frozenset(q for group in QUERIES.values() for q in group.values())
CONFIG_QUERIES = frozenset(group["config"] for group in QUERIES.values())
REJECT = re.compile(
    r"(?im)^[ \t]*(?:% *(?:invalid|incomplete|ambiguous|authorization|access denied|error|unrecognized)|"
    r"error:|unrecognized command|permission denied|command authorization failed)")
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


def validate_host(host: str) -> None:
    if ":" in host:
        try:
            IPv6Address(host)
        except ValueError as exc:
            raise Error("E1003", "IPv6") from exc
    if not re.fullmatch(r"[A-Za-z0-9:][A-Za-z0-9.:-]{0,252}", host):
        raise Error("E1003", "SSH host")


def validate_user(user: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,127}", user):
        raise Error("E1003", "SSH user")


class OpenSSH:
    def __init__(self, host: str, port: int = 22, user: str | None = None,
                 timeout: int = 10, known_hosts: Path | None = None):
        validate_host(host)
        if not 1 <= port <= 65535 or not 1 <= timeout <= 120:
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
            validate_user(user)
            args += ["-l", user]
        self.args = [*args, host]

    def query(self, command: str) -> str:
        if command not in ALLOWED:
            raise Error("E7002", "SSH query allowlist")
        try:
            result = subprocess.run([*self.args, command], stdin=subprocess.DEVNULL,
                                    capture_output=True, shell=False, timeout=self.timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            # Inspect only the tail for a blocking prompt. Never parse or display a timed-out reply.
            tail = normalize((exc.stdout or b"")[-1024:].decode("utf8", "replace"))
            hints = ("检查目标地址、TCP 端口和到设备的路由",)
            if any(pager_prompt(line.strip()) for line in tail.split("\n")):
                hints = ("检测到分页提示，未发送按键，已丢弃不完整结果 / Pager detected, partial reply discarded",)
            raise ssh_error("E2001", self.destination, hints) from exc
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
    normalized = normalize(output)
    if command in CONFIG_QUERIES:
        # Redaction can erase a delimiter or a whole banner directive. Remove the body first.
        normalized = "\n".join(_outside_banners(normalized))
    check_terminal(normalized)
    if match := REJECT.search(normalized):
        err = Error("E5002", command)
        err.d.failed_command = command
        # Device-supplied error text may include configuration or other free-form input.
        err.d.device_raw_response = match.group().strip()
        raise err
    text = clean(normalized)
    # Never let redaction erase an interface boundary and reassign the following commands.
    if command in CONFIG_QUERIES and _scopes(normalized) != _scopes(text):
        raise Error("E4002", "configuration boundary obscured")
    if not text.strip():
        raise Error("E4002", "empty output")
    return text


def _unique(values: list[str]) -> str:
    distinct = {value.casefold(): value for value in values}
    return next(iter(distinct.values())) if len(distinct) == 1 else "unknown"


def _model_token(value: str) -> str:
    # Check the entire identifier. A plausible prefix cannot identify a replacement device.
    if re.fullmatch(r"(?a)(?=[^ \t]*\d)(?=[^ \t]*[a-zA-Z])[a-zA-Z0-9][\w./+-]*[\w+]", value):
        return value
    return "unknown"


def _software_token(value: str) -> str:
    if re.fullmatch(r"(?a)\d(?:[\w.-]|\([\w.-]+\))*", value) and not value.endswith((".", "-")):
        return value
    return "unknown"


# VRP product banners may name a family. The chassis uptime line carries the full model.
_VRP_CHASSIS = re.compile(
    r"^[ \t]*(?:(?:Huawei|Quidway)[ \t]+)?((?=\S*[0-9])\S+)[ \t]+"
    r"(?:(?:Terabit[ \t]+Routing[ \t]+Switch|(?:(?:Routing|Ethernet)[ \t]+)?(?:Switch|Router))[ \t]+)?"
    r"uptime\b", re.MULTILINE | re.IGNORECASE,
)


def identify(version: str) -> Profile:
    # Scope release numbers to the software banner. ROM, BIOS and bootloader versions are unrelated.
    cisco = re.findall(r"(?im)^[ \t]*Cisco IOS([ -]XE)? Software\b(.*)$", version)
    huawei = VRP_BANNER.search(version)
    if bool(cisco) == bool(huawei):
        raise Error("E3003", "IOS / VRP identity")
    vendor = "cisco" if cisco else "huawei"
    if cisco:
        models = re.findall(r"(?im)^[ \t]*model number[ \t]*:[ \t]*([^\n]*)$", version)
        if not models:
            models = re.findall(r"(?im)^[ \t]*cisco[ \t]+(\S*\d\S*)", version)
        # XE output may also contain an IOS compatibility banner with its own version.
        xe = any(marker for marker, _ in cisco)
        system = "IOS XE" if xe else "IOS"
        releases = [_software_token(token) for marker, line in cisco if bool(marker) == xe
                    for token in re.findall(r"(?i)\bVersion[ \t]+([^,\s]+)", line)]
    else:
        models = _VRP_CHASSIS.findall(version)
        software = "\n".join(VRP_BANNER.findall(version))
        products = re.findall(r"(?i)\bV\d{3}R\d{3}[^\s,)]*", software)
        if products:
            releases = [p if re.fullmatch(r"(?ai)V\d{3}R\d{3}[\w.-]*", p) and not p.endswith((".", "-"))
                        else "unknown" for p in products]
        else:
            tokens = re.findall(r"(?i)\bVersion[ \t]+([^\s,)]+)", software)
            releases = ["Version " + _software_token(token) for token in tokens]
        system = "VRP"
    models = [_model_token(model.strip()) for model in models]
    features = dict.fromkeys([*QUERIES[vendor], "hostname", "vlan", "vlan_name", "mode", "access_vlan",
                              "native", "allowed", "enabled", "address", "route", "description", "hsrp",
                              "license", "write_permission"], Support.UNKNOWN)
    features["version"] = Support.YES
    return Profile(vendor, _unique(models), system + " " + _unique(releases), features, {},
                   evidence="SSH · observed queries only")


def _outside_banners(text: str):
    """Skip common delimited banners. Stop if a banner has no observable boundary."""
    delimiter = ""
    for line in text.split("\n"):
        stripped = line.strip()
        if delimiter:
            if stripped.endswith(delimiter):
                delimiter = ""
            yield ""  # Preserve line numbers after removing banner bodies.
            continue
        match = re.match(r"(?i)^(?:banner\s+\S+|header\s+\S+\s+information)(?:\s+(.*))?$", stripped)
        if not match:
            yield line
            continue
        body = match.group(1)
        if not body:
            raise Error("E4002", "unknown banner delimiter")
        yield "!"  # A banner-only reply is nonempty but supplies no configuration evidence.
        marker = body[:2] if body.startswith("^") else body[0]
        if not body[len(marker):].endswith(marker):
            delimiter = marker
    if delimiter:
        raise Error("E4002", "unterminated banner")


_SCOPE = re.compile(
    r"(?i)^(?:switchport (?:access|trunk(?: native| allowed)?)|port default|"
    r"(?:undo )?port trunk(?: pvid| allow-pass)?)$|"
    r"^(?:interface|hostname|sysname|vlan(?=$|\s+[0-9])|(?:no |undo )?shutdown|ip address|"
    r"switchport (?:mode|access vlan|trunk (?:native|allowed) vlan)|port (?:link-type|default vlan)|"
    r"(?:undo )?port trunk (?:pvid|allow-pass) vlan)(?:\s|$)")


def _scopes(text: str) -> list[str]:
    return [line for line in text.split("\n") if _SCOPE.match(canonical_config_line(line))]


_CONFIG_LINE = re.compile(
    r"(?i)(?:interface [\w./:-]*\w|(?:hostname|sysname) [\w.-]+|"
    r"(?:no |undo )?shutdown|ip address [0-9.]+ [0-9.]+|"
    r"(?:switchport mode|port link-type) (?:trunk|access)|"
    r"(?:vlan|switchport access vlan|port default vlan|switchport trunk native vlan|"
    r"port trunk pvid vlan) (?P<single>[0-9]{1,4})|"
    r"switchport trunk allowed vlan (?:all|none|(?:(?:add|remove|except) )?(?P<ios>[0-9,-]+))|"
    r"(?:undo )?port trunk allow-pass vlan (?P<vrp>[0-9]+(?: (?:to )?[0-9]+)*))")


def canonical_config_line(line: str) -> str:
    """Normalize token separators only for the closed set of projected commands."""
    return re.sub(r"[ \t]+", " ", line.strip())


def _valid_config_command(command: str) -> bool:
    if len(command) > 1024 or not (match := _CONFIG_LINE.fullmatch(command)):
        return False
    try:
        if match["single"]:
            return 1 <= int(match["single"]) <= 4094
        if match["ios"] or match["vrp"]:
            vlan_set(match["ios"] or match["vrp"], match["ios"] is not None)
        elif command.lower().startswith("ip address "):
            address, mask = command.split()[2:]
            network = IPv4Interface(f"{address}/{mask}").network
            return mask in (str(network.netmask), str(network.prefixlen))
    except ValueError:
        return False
    return True


def is_config_line(line: str) -> bool:
    return _valid_config_command(canonical_config_line(line))


_TRUNK_LIST = re.compile(r"^(?:switchport trunk allowed vlan|(?:undo )?port trunk allow-pass vlan) ")
_LIST_TAIL = re.compile(r"(?:[0-9, -]|to)+")
_GLOBAL = re.compile(r"^(?:(?:no |undo )?ip route(?:-static)?|(?:undo )?vlan batch)(?: |$)")


def config_lines(text: str, *, source_lines: list[int] | None = None) -> list[str]:
    """Only show a narrow projection. Drop free-form values, banners and secret bodies."""
    result = []
    in_port = False
    after_list = False
    for number, line in enumerate(_outside_banners(text), 1):
        command = canonical_config_line(line)
        lower = command.casefold()
        if after_list and _LIST_TAIL.fullmatch(lower):
            raise CaptureError("invalid_config_line", number)
        after_list = bool(_TRUNK_LIST.match(lower))
        if lower in ("#", "!", "quit", "exit", "return", "end") or _GLOBAL.match(lower):
            in_port = False
            continue
        if _valid_config_command(command):
            if lower.startswith("interface "):
                in_port = True
            elif lower.startswith(("hostname ", "sysname ", "vlan ")):
                in_port = False
            elif not in_port:
                raise CaptureError("missing_interface", number)
            result.append(line[:len(line) - len(line.lstrip())] + command)
            if source_lines is not None:
                source_lines.append(number)
        elif _SCOPE.match(command):
            raise CaptureError("invalid_config_line", number)
    return result


def filtered_config(text: str) -> str:
    return "[filtered / 仅显示白名单字段]\n" + "\n".join(config_lines(text))


def filtered_interface(text: str, requested: str) -> str:
    """Select one verified stanza. Preserve the original line boundaries after filtering."""
    key = interface_key(requested)
    positions: list[int] = []
    projection = config_lines(text, source_lines=positions)
    visible = dict(zip(positions, projection, strict=True))
    matches = [n for n, line in visible.items() if line.lstrip().lower().startswith("interface ")
               and interface_key(line.split()[1]) == key]
    if key is None or len(matches) != 1 or visible[matches[0]][0].isspace():
        raise Error("E4002", "interface · missing or ambiguous")
    start = matches[0]
    selected = [visible[start]]
    # Unknown commands can introduce another view. Only accept projected fields at
    # the direct indentation level of this interface, never their nested children.
    for n, raw in enumerate(_outside_banners(text), 1):
        if n <= start or not raw.strip():
            continue
        command = canonical_config_line(raw).lower()
        if (command in ("!", "#", "quit", "exit", "return", "end") or _GLOBAL.match(command)
                or command.startswith(("interface ", "hostname ", "sysname ", "vlan "))):
            break
        if not raw[0].isspace() or (n in visible and len(raw) - len(raw.lstrip()) != 1):
            raise CaptureError("ambiguous_interface_scope", n)
        if n in visible:
            selected.append(visible[n])
    return "[filtered / 仅显示白名单字段]\n" + "\n".join(selected)


def unique_hostname(config: str, vendor: Vendor) -> str | None:
    """Extract a single unambiguous name from the filtered configuration."""
    keyword = "hostname" if vendor == "cisco" else "sysname"
    names = re.findall(rf"(?im)^[ \t]*{keyword}[ \t]+([\w.-]+)[ \t]*$", config)
    return names[0] if len(names) == 1 else None


Identity = tuple[Vendor, str, str] | tuple[Vendor, str, str, str | None]


def _ssh_profile(text: str) -> Profile:
    """Keep independent VRP software evidence even when a product release takes priority."""
    profile = identify(text)
    if profile.vendor != "huawei":
        return profile
    try:
        profile.vrp_software_version = ssh_vrp_number(text, profile.os_version)
    except CaptureError as exc:
        raise Error("E2005") from exc
    return profile


def _same_device(text: str, original: Identity) -> Profile:
    """Compare known metadata in addition to the transport's host-key check."""
    try:
        current = _ssh_profile(text)
    except Error as exc:
        raise Error("E2005") from exc
    if (current.model == "unknown" or current.os_version.endswith(" unknown") or
            (current.vendor, current.model, current.os_version) != original[:3] or
            (len(original) == 4 and current.vrp_software_version != original[3])):
        raise Error("E2005")
    return current


def query_intents(commands: list[str], syntax: Vendor, report: LiveReport | None = None) -> Iterator[Intent]:
    """Parse a batch for local use. Callers must exhaust the iterator before output or I/O."""
    ctx = Context(syntax)
    seen_read = False
    for index, command in enumerate(commands, 1):
        if report is not None:
            report.index = index
        try:
            if not re.fullmatch(r"[\t -~]{1,1024}", command):
                raise Error("E1003")
            intent = parse(command, ctx)
            if report is not None and (intent.action != "query" or intent.resource not in ("version", "brief")):
                raise Error("E1003")
            if intent.action == "query" and intent.resource in QUERIES[syntax]:
                seen_read = True
            elif syntax == "cisco" and intent.resource in ("enable", "disable"):
                # These are local user/privileged view changes, never remote operations.
                ctx = Context(syntax, "priv" if intent.resource == "enable" else "user")
            else:
                raise Error("E1003")
        except Error as exc:
            # Never echo an unrecognised argument or its close matches.
            raise Error(exc.d.error_code, f"-c {index} · {syntax} · read-only",
                        required=exc.d.required_view) from None
        yield intent
    if not seen_read:
        raise Error("E1003", f"-c {len(commands)} · missing query")


def validate_queries(commands: list[str], syntax: Vendor, report: LiveReport | None = None) -> bool:
    """Check the complete -c sequence locally and report whether it reads an interface table."""
    has_brief = False
    for intent in query_intents(commands, syntax, report):
        has_brief |= intent.resource == "brief"
    return has_brief


@dataclass(frozen=True)
class _AccessState:
    name: str
    enabled: bool
    vlan: int | None
    link: str


def _access_candidates(access: _AccessState, records: list[Vlan], vendor: Vendor) -> frozenset[int]:
    """Require a single listed membership corroborating the explicit access configuration."""
    key = interface_key(access.name)
    found = [(record.vid, m) for record in records for m in record.members if interface_key(m.port) == key]
    if access.vlan is None or len(found) != 1 or found[0][0] != access.vlan:
        return frozenset()
    member = found[0][1]
    if vendor == "huawei":
        if member.tagging != "untagged" or member.link != access.link:
            return frozenset()
        return frozenset(row.vid for row in records)
    active = frozenset(row.vid for row in records if row.status == "active")
    return active if access.vlan in active else frozenset()


def _observed_access_state(filtered: str, vendor: Vendor, name: str, row: Row) -> _AccessState | None:
    """One explicitly configured physical access port. Absence never implies a default."""
    key = interface_key(name)
    if (not key or key[0] != "gigabitethernet" or not re.fullmatch(r"[0-9]+(?:/[0-9]+){1,2}", key[1])
            or row.address.casefold() != "unassigned" or row.vpn not in (None, "--")):
        return None
    context = Context(vendor, "interface", name)
    values = {}
    for line in filtered.splitlines()[2:]:
        try:
            setting = parse(line.strip(), context)
        except Error:
            return None
        if (setting.resource != "interface" or setting.action != "set"
                or setting.prop not in ("mode", "access_vlan", "enabled") or setting.prop in values):
            return None
        values[setting.prop] = setting.value
    enabled = values.get("enabled")
    if values.get("mode") != "access" or type(enabled) is not bool:
        return None
    physical, protocol = row.physical.lower(), row.protocol.lower()
    if enabled and (physical, protocol) in (("up", "up"), ("up", "down"), ("down", "down")):
        return _AccessState(name, True, values.get("access_vlan"), physical)
    disabled = "administratively down" if vendor == "cisco" else "*down"
    if not enabled and (physical, protocol) == (disabled, "down"):
        return _AccessState(name, False, values.get("access_vlan"), "down")
    return None


class Remote:
    simulation = False
    view = "SSH exec / read-only"

    def __init__(self, transport: Transport, *, expected: Identity | None = None,
                 target: Vendor | None = None, reuse_version_probe: bool = False):
        self.transport = transport
        self.destination = getattr(transport, "destination", transport.host)
        self.connected = True
        self._target = target
        self._checked_header = False
        self._access_state: _AccessState | None = None
        self._vlan_state: tuple[_AccessState, frozenset[int]] | None = None
        self._opening_version: str | None = None
        if target is not None and target not in QUERIES:
            raise Error("E1003", "SSH target")
        if expected is not None:
            # Resume with the same target and syntax. Never try the other vendor.
            if target is not None and target != expected[0]:
                raise Error("E2005")
            text = transport.query(QUERIES[expected[0]]["version"])
            self.profile = _same_device(text, expected)
        elif target is not None:
            # A rejected command or an incomplete response must never switch target languages.
            text = transport.query(QUERIES[target]["version"])
            try:
                self.profile = _ssh_profile(text)
            except Error as exc:
                raise Error("E2005") from exc
            if (self.profile.vendor != target or self.profile.model == "unknown"
                    or self.profile.os_version.endswith(" unknown")):
                raise Error("E2005")
            if reuse_version_probe:
                self._opening_version = text
        else:
            for probe in ("show version", "display version"):
                try:
                    self.profile = _ssh_profile(transport.query(probe))
                    break
                except CaptureError:
                    # A partial response is not evidence that the command syntax was wrong.
                    raise
                except Error as exc:
                    if exc.d.error_code not in ("E3003", "E4002", "E5002") or probe == "display version":
                        raise
        self._identity: Identity = (self.profile.vendor, self.profile.model, self.profile.os_version,
                                    self.profile.vrp_software_version)
        self.state = State(transport.host)
        self.brief_rows: list[Row] = []
        self.inventory_warning = ""
        if target is not None:
            # Targeted sessions do not silently request the interface table or running configuration.
            return
        for key in ("brief", "config"):
            try:
                self.read(key)
            except Error as exc:
                # An unavailable optional query must not hide a transport or policy failure.
                if exc.d.error_code not in ("E4002", "E5002"):
                    raise

    def snapshot(self) -> State:
        return self.state.clone()

    @property
    def checked_brief(self) -> bool:
        return self.connected and self._checked_header and not self.inventory_warning

    def _expire(self) -> None:
        self.connected = False
        self._checked_header = False
        self.clear_interface_read()
        self._opening_version = None
        self.state = State(self.transport.host)
        self.brief_rows = []
        self.inventory_warning = "inventory UNKNOWN"
        self.profile.aliases.clear()
        self.profile.model = self.profile.os_version = "unknown"
        self.profile.vrp_software_version = None
        self.profile.features = dict.fromkeys(self.profile.features, Support.UNKNOWN)

    def reconnect(self) -> Remote:
        if self.connected:
            raise Error("E1002")
        # A failed probe must not publish half of a new snapshot to the old session.
        return Remote(self.transport, expected=self._identity, target=self._target)

    def read(self, key: str, *, require_header: bool = False, interface: str = "") -> str:
        self.clear_interface_read()
        # Only the first read of a prevalidated batch can consume its opening probe.
        opening, self._opening_version = self._opening_version, None
        if not self.connected:
            raise Error("E2003")
        if key not in QUERIES[self.profile.vendor] or (interface and key != "config"):
            raise Error("E7002")
        # Invalidate old evidence before refreshing it, including when the query fails.
        self.profile.features[key] = Support.UNKNOWN
        if key == "brief":
            self._checked_header = False
            self.profile.aliases.clear()
            self.state.ports.clear()
            self.brief_rows = []
            self.inventory_warning = "E4002 · inventory UNKNOWN"
        elif key == "config":
            self.profile.features["hostname"] = Support.UNKNOWN
            self.state.hostname = self.transport.host
        try:
            text = (opening if key == "version" and opening is not None
                    else self.transport.query(QUERIES[self.profile.vendor][key]))
            if key == "version":
                _same_device(text, self._identity)
        except KeyboardInterrupt:
            self._expire()
            raise
        except Error as exc:
            exc.d.target_vendor = self.profile.vendor
            exc.d.target_model = self.profile.model
            exc.d.target_os_version = self.profile.os_version
            if key == "brief":
                self.inventory_warning = exc.d.error_code + " · inventory UNKNOWN"
            if exc.d.error_code.startswith("E2") or key == "version":
                self._expire()
            raise
        if key == "brief":
            inventory = review_inventory(text, self.profile.vendor, require_header=require_header)
            self.brief_rows, skipped = inventory.rows, len(inventory.rejected)
            self.state.ports = {row.name: Port(0) for row in self.brief_rows}
            if problem := inventory.count_error:
                self.inventory_warning += f" · {problem.reason} / line {problem.line}"
                return text
            if skipped:
                self.inventory_warning += f" · skipped {skipped}"
            if not self.brief_rows or skipped:
                return text
            self.inventory_warning = ""
            if require_header or has_brief_header(text, self.profile.vendor):
                self._checked_header = True
                # The inventory has already rejected all duplicate names and equivalent aliases.
                self.profile.aliases.update((alias, name) for name in self.state.ports
                                            for alias in interface_aliases(name))
        elif key == "config":
            text = filtered_interface(text, interface) if interface else filtered_config(text)
            if interface and self._checked_header:
                name = self.profile.resolve(interface, self.state)
                row = next((item for item in self.brief_rows if item.name == name), None)
                if name and row:
                    self._access_state = _observed_access_state(text, self.profile.vendor, name, row)
            if not interface and (hostname := unique_hostname(text, self.profile.vendor)):
                self.state.hostname = hostname
                self.profile.features["hostname"] = Support.MAYBE
        self.profile.features[key] = Support.YES
        return text

    def route_table(self) -> list[Route]:
        text = self.read("routes")
        try:
            return read_routes(text, self.profile.vendor)
        except Error:
            self.profile.features["routes"] = Support.UNKNOWN
            raise

    def vlan_overview(self, selected: str = "") -> list[Vlan]:
        observed = self._access_state
        text = self.read("vlans")
        try:
            records = list(read_vlans(text, self.profile.vendor).values())
        except Error:
            self.profile.features["vlans"] = Support.UNKNOWN
            raise
        if observed and observed.name == selected and observed.vlan is not None:
            candidates = _access_candidates(observed, records, self.profile.vendor)
            if candidates:
                self._vlan_state = observed, candidates
        return records

    def vlan_detail(self, vid: int) -> Vlan:
        if type(vid) is not int or not 1 <= vid <= 4094:
            raise Error("E1003", "VLAN ID 1–4094")
        text = self.read("vlans")
        try:
            return read_vlan(text, self.profile.vendor, vid)
        except Error:
            self.profile.features["vlans"] = Support.UNKNOWN
            raise

    def port_overview(self) -> list[PortStatus]:
        text = self.read("ports")
        try:
            return read_overview(text, self.profile.vendor)
        except Error:
            self.profile.features["ports"] = Support.UNKNOWN
            raise

    def port_status(self, name: str) -> PortStatus:
        """Read the fixed native interface command and release only the selected status."""
        if not interface_key(name):
            raise Error("E1003", "interface")
        text = self.read("ports")
        try:
            return read_status(text, self.profile.vendor, name)
        except Error:
            self.profile.features["ports"] = Support.UNKNOWN
            raise

    def clear_interface_read(self) -> None:
        self._access_state = None
        self._vlan_state = None

    def preview(self, op: Intent) -> str:
        # No synthetic baseline, no generic passthrough, no execution route.
        observed, proof = self._access_state, self._vlan_state
        self.clear_interface_read()
        if op.resource == "interface" and op.prop == "access_vlan":
            if (not self.connected or not proof or proof[0].name != op.target or op.action != "set"
                    or type(op.value) is not int or op.value not in proof[1]):
                raise Error("E3003", "SSH · access VLAN", hints=(":interface config",))
            access = proof[0]
            driver = Driver(self.profile.vendor)
            command = driver.port("access_vlan", op.value) if op.value != access.vlan else "∅"
            return ("SSH DRY-RUN · L3 · CONDITIONAL · write blocked\n"
                    f"{access.name} · Access VLAN {access.vlan} → {op.value}\n"
                    f"{self.profile.vendor} · {command}\n"
                    "UNKNOWN · management path / VLAN reachability / forwarding / rollback")
        if op.resource == "interface" and op.prop == "enabled":
            if (not self.connected or not observed or observed.name != op.target or op.action != "set"
                    or type(op.value) is not bool):
                raise Error("E3003", "SSH · access / admin state", hints=(":interface config", ":device info"))
            name, before = observed.name, observed.enabled
            driver = Driver(self.profile.vendor)
            old, new = ("enabled" if flag else "shutdown" for flag in (before, op.value))
            command = driver.port("enabled", op.value) if op.value != before else "∅"
            return ("SSH DRY-RUN · L3 · CONDITIONAL · write blocked\n"
                    f"{name} · admin {old} → {new}\n{self.profile.vendor} · {command}\n"
                    "UNKNOWN · management path / forwarding / rollback")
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
