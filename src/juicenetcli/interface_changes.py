"""Adjacent IP summaries and one optional pinned observation per session. Memory only."""
from collections.abc import Sequence

from .model import Vendor
from .output import Row, ip_statistics

_LIMIT = 20


class InterfaceChanges:
    def __init__(self) -> None:
        self._previous: dict[str, Row] = {}
        self._current: dict[str, Row] = {}
        self._pinned: dict[str, Row] | None = None

    def clear(self) -> None:
        self._previous = {}
        self._current = {}
        self._pinned = None

    def observe(self, rows: Sequence[Row]) -> None:
        snapshot = {row.name.casefold(): row for row in rows}
        if not rows or len(snapshot) != len(rows):
            self.clear()
            return
        self._previous, self._current = self._current, snapshot

    def command(self, line: str, zh: bool, *, syntax: Vendor | None = None,
                in_config: bool = False, simulated: bool = False) -> str:
        if line == ":stats":
            return self._statistics(zh, simulated)
        if line == ":changes pin":
            if self._pinned is not None:
                return ("已有固定基准。请先用 :changes unpin 解除。" if zh else
                        "Already pinned. Use :changes unpin first.")
            if not self._current:
                return "请先查询完整 IP 接口摘要。" if zh else "Read the full IP interface summary first."
            self._pinned = self._current
            count = len(self._pinned)
            noun = "record" if count == 1 else "records"
            text = f"已固定 {count} 条接口记录作为基准。" if zh else f"Pinned {count} interface {noun}."
            return ("SIM · " if simulated else "") + text
        if line == ":changes unpin":
            if self._pinned is None:
                return "没有固定基准。" if zh else "No pinned reference."
            self._pinned = None
            return "已解除固定，恢复相邻两次对比。" if zh else "Unpinned. Comparing adjacent readings."
        return self.report(zh, reset=line == ":changes clear", syntax=syntax, in_config=in_config, simulated=simulated)

    def _statistics(self, zh: bool, simulated: bool) -> str:
        """Describe only the latest complete read, independently of the comparison baseline."""
        rows = list(self._current.values())
        if not rows:
            return "请先查询 IP 接口摘要。" if zh else "Read the IP interface summary first."
        noun = "interface" if len(rows) == 1 else "interfaces"
        heading = (f"[最近一次 IP 摘要 · 筛选前] {len(rows)} 个接口" if zh else
                   f"[Last IP summary · before filtering] {len(rows)} {noun}")
        if simulated:
            disabled = sum(row.physical == "admin down" for row in rows)
            enabled = len(rows) - disabled
            admin = (f"管理启用 {enabled} · 管理关闭 {disabled} · 链路状态未知" if zh else
                     f"Enabled {enabled} · Disabled {disabled} · Link state unknown")
            return "SIM · " + heading + "\n" + admin
        stats = ip_statistics(rows)
        names = ("物理", "协议", "管理关闭", "未分配地址") if zh else (
            "Physical", "Protocol", "Admin down", "Unassigned")
        lines = [heading]
        for name, key in zip(names, ("physical", "protocol")):
            pair = stats[key]
            lines.append(f"{name} · up {pair['up']} · down {pair['down']}")
        lines.append(f"{names[2]} {stats['admin_down']} · {names[3]} {stats['unassigned']}")
        return "\n".join(lines)

    def report(self, zh: bool, *, reset: bool = False, syntax: Vendor | None = None,
               in_config: bool = False, simulated: bool = False) -> str:
        if reset:
            self.clear()
            return "已清除用于对比的接口记录。" if zh else "Interface observations cleared."
        before, after = self._pinned or self._previous, self._current
        if not before or self._pinned is after:
            hint = "dis ip int br" if syntax == "huawei" else "sh ip int br"
            if syntax == "cisco" and in_config:
                hint = "do " + hint
            if syntax is None:
                hint += " 或 dis ip int br" if zh else " or dis ip int br"
            if zh:
                return f"还需查询 {1 if after else 2} 次完整 IP 接口摘要。请用 {hint}。"
            more = "once more" if after else "twice"
            return f"Read the full IP interface summary {more}. Use {hint}."
        details = []
        added = removed = changed = 0
        for key in sorted(before.keys() | after.keys()):
            if key not in before:
                added += 1
                line = f"+ {after[key].name}"
            elif key not in after:
                removed += 1
                line = f"- {before[key].name}"
            else:
                old, new = before[key], after[key]
                fields = []
                if old.physical != new.physical:
                    label = "Admin" if simulated else "PHY"
                    fields.append(f"{label} {old.physical} → {new.physical}")
                if old.protocol != new.protocol:
                    fields.append(f"Protocol {old.protocol} → {new.protocol}")
                if old.address != new.address:
                    fields.append("IP 地址变化" if zh else "IP address changed")
                if old.vpn != new.vpn:
                    fields.append("VPN 变化" if zh else "VPN changed")
                if not fields:
                    continue
                changed += 1
                line = f"~ {new.name}  " + " · ".join(fields)
            if len(details) < _LIMIT:
                details.append(line)
        counts = (f"新增 {added} · 消失 {removed} · 变化 {changed}" if zh else
                  f"added {added} · removed {removed} · changed {changed}")
        title = "IP 接口摘要 · 筛选前" if zh else "IP summary · before filtering"
        if self._pinned is not None:
            title = "固定基准 · 筛选前" if zh else "Pinned reference · before filtering"
        if simulated:
            title = "SIM · " + title
        total = added + removed + changed
        if total > len(details):
            rest = total - len(details)
            details.append(f"另有 {rest} 项" if zh else f"{rest} more differences")
        return "\n".join([f"[{title}] {len(before)} → {len(after)}", counts, *details])
