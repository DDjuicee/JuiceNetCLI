"""Small declarative grammars shared by parsing, help and completion."""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, replace
from ipaddress import IPv4Address, IPv4Interface, IPv4Network

from .errors import Error, clean
from .model import ALL, Context, Intent, Profile, Support, Vendor, unicast_endpoint

QUERIES = {
    "cisco": {"version": "show version", "config": "show running-config",
              "vlans": "show vlan", "ports": "show interfaces",
              "brief": "show ip interface brief", "routes": "show ip route"},
    "huawei": {"version": "display version", "config": "display current-configuration",
               "vlans": "display vlan", "ports": "display interface",
               "brief": "display ip interface brief", "routes": "display ip routing-table"},
}


_FILTERS = {"inc": "include", "include": "include", "exc": "exclude", "exclude": "exclude"}
SNAPSHOT_COMMANDS = (":changes", ":changes clear", ":changes pin", ":changes unpin", ":stats")


def split_brief_filter(line: str) -> tuple[str, tuple[str, str] | None]:
    """Split one literal local row selector. The device command is never built from this text."""
    base, pipe, tail = line.partition("|")
    if not pipe:
        return line, None
    parts = tail.split()
    if (not re.fullmatch(r"[\t -~]{1,1024}", line) or clean(line) != line or len(parts) < 2
            or parts[0].lower() not in _FILTERS
            or any(not re.fullmatch(r"[-A-Za-z0-9./:_!*^()+@]+", word) for word in parts[1:])):
        raise Error("E1003", "include / exclude <text>", span=(len(base), len(line)))
    return base.rstrip(), (_FILTERS[parts[0].lower()], " ".join(parts[1:]))


def _console_minimum(syntax: Vendor, key: str) -> tuple[str, ...]:
    verb = "sh" if syntax == "cisco" else "dis"
    return (verb, "ve") if key == "version" else (verb, "ip", "int", "b")


def console_offers(prefix: str, syntax: Vendor | None) -> list[str]:
    """Local eNSP hints only. Complete one word, never infer or send a query."""
    if not re.fullmatch(r"[\t -~]{0,1024}", prefix):
        return []
    base, pipe, tail = prefix.lower().partition("|")
    if pipe:
        query = parse_console_query(base, allow_short=True)
        if not query or query[1] != "brief" or (syntax and query[0] != syntax):
            return []
        tail = tail.lstrip()
        if not any(c.isspace() for c in tail):
            return [word for word in ("exclude", "include") if word.startswith(tail)]
        if tail.strip() in _FILTERS:
            return ["<text>"]
        try:
            split_brief_filter(prefix)
        except Error:
            return []
        return ["<cr>"]
    words = base.split()
    fragment = words.pop() if words and not base[-1].isspace() else ""
    if len(words) >= 4:
        if not fragment and console_ip_port(base, syntax):
            return ["<cr>"]
        if "brief".startswith(fragment) and console_ip_port(" ".join(words) + " brief", syntax):
            return ["brief"]
    offers = set()
    if base.lstrip().startswith(":changes "):
        return [cmd for cmd in SNAPSHOT_COMMANDS if cmd.startswith(base.lstrip())]
    if not words:
        offers.update(cmd for cmd in (":exit", ":changes", ":stats") if cmd.startswith(fragment))
    for vendor in (syntax,) if syntax else ("cisco", "huawei"):
        for key in ("version", "brief"):
            full = QUERIES[vendor][key].split()
            minimum = _console_minimum(vendor, key)
            if len(words) > len(full) or any(
                not token.startswith(minimum[i]) or not full[i].startswith(token)
                for i, token in enumerate(words)
            ):
                continue
            if len(words) < len(full):
                if full[len(words)].startswith(fragment):
                    offers.add(full[len(words)])
            elif not fragment and parse_console_query(base, allow_short=True) == (vendor, key):
                offers.add("<cr>")
                if key == "brief":
                    offers.add("|")
    return sorted(offers)


def console_ip_port(line: str, syntax: Vendor | None) -> tuple[Vendor, str] | None:
    """Recognize one interface view locally, under the live console's minimum spellings."""
    if "|" in line or not re.fullmatch(r"[\t -~]{1,1024}", line):
        return None
    words = line.lower().split()
    if len(words) < 4:
        return None
    vendor: Vendor = "cisco" if words[0].startswith("sh") else "huawei"
    if syntax and vendor != syntax:
        return None
    minimum = _console_minimum(vendor, "brief")
    if any(not words[i].startswith(minimum[i]) for i in range(3)):
        return None
    try:
        op = parse(line, Context(vendor))
    except Error:
        return None
    if op.resource == "brief" and op.prop == "port":
        return vendor, op.extensions[0][1]
    return None


def parse_console_query(line: str, *, allow_short: bool = False) -> tuple[Vendor, str] | None:
    """Accept two ASCII user-view queries. Only the live console opts into short forms."""
    if "|" in line or not re.fullmatch(r"[\t -~]{1,1024}", line):
        return None
    command = " ".join(line.lower().split())
    syntax: Vendor = "cisco" if command.startswith("sh") else "huawei"
    try:
        intent = parse(line, Context(syntax))
    except Error:
        return None
    if intent.action != "query" or intent.resource not in ("version", "brief") or intent.extensions:
        return None
    full = QUERIES[syntax][intent.resource]
    if command != full:
        if not allow_short:
            return None
        # Keep a conservative minimum even if the current grammar has only one match.
        minimum = _console_minimum(syntax, intent.resource)
        words = command.split()
        if len(words) != len(minimum) or not all(
            token.startswith(prefix) and complete.startswith(token)
            for token, prefix, complete in zip(words, minimum, full.split(), strict=True)
        ):
            return None
    return syntax, intent.resource


@dataclass(frozen=True)
class Rule:
    views: tuple[str, ...]
    phrase: str
    key: str
    arg: str = ""
    feature: str = ""
    optional: bool = False


def grammar(vendor: str) -> list[Rule]:
    c = vendor == "cisco"
    user, priv, glob, port, vlan = ("user",), ("priv",), ("global",), ("interface",), ("vlan",)
    config = glob + port + vlan
    all_views = user + (priv if c else ()) + config
    rules = [
        Rule(priv if c else user, "configure terminal" if c else "system-view", "global"),
        Rule(all_views, "exit" if c else "quit", "exit"),
        Rule(config, "end" if c else "return", "end"),
        Rule(glob, "hostname" if c else "sysname", "hostname", "name", "hostname"),
        Rule(glob, "interface", "interface", "port"),
        Rule(glob, "vlan", "create", "vlans" if c else "id", "vlan"),
        Rule(glob, "no vlan" if c else "undo vlan", "delete", "vlans" if c else "id", "vlan"),
        Rule(vlan, "name", "name", "name", "vlan_name"),
        Rule(port, "description", "description", "text", "description"),
        Rule(port, "no description" if c else "undo description", "clear_desc", feature="description"),
        Rule(port, "shutdown", "down", feature="enabled"),
        Rule(port, "no shutdown" if c else "undo shutdown", "up", feature="enabled"),
        Rule(port, "ip address", "address", "address", "address"),
        Rule(port, "no ip address" if c else "undo ip address", "clear_ip", feature="address"),
        Rule(port, "switchport mode" if c else "port link-type", "mode", "mode", "mode"),
        Rule(port, "switchport access vlan" if c else "port default vlan", "access_vlan", "id", "access_vlan"),
        Rule(port, "switchport trunk native vlan" if c else "port trunk pvid vlan",
             "native", "id", "native"),
        Rule(glob, "ip route" if c else "ip route-static", "route", "route", "route"),
        Rule(glob, "no ip route" if c else "undo ip route-static", "unroute", "route", "route"),
    ]
    if c:
        rules += [
            Rule(user, "enable", "enable"), Rule(priv, "disable", "disable"),
            Rule(port, "switchport trunk allowed vlan", "allowed", "list", "allowed"),
            Rule(port, "standby", "hsrp", "hsrp", "hsrp"),
        ]
    else:
        rules += [
            Rule(glob, "vlan batch", "batch", "vlans", "vlan"),
            Rule(glob, "undo vlan batch", "delete", "vlans", "vlan"),
            Rule(port, "display this", "query.this"),
            Rule(port, "port trunk allow-pass vlan", "add", "vlans", "allowed"),
            Rule(port, "undo port trunk allow-pass vlan", "remove", "vlans", "allowed"),
        ]
    for key, phrase in QUERIES[vendor].items():
        views = (priv if key == "config" else user + priv) if c else all_views
        if key == "ports":
            rules.append(Rule(views, phrase, "query.ports", "port", optional=True))
            rules.append(Rule(priv if c else views, phrase + (" status" if c else " brief"), "query.status"))
        elif key == "vlans" and not c:
            rules.append(Rule(views, phrase, "query.vlans", "id", optional=True))
        elif key == "routes":
            rules.append(Rule(views, phrase, "query.routes", "IPv4", optional=True))
        else:
            rules.append(Rule(views, phrase, "query." + key))
        if key == "vlans" and c:
            rules.append(Rule(views, phrase + " id", "query.vlans", "id"))
        if key == "vlans":
            rules.append(Rule(priv if c else views, phrase + " brief", "query.vlan_brief"))
        if key == "config":
            rules.append(Rule(views, phrase + " interface", "query.config", "port"))
        if key == "brief":
            rules.append(Rule(views, phrase.removesuffix(" brief"), "query.ip_port", "port"))
    if c:
        # Reuse only the known read intents. No general "do <command>" passthrough.
        rules.extend([replace(rule, views=config, phrase="do " + rule.phrase)
                      for rule in rules if rule.key.startswith("query.")])
    return rules


GRAMMAR = {v: grammar(v) for v in QUERIES}
FUTURE = {"router", "ospf", "bgp", "aaa", "acl", "access-list", "line", "stp", "spanning-tree",
          "ip nat", "ip access-list", "dhcp", "vrrp", "lacp", "channel-group", "eth-trunk",
          "cdp", "lldp", "vtp", "port-security", "snmp-server", "save", "write", "commit",
          "copy", "ntp", "duplex", "speed", "banner", "switchport voice", "port hybrid"}
DANGER = {"reload", "reboot", "format", "erase", "delete", "reset", "install", "upgrade", "boot"}


def _filterable(op: Intent) -> bool:
    return op.action == "query" and not op.extensions and (op.resource == "brief" or
                                     (op.resource, op.prop) in (("ports", "status"), ("vlans", "brief")))


_SSH_LOCAL = {"enable", "disable", "global", "interface", "exit", "end", "hostname", "down", "up", "access_vlan"}


def offers(ctx: Context, prefix: str, profile: Profile, ports: list[str], *, ssh: bool = False) -> list[str]:
    """Only suggest valid continuations, never dispatch a suggestion."""
    if "|" in prefix:
        base, _, tail = prefix.partition("|")
        try:
            op = parse(base, ctx)
        except Error:
            return []
        if not _filterable(op):
            return []
        return [keyword for keyword in ("exclude", "include") if keyword.startswith(tail.lstrip().lower())]
    tokens = prefix.lower().split()
    if not tokens or prefix[-1:].isspace():
        tokens.append("")
    results = set()
    for rule in GRAMMAR[ctx.syntax]:
        if ssh and not rule.key.startswith("query.") and rule.key not in _SSH_LOCAL:
            continue
        if ctx.view not in rule.views or (rule.feature and profile.support(rule.feature) == Support.NO):
            continue
        words = rule.phrase.split()
        if not all(w.startswith(t) for w, t in zip(words, tokens)):
            continue
        if rule.key == "query.ip_port" and len(tokens) > len(words) + 1:
            args = tokens[len(words):-1]
            if ctx.syntax == "cisco" and interface_key(" ".join(args)) and "brief".startswith(tokens[-1]):
                results.add("brief")
            elif not tokens[-1]:
                try:
                    _intent(ctx, rule, " ".join(args))
                except ValueError:
                    continue
                results.add("<cr>")
            continue
        if len(tokens) <= len(words):
            results.add(words[len(tokens)-1])
        elif len(tokens) == len(words)+1:
            opts = {"port": ports, "mode": ["access", "trunk"],
                    "list": ["add", "remove", "except", "all", "none", "<vlans>"]}.get(
                        rule.arg, [f"<{rule.arg}>" if rule.arg else "<cr>"])
            results.update(v for v in opts if v.lower().startswith(tokens[-1]))
            if rule.optional and not tokens[-1]:
                results.add("<cr>")
            if rule.key.startswith("query.") and rule.arg == "port" and not ports and not tokens[-1]:
                results.add("<type><number>")
            if rule.arg == "port" and tokens[-1]:
                present = set(ports)
                results.update(name for alias, name in profile.aliases.items()
                               if alias.casefold().startswith(tokens[-1]) and name in present)
        elif rule.arg == "list" and tokens[len(words)] in ("add", "remove", "except"):
            results.add("<vlans>")
    return sorted(results)


class _InvalidField(ValueError):
    """Location within the original argument, before any whitespace normalization."""

    def __init__(self, detail: str, offset: int, value: str):
        super().__init__(detail)
        self.offset = offset
        self.length = len(value)


def _id(s: str, offset: int = 0) -> int:
    if not re.fullmatch(r"[0-9]{1,4}", s) or not 1 <= int(s) <= 4094:
        raise _InvalidField("VLAN ID 1–4094", offset, s)
    return int(s)


def _vlan_terms(text: str, cisco: bool, offset: int):
    if cisco:
        for part in text.split(","):
            lo, sep, hi = part.partition("-")
            yield lo, offset, hi if sep else None, offset + len(lo) + 1
            offset += len(part) + 1
        return
    if invalid := re.search("[-,]", text):
        raise _InvalidField("Huawei VLAN lists use spaces and 'to', for example 10 20 to 30",
                            offset + invalid.start(), invalid.group())
    words = list(re.finditer(r"\S+", text))
    i = 0
    while i < len(words):
        first = words[i]
        i += 1
        if i < len(words) and words[i][0].casefold() == "to":
            if i + 1 == len(words):
                raise _InvalidField("VLAN range end", offset + len(text), "")
            last = words[i + 1]
            yield first[0], offset + first.start(), last[0], offset + last.start()
            i += 2
        else:
            yield first[0], offset + first.start(), None, 0


def vlan_set(text: str, cisco: bool, *, offset: int = 0) -> frozenset[int]:
    if text.lower() == "all":
        return ALL
    result = set()
    for lo, a, hi, b in _vlan_terms(text, cisco, offset):
        start = _id(lo, a)
        stop = _id(hi, b) if hi is not None else start
        if stop < start:
            raise _InvalidField("VLAN range: start ≤ end", b, hi)
        result.update(range(start, stop + 1))
    return frozenset(result)


def _prefix(mask: str, cisco: bool) -> int:
    if not cisco and mask.isascii() and mask.isdecimal() and len(mask) <= 2 and int(mask) <= 32:
        return int(mask)
    network = IPv4Network("0.0.0.0/" + mask)
    if str(network.netmask) != mask:
        raise ValueError("IPv4 netmask")
    return network.prefixlen


def parse(line: str, ctx: Context) -> Intent:
    if "[redacted]" in clean(line):
        raise Error("E7002", "sensitive input", hints=("?",))
    if "|" in line:
        base, selection = split_brief_filter(line)
        op = parse(base, ctx)
        if not _filterable(op) or not selection:
            raise Error("E1003", "IP, port status or VLAN summary only", span=(line.index("|"), len(line)))
        return replace(op, source=line, extensions=(selection,))
    bad = re.search(r"[\x00-\x08\x0a-\x1f\x7f;|]", line)
    if bad or len(line) > 1024:
        raise Error("E1003", "single command, ≤ 1024", span=bad.span() if bad else (1024, len(line)))
    tokens = list(re.finditer(r"\S+", line))
    if not tokens:
        raise Error("E1001", hints=("?",))
    text = " ".join(line.casefold().split())
    if any(text == k or text.startswith(k + " ") for k in DANGER):
        raise Error("E7002", span=tokens[0].span())
    if any(text == k or text.startswith(k + " ") for k in FUTURE):
        raise Error("E4001", span=tokens[0].span(), hints=(":compatibility",))
    rules = GRAMMAR[ctx.syntax]
    i = 0
    while True:
        complete = [r for r in rules if len(r.phrase.split()) == i]
        options = {r.phrase.split()[i] for r in rules if len(r.phrase.split()) > i}
        if i == len(tokens):
            if complete:
                break
            raise Error("E1001", "…", span=(len(line), len(line)), hints=sorted(options))
        t = tokens[i].group().lower()
        matches = {w for w in options if w.startswith(t)}
        if not matches and complete:
            break
        if len(matches) > 1:
            local = {r.phrase.split()[i] for r in rules if ctx.view in r.views and
                     len(r.phrase.split()) > i and r.phrase.split()[i] in matches}
            matches = local or matches
        if t in matches:
            matches = {t}
        if len(matches) != 1:
            if matches:
                raise Error("E1004", t, span=tokens[i].span(), hints=sorted(matches))
            candidates = difflib.get_close_matches(t, sorted(options), n=2, cutoff=0.58)
            hints = [line[:tokens[i].start()] + w + line[tokens[i].end():] for w in candidates]
            raise Error("E1001", t, span=tokens[i].span(), hints=hints or ["?"])
        word = matches.pop()
        rules = [r for r in rules if r.phrase.split()[i:i+1] == [word]]
        i += 1
    rule = complete[0]
    if ctx.view not in rule.views:
        hint = {"interface": "configure terminal → interface <id>" if ctx.syntax == "cisco"
                else "system-view → interface <id>", "priv": "enable",
                "global": "configure terminal" if ctx.syntax == "cisco" else "system-view"}
        raise Error("E1002", span=(tokens[0].start(), tokens[i-1].end()),
                    required="/".join(rule.views), hints=(hint.get(rule.views[0], "?"),))
    args = tokens[i:]
    span = (args[0].start(), args[-1].end()) if args else tokens[i-1].span()
    if not rule.arg and args:
        raise Error("E1001", span=span, hints=(rule.phrase,))
    if rule.arg and not args and not rule.optional:
        raise Error("E1003", f"<{rule.arg}>", span=(len(line), len(line)), hints=(rule.phrase + " ?",))
    try:
        op = _intent(ctx, rule, line[span[0]:span[1]] if args else "")
    except ValueError as exc:
        if isinstance(exc, _InvalidField):
            first = span[0] + exc.offset
            span = first, first + exc.length
        raise Error("E1003", str(exc), span=span, hints=(rule.phrase + " ?",)) from exc
    return replace(op, source=line, span=span)


_INTERFACE_TYPES = {
    "gigabitethernet": ("gigabitethernet", "gi", "gig", "ge"),
    "vlan": ("vlan", "vlanif"),
    "loopback": ("loopback", "lo"),
}
_TYPE_NAMES = {alias: family for family, names in _INTERFACE_TYPES.items() for alias in names}


def interface_aliases(name: str) -> tuple[str, ...]:
    """Local lookup spellings for one observed name. Never change any part of the number."""
    if not (key := interface_key(name)):
        return ()
    family, number = key
    return tuple(alias + number for alias in _INTERFACE_TYPES.get(family, ())
                 if alias + number != name.casefold())


def interface_key(name: str) -> tuple[str, str] | None:
    """Normalize a small set of type names. Never renumber slots, ports or subinterfaces."""
    match = re.fullmatch(r"([0-9]{0,3}[A-Za-z][-A-Za-z]*)[ \t]*([0-9]+(?:[/.:][0-9]+)*)", name)
    if not match:
        return None
    family, number = match.groups()
    family = family.lower()
    return _TYPE_NAMES.get(family, family), number


def _intent(ctx: Context, rule: Rule, value: str) -> Intent:
    key, arg = rule.key, rule.arg
    c = ctx.syntax == "cisco"
    parts = value.split()
    if key == "query.status":
        return Intent("query", "ports", prop="status")
    if key == "query.ip_port":
        if c:
            if len(parts) < 2 or not "brief".startswith(parts[-1].lower()):
                raise ValueError("interface <type><number> brief")
            parts.pop()
        name = " ".join(parts)
        if not name.isascii() or not interface_key(name):
            raise ValueError("interface <type><number>")
        return Intent("query", "brief", prop="port", extensions=(("interface", "".join(parts)),))
    if key == "query.vlan_brief":
        return Intent("query", "vlans", prop="brief")
    if key == "query.vlans" and value:
        return Intent("query", "vlans", prop="id", value=_id(value))
    if key == "query.routes" and value:
        return Intent("query", "routes", prop="lookup", value=str(IPv4Address(value)))
    if key == "query.this":
        if not interface_key(ctx.target):
            raise ValueError("interface <type><number>")
        return Intent("query", "config", prop="selected", target=ctx.target)
    if key.startswith("query."):
        if arg == "port" and value and not interface_key(value):
            raise ValueError("interface <type><number>")
        return Intent("query", key.split(".")[1], target="".join(parts))
    if key in ("enable", "global", "interface"):
        if key == "interface" and not re.fullmatch(r"[0-9]{0,3}[A-Za-z][-A-Za-z]*\s*\d+(?:[/.:]\d+)*", value):
            raise ValueError("interface <type><number>")
        return Intent("enter", key, target="".join(parts))
    if key in ("end", "exit", "disable"):
        return Intent("leave", key)
    if key in ("create", "batch", "delete"):
        if value.lower() == "all":
            raise ValueError("explicit VLAN IDs")
        ids = frozenset({_id(value)}) if arg == "id" else vlan_set(value, c)
        if len(ids) > 128:
            raise ValueError("batch ≤ 128 VLANs")
        return Intent("delete" if key == "delete" else "create", "vlan", value=ids,
                      target=str(next(iter(ids))) if key == "create" and len(ids) == 1 else "")
    if arg == "name":
        if key == "hostname":
            if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9._-]{0,30}", value):
                raise ValueError("[A-Za-z][A-Za-z0-9._-]{0,30}")
            return Intent("set", "device", key, value)
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,30}", value):
            raise ValueError("[A-Za-z][A-Za-z0-9_-]{0,30}")
        return Intent("set", "vlan", key, value, ctx.target)
    if arg in ("address", "route"):
        if len(parts) != (2 if arg == "address" else 3):
            raise ValueError("<IPv4> <mask>" + (" <next-hop>" if arg == "route" else ""))
        prefix = _prefix(parts[1], c)
        if arg == "route":
            network = IPv4Network(f"{parts[0]}/{prefix}", strict=True)
            hop = IPv4Address(parts[2])
            if not unicast_endpoint(hop):
                raise ValueError("unicast next-hop")
            return Intent("delete" if key == "unroute" else "create", "route", "via",
                          str(hop), str(network), preconditions=("reachable next-hop",))
        ip = IPv4Interface(f"{parts[0]}/{prefix}")
        if not unicast_endpoint(ip.ip) or (
                prefix < 31 and ip.ip in (ip.network.network_address, ip.network.broadcast_address)):
            raise ValueError("unicast host address")
        return Intent("set", "interface", key, str(ip), ctx.target, preconditions=("L3",))
    if arg == "hsrp":
        if len(parts) != 3 or parts[1].lower() != "ip" or not re.fullmatch(r"\d{1,3}", parts[0]):
            raise ValueError("standby <0-255> ip <IPv4>")
        if int(parts[0]) > 255:
            raise ValueError("HSRP group 0–255")
        return Intent("set", "interface", "hsrp", str(IPv4Address(parts[2])), ctx.target,
                      extensions=(("group", parts[0]),))
    if arg in ("list", "vlans"):
        action = "replace" if key == "allowed" else key
        offset = 0
        if c and parts[0].lower() in ("add", "remove", "except"):
            action = parts.pop(0).lower()
            if parts:
                offset = len(value) - len(value.split(None, 1)[1])
        if not parts:
            raise ValueError("VLAN list")
        if c and action == "replace" and len(parts) == 1 and parts[0].lower() == "none":
            ids = frozenset()
        elif action == "except":
            # IOS exclusion starts from the full ID space, never the current permit list.
            if parts[0].lower() == "all":
                raise _InvalidField("VLAN list", offset, parts[0])
            ids = ALL - vlan_set(value[offset:], True, offset=offset)
            action = "replace"
        else:
            ids = vlan_set(value[offset:], c, offset=offset)
        return Intent(action, "interface", "allowed", ids, ctx.target, preconditions=("trunk",))
    if arg == "mode":
        modes = [m for m in ("access", "trunk") if m.startswith(value.lower())]
        if len(modes) != 1:
            raise ValueError("access | trunk")
        return Intent("set", "interface", key, modes[0], ctx.target, preconditions=("L2",))
    if arg == "id":
        return Intent("set", "interface", key, _id(value), ctx.target,
                      preconditions=("access" if key == "access_vlan" else "trunk",))
    if arg == "text" and (len(value) > 80 or not value.isprintable() or "?" in value):
        raise ValueError("description ≤ 80")
    prop, data = {"up": ("enabled", True), "down": ("enabled", False),
                  "clear_desc": ("description", ""), "clear_ip": ("address", "")}.get(key, (key, value))
    return Intent("set", "interface", prop, data, ctx.target)
