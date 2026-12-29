"""Single bounded recovery point for a writable simulation session."""
from __future__ import annotations

from dataclasses import dataclass
from secrets import token_hex
from typing import TYPE_CHECKING

from .errors import Error
from .model import Plan, State
from .planner import diff, plan_change
from .preview import changes

if TYPE_CHECKING:
    from .session import Session

COMMANDS = (":checkpoint", ":checkpoint status", ":checkpoint clear", ":restore", ":restore preview")


@dataclass
class Checkpoint:
    baseline: State | None = None
    depth: int = 0
    expired: bool = False
    ticket: str = ""

    def advance(self, delta: int, available: int) -> None:
        """Count only verified changes. Never silently move the recovery boundary."""
        self.ticket = ""
        if self.baseline is None:
            return
        self.depth += delta
        if not 0 <= self.depth <= available:
            self.baseline, self.depth, self.expired = None, 0, True

    def status(self, s: Session) -> str:
        if self.expired:
            return s.tr("恢复点已过期，请重新设置", "Checkpoint expired. Set a new checkpoint.")
        if self.baseline is None:
            return s.tr("尚未设置恢复点", "No checkpoint")
        return s.tr("恢复点之后的变更", "Changes since checkpoint") + f" · {self.depth}/{s.undos.maxlen}"

    def _chain(self, s: Session) -> list[Plan]:
        """Preflight every link before the first write, even when the net diff is empty."""
        if self.baseline is None or not self.depth:
            raise Error("E6004", self.status(s), hints=(":checkpoint status",))
        plans = list(reversed(s.undos))[:self.depth]
        cursor = s.device.snapshot()
        if len(plans) != self.depth:
            raise Error("E6003")
        for plan in plans:
            if cursor != plan.after or plan_change(s.device.profile, plan.before, plan.intent) != plan:
                raise Error("E6003")
            cursor = plan.before
        if cursor != self.baseline:
            raise Error("E6003")
        return plans

    def handle(self, s: Session, line: str, ticket: str) -> str:
        if not s.device.simulation or s.dry_run:
            raise Error("E7001")
        if line == ":checkpoint status":
            return self.status(s)
        if line == ":checkpoint clear":
            self.baseline, self.depth, self.expired = None, 0, False
            return s.tr("恢复点已清除，模拟配置未修改", "Checkpoint cleared. Simulation unchanged.")
        if s.pending:
            raise Error("E7003", hints=(":plan", ":discard"))
        if s.blocked or not s.device.profile.writable:
            raise Error("E7001")
        with s.device.lock:
            if line == ":checkpoint":
                if self.baseline is not None:
                    raise Error("E3004", self.status(s), hints=(":checkpoint clear",))
                baseline = s.device.snapshot()
                s.event("checkpoint")
                self.baseline, self.depth, self.expired = baseline, 0, False
                return s.tr("SIM · 已设置恢复点", "SIM · checkpoint set") + " · :restore preview"
            preview = line in (":restore", ":restore preview")
            if not preview and (not ticket or line != ":restore " + ticket):
                reason = s.tr("恢复确认码无效或已过期", "Invalid or expired restore confirmation")
                raise Error("E7003", reason, hints=(":restore preview",))
            plans = self._chain(s)
            count = len(plans)
            if preview:
                title = s.tr("SIM · 恢复预览，未修改", "SIM · restore preview, unchanged")
                rows = [title, changes(plans[0].after, self.baseline, s.lang)]
                rows.extend(f"{i}/{count} · " + diff(plan, reverse=True)
                            for i, plan in enumerate(plans, 1))
                self.ticket = token_hex(3)
                rows.append(s.tr("逐项撤销，遇错即停。确认请输入 ", "Undo until the first error. Confirm with ")
                            + ":restore " + self.ticket)
                return "\n".join(rows)

            s.event("restore.begin", result=str(count))
            try:
                for plan in plans:
                    if not s.undos or s.undos[-1] is not plan:
                        raise Error("E6003")
                    s.undo_last(preview=False)
            except Error as exc:
                completed = count - self.depth
                exc.d.suggestions += (s.tr("已验证的撤销步数", "Verified undo steps") +
                                      f" {completed}/{count} · :checkpoint status",)
                if 0 < completed < count and exc.d.configuration_state != "unknown":
                    if exc.d.error_code == "E7004":
                        # The last undo is verified. Keep single-step recovery available.
                        exc.d.configuration_state, exc.d.rollback_state = "changed", "pending"
                    else:
                        exc.d.configuration_state, exc.d.rollback_state = "partial", "failed"
                raise
            return s.tr("SIM · 已恢复到恢复点，逐项验证通过", "SIM · checkpoint restored and verified") + (
                f" · {count}/{count}")
