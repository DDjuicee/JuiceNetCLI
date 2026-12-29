"""Compute a bounded change plan from an observed snapshot. No I/O."""
from __future__ import annotations

from ipaddress import IPv4Address, IPv4Interface

from .drivers import Driver
from .errors import Error
from .model import Intent, InverseCheck, Plan, Port, Profile, State, Step, Support, vlan_text


def require(profile: Profile, feature: str) -> None:
    support = profile.support(feature)
    if support == Support.UNKNOWN:
        raise Error("E3003", feature, hints=(":capabilities",))
    if feature == "hsrp":
        if support == Support.NO:
            raise Error("E3001", "HSRP ≠ VRRP", level="L4", hints=(":alternative",))
        raise Error("E4001", "HSRP")
    if support == Support.NO:
        raise Error("E3002", feature, level="L5", hints=(":capabilities",))
    if support == Support.MAYBE:
        raise Error("E3003", f"{feature} CONDITIONAL", hints=(":capabilities",))


def _check_ids(profile: Profile, state: State, ids: frozenset[int], exists: bool = True) -> None:
    if bad := ids - profile.vlan_ids:
        raise Error("E3002", "VLAN " + vlan_text(bad), level="L5")
    if exists and (missing := ids - state.vlans.keys()):
        raise Error("E3004", "missing VLAN " + vlan_text(missing), hints=("vlan <id>",))


def _vlan(plan: Plan, driver: Driver, profile: Profile) -> None:
    op = plan.intent
    if op.prop == "name":
        vid = int(op.target)
        _check_ids(profile, plan.before, frozenset({vid}))
        if vid == 1 or any(k != vid and v == op.value for k, v in plan.before.vlans.items()):
            raise Error("E3004", "reserved or duplicate VLAN name")
        old = plan.before.vlans[vid]
        plan.scope = f"vlan {vid}"
        if old != op.value:
            state = plan.before.clone()
            state.vlans[vid] = str(op.value)
            plan.steps.append(Step(driver.name(str(op.value)), (driver.name(old),), state))
        return
    ids = op.value
    if not isinstance(ids, frozenset):
        raise Error("E4001", "VLAN set")
    create = op.action == "create"
    _check_ids(profile, plan.before, ids, False)
    if not create:
        plan.risk = "high"
        if 1 in ids:
            raise Error("E7002", "VLAN 1")
    for vid in sorted(ids):
        exists = vid in plan.after.vlans
        if create == exists:
            continue
        state = plan.after.clone()
        inverse = (driver.vlan(vid, not create),)
        checks = ()
        if create:
            state.vlans[vid] = ""
        else:
            for name, port in state.ports.items():
                if port.layer == 2 and (vid in (port.access_vlan, port.native) or
                                        port.mode == "trunk" and vid in port.allowed):
                    raise Error("E3004", f"VLAN {vid} → {name}", hints=("show vlan / display vlan",))
            name = state.vlans.pop(vid)
            if name:
                require(profile, "vlan_name")
                recreated = state.clone()
                recreated.vlans[vid] = ""
                checks = (InverseCheck(recreated, f"vlan {vid}", "vlan_name"),)
                inverse += (driver.name(name),)
        plan.steps.append(Step(driver.vlan(vid, create), inverse, state, checks))
    if len(plan.steps) > 1:
        plan.level = "L2"


def _trunk(plan: Plan, driver: Driver, profile: Profile, p: Port) -> None:
    op = plan.intent
    if not isinstance(op.value, frozenset):
        raise Error("E4001", "VLAN set")
    current, requested = p.allowed, op.value
    target = {"replace": requested, "add": current | requested,
              "remove": current - requested}[op.action]
    # A default permit list may already include IDs with no VLAN object.
    _check_ids(profile, plan.before, requested, exists=False)
    add, remove = target - current, current - target
    if add:
        _check_ids(profile, plan.before, add)
    plan.level = "L3"
    plan.notes.append(f"keep = {vlan_text(current & target) or '∅'}   "
                      f"+ {vlan_text(add) or '∅'}   − {vlan_text(remove) or '∅'}   PVID = {p.native}")
    if remove:
        plan.risk = "high"
        plan.notes.append("W3001 · VLAN removal / possible traffic loss")
    if p.native in remove:
        plan.notes.append("W3002 · native VLAN excluded / untagged traffic at risk")
    # Add first to preserve connectivity, then prune. A transient superset also carries risk.
    if add and remove:
        plan.notes.append("W3003 · transient superset / check isolation")
    for adding, delta in ((True, add), (False, remove)):
        for ids in driver.allowed_batches(delta):
            state = plan.after.clone()
            q = state.ports[op.target]
            q.allowed = q.allowed | ids if adding else q.allowed - ids
            command = driver.allowed(adding, ids)
            plan.steps.append(Step(command, (driver.allowed(not adding, ids),), state))
    if len(plan.steps) > bool(add) + bool(remove):
        plan.notes.append(f"执行时逐批回读 / planned batches = {len(plan.steps)}")


def dependent_routes(state: State, port: Port) -> list[str]:
    """The simulator supports direct next hops only, on non-overlapping L3 networks."""
    if not port.address or port.layer != 3:
        return []
    network = IPv4Interface(port.address).network
    return sorted(f"{dest} via {hop}" for dest, hop in state.routes if IPv4Address(hop) in network)


def _guard_routes(plan: Plan, port: Port) -> None:
    affected = dependent_routes(plan.before, port)
    if affected:
        sample = ", ".join(affected[:3])
        error = Error("E3004", f"{plan.intent.target} · static routes ({len(affected)}) · {sample}",
                      hints=(":route-impact",), level="L3")
        error.d.risk_level = "high"
        error.d.possible_causes = (
            "静态路由的下一跳依赖此接口，请先核对路由 / Static routes depend on this interface. Review them first.",
        )
        raise error


def _check_ip(plan: Plan, port: Port, new: str) -> None:
    old = port.address
    if old and old != new:
        plan.risk = "high"
        _guard_routes(plan, port)
    if new:
        ip = IPv4Interface(new)
        for name, p in plan.before.ports.items():
            if name != plan.intent.target and p.address and IPv4Interface(p.address).network.overlaps(ip.network):
                raise Error("E3004", f"{ip.network} overlaps {name}")


def _interface(plan: Plan, driver: Driver, profile: Profile) -> None:
    op = plan.intent
    if op.target not in plan.before.ports:
        raise Error("E3002", op.target, level="L5")
    p = plan.before.ports[op.target]
    if p.management:
        raise Error("E7002", "management interface")
    prop, value = op.prop, op.value
    plan.scope = "interface " + op.target
    if prop in ("mode", "access_vlan", "allowed", "native") and p.layer != 2:
        raise Error("E3002", "L2 required", level="L5")
    if prop == "address" and p.layer != 3:
        raise Error("E3002", "L3 required", level="L5")
    mode = {"access_vlan": "access", "native": "trunk", "allowed": "trunk"}.get(prop)
    if mode and mode != p.mode:
        raise Error("E3004", f"{p.mode} ≠ {mode}", hints=("switchport mode " + mode + " / port link-type " + mode,))
    if prop == "allowed":
        return _trunk(plan, driver, profile, p)
    if prop in ("access_vlan", "native"):
        _check_ids(profile, plan.before, frozenset({int(value)}))
    if prop == "native":
        plan.level = "L3"
        if value not in p.allowed:
            raise Error("E3004", f"PVID {value} ∉ allowed", hints=("allow VLAN first",))
        plan.risk = "high"
        plan.notes.append("W3004 · check native VLAN tagging and peer PVID")
    old = getattr(p, prop)
    if old == value:
        return
    if prop == "mode":
        plan.level = "L3"
        if p.mode == "trunk" or p.access_vlan != 1:
            raise Error("E3004", "non-default port mode",
                        hints=("restore access VLAN 1 before changing mode",
                               "trunk-to-access migration is not supported"))
        plan.notes.append(f"target trunk default = {vlan_text(p.allowed)}")
    if prop == "address":
        _check_ip(plan, p, str(value))
    if prop == "enabled" and not value:
        plan.risk = "high"
        _guard_routes(plan, p)
    state = plan.before.clone()
    setattr(state.ports[op.target], prop, value)
    plan.steps.append(Step(driver.port(prop, value), (driver.port(prop, old),), state))


def _route(plan: Plan, driver: Driver) -> None:
    op = plan.intent
    plan.level = "L3"
    create = op.action == "create"
    route = (op.target, str(op.value))
    if (route in plan.before.routes) == create:
        if not create and any(dest == op.target for dest, _ in plan.before.routes):
            raise Error("E3004", f"{op.target} · 下一跳不匹配 / next-hop mismatch",
                        hints=("do show ip route", "display ip routing-table"), level="L3")
        return
    plan.risk = "high" if not create or op.target == "0.0.0.0/0" else "medium"
    if create:
        if any(dest == op.target for dest, _ in plan.before.routes):
            raise Error("E3004", "ECMP not modeled")
        hop = IPv4Address(str(op.value))
        for p in plan.before.ports.values():
            if not p.address or not p.enabled or p.management:
                continue
            ip = IPv4Interface(p.address)
            if hop in ip.network and hop != ip.ip and (ip.network.prefixlen >= 31 or hop not in (
                    ip.network.network_address, ip.network.broadcast_address)):
                break
        else:
            raise Error("E3004", f"next-hop {hop}", hints=("configure connected L3 interface first",))
    state = plan.before.clone()
    (state.routes.add if create else state.routes.remove)(route)
    plan.notes.append("W3005 · local static route only / preference and forwarding not verified")
    plan.steps.append(Step(driver.route(*route, create), (driver.route(*route, not create),), state))


def plan_change(profile: Profile, state: State, op: Intent) -> Plan:
    feature = {"vlan": "vlan_name" if op.prop else "vlan", "route": "route"}.get(op.resource, op.prop)
    require(profile, feature)
    if profile.mechanism != "immediate":
        raise Error("E3003", f"activation = {profile.mechanism}")
    driver = Driver(profile.vendor)
    plan = Plan(op, state.clone(), risk="medium")
    if op.resource == "vlan":
        _vlan(plan, driver, profile)
    elif op.resource == "interface":
        _interface(plan, driver, profile)
    elif op.resource == "route":
        _route(plan, driver)
    elif op.resource == "device" and op.prop == "hostname":
        if state.hostname != op.value:
            after = state.clone()
            after.hostname = str(op.value)
            plan.steps.append(Step(driver.hostname(after.hostname), (driver.hostname(state.hostname),), after))
    else:
        raise Error("E4001", op.resource)
    return plan


def commands(plan: Plan, driver: Driver) -> list[str]:
    return [cmd for step in plan.steps for cmd in driver.wrap(plan.scope, [step.command])]


def diff(plan: Plan, *, reverse: bool = False) -> str:
    op, a, b = plan.intent, plan.before, plan.after
    if reverse:
        a, b = b, a
    if not plan.steps:
        return "∅  no change"
    if op.resource == "interface":
        def value(s: State):
            v = getattr(s.ports[op.target], op.prop)
            return vlan_text(v) if isinstance(v, frozenset) else v
        return f"{op.target} · {op.prop}   {value(a)!r} → {value(b)!r}"
    if op.resource == "device":
        return f"hostname   {a.hostname} → {b.hostname}"
    if op.resource == "route":
        added = (op.target, op.value) in b.routes
        return f"{'+' if added else '-'} {op.target} via {op.value}"
    return "\n".join(f"VLAN {v}   {a.vlans.get(v, '∅')!r} → {b.vlans.get(v, '∅')!r}"
                     for v in sorted(a.vlans.keys() | b.vlans.keys()) if a.vlans.get(v) != b.vlans.get(v))
