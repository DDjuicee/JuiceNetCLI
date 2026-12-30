"""Two validated IP brief observations per session. No transport or persistent storage."""
from collections.abc import Sequence

from .model import Vendor
from .output import Row

_LIMIT = 20


class InterfaceChanges:
    def __init__(self) -> None:
        self._previous: dict[str, Row] = {}
        self._current: dict[str, Row] = {}

    def clear(self) -> None:
        self._previous = {}
        self._current = {}

    def observe(self, rows: Sequence[Row]) -> None:
        snapshot = {row.name.casefold(): row for row in rows}
        if not rows or len(snapshot) != len(rows):
            self.clear()
            return
        self._previous, self._current = self._current, snapshot

    def report(self, zh: bool, *, reset: bool = False, syntax: Vendor | None = None,
               in_config: bool = False, simulated: bool = False) -> str:
        if reset:
            self.clear()
            return "已清除用于对比的接口记录。" if zh else "Interface observations cleared."
        before, after = self._previous, self._current
        if not before:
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
        if simulated:
            title = "SIM · " + title
        total = added + removed + changed
        if total > len(details):
            rest = total - len(details)
            details.append(f"另有 {rest} 项" if zh else f"{rest} more differences")
        return "\n".join([f"[{title}] {len(before)} → {len(after)}", counts, *details])
