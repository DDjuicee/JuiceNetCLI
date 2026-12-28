"""Net changes between the first simulated dry-run snapshot and its candidate."""
from .model import State, vlan_text

COMMANDS = (":preview", ":preview config", ":preview ports", ":preview vlans",
            ":preview brief", ":preview routes")


def changes(before: State, after: State, lang: str) -> str:
    """Compare model values, independent of command order and rendered syntax."""
    lines = []
    zh = lang == "zh"

    def describe(value):
        if isinstance(value, frozenset):
            return vlan_text(value) or "∅"
        if isinstance(value, bool):
            return ("启用" if value else "关闭") if zh else ("enabled" if value else "shutdown")
        return str(value) if value != "" else "∅"

    def change(label, old, new):
        if old != new:
            lines.append(f"{label}   {describe(old)} → {describe(new)}")

    change("设备名" if zh else "Hostname", before.hostname, after.hostname)
    for vid in sorted(before.vlans.keys() | after.vlans.keys()):
        if vid not in before.vlans:
            lines.append(f"+ VLAN {vid} {after.vlans[vid]}".rstrip())
        elif vid not in after.vlans:
            lines.append(f"- VLAN {vid} {before.vlans[vid]}".rstrip())
        else:
            change(f"VLAN {vid}", before.vlans[vid], after.vlans[vid])
    fields = {
        "mode": "端口模式" if zh else "Mode",
        "description": "描述" if zh else "Description",
        "enabled": "管理状态" if zh else "Admin state",
        "address": "IPv4",
        "access_vlan": "Access VLAN",
        "native": "PVID",
        "allowed": "允许的 VLAN" if zh else "Allowed VLANs",
    }
    # Physical ports are fixed in the simulator. A mode switch activates new defaults.
    for name, port in before.ports.items():
        target = after.ports[name]
        for prop, label in fields.items():
            old = getattr(port, prop)
            if port.mode != target.mode and target.mode == "trunk" and prop in ("native", "allowed"):
                old = "—"
            change(f"{name} · {label}", old, getattr(target, prop))
    for sign, routes in (("-", before.routes - after.routes), ("+", after.routes - before.routes)):
        lines.extend(f"{sign} {net} via {hop}" for net, hop in sorted(routes))
    return "\n".join(lines) or ("无净变化" if zh else "No net change")
