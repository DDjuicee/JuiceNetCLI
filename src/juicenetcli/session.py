"""User-facing virtual session. Planning, approval and execution are distinct operations."""
from __future__ import annotations

import re
from collections import deque
from secrets import token_hex
from uuid import uuid4

from . import checkpoint, preview
from .alternative import GatewayReview
from .audit import Journal
from .drivers import Driver
from .errors import Error, clean
from .executor import Device, check_pending, check_rollback, execute, rollback, verify
from .interface_changes import InterfaceChanges
from .model import SYNTAX, Context, Intent, Plan, State
from .output import (
    display_brief,
    display_overview,
    display_routes,
    display_vlans,
    interface_view,
    simulated,
    simulated_overview,
    simulated_rows,
    simulated_vlans,
    single_ip_raw,
)
from .parser import interface_key, offers, parse
from .planner import commands, dependent_routes, diff, plan_change
from .query_report import LiveReport
from .route_status import configured_routes, lookup
from .views import navigate

MANAGEMENT = (
    ":help", ":syntax cisco", ":syntax huawei", ":syntax native", ":device info", ":capabilities",
    ":compatibility", ":history", ":plan", ":diff", ":verify", ":rollback", ":rollback preview", ":alternative",
    ":discard", ":raw", ":audit", ":lang zh", ":lang en", ":errors brief", ":errors standard",
    ":errors debug", ":fault", ":sessions", ":new cisco", ":new huawei", ":use", ":disconnect", ":exit",
)
OFFLINE_COMMANDS = (
    ":reconnect", ":device info", ":sessions", ":use", ":disconnect", ":exit", ":help",
    ":new cisco", ":new huawei", ":lang zh", ":lang en", ":audit", ":history", ":capabilities",
)


def info(plan: Plan, driver: Driver) -> str:
    header = f"{plan.level} · {plan.risk} · {plan.intent.action} {plan.intent.resource}"
    body = [header, diff(plan), *plan.notes, *("  " + cmd for cmd in commands(plan, driver))]
    return "\n".join(body)


class Session:
    def __init__(self, device: Device, syntax: str = "native", *, dry_run=False, manual=False,
                 lang="zh", journal: Journal | None = None, strict_queries: bool = False,
                 live_report: LiveReport | None = None):
        self.device = device
        self.profile = device.profile
        self.driver = Driver(self.profile.vendor)
        self.ctx = Context(self.profile.vendor if syntax == "native" else syntax)
        self.lang, self.errors = lang, "standard"
        self.strict_queries = strict_queries
        self.live_report = live_report
        self.dry_run, self.manual = dry_run or not device.simulation, manual
        self.mode = ("SIM DRY-RUN" if self.dry_run else "SIMULATION") if device.simulation else "SSH READ-ONLY"
        self.id = uuid4().hex
        self.journal = journal or Journal()
        self.history: deque[str] = deque(maxlen=100)
        self.undos: deque[Plan] = deque(maxlen=32)
        self.point = checkpoint.Checkpoint()
        self.preview: State | None = None
        self.preview_base: State | None = None
        self.pending: Plan | None = None
        self.last: Plan | None = None
        self.failed_undo: tuple[Plan, str] | None = None
        self.expected: State | None = None
        self.code = ""
        self.alternative: GatewayReview | None = None
        self.raw = ""
        self.closed = False
        self.audit_failed = False
        self.recovery_failed = False
        self.ssh_preview = ""
        self.changes = InterfaceChanges()
        self.event("open")

    @property
    def blocked(self) -> bool:
        return self.audit_failed or self.recovery_failed

    @property
    def offline(self) -> bool:
        return not self.device.simulation and not self.device.connected

    def recovery_hint(self) -> str:
        return self.tr("已断开。输入 :reconnect 重新核对设备，或用 :disconnect 关闭此会话。",
                       "Disconnected. Use :reconnect to check the device again or :disconnect to close.")

    def tr(self, zh: str, en: str) -> str:
        return zh if self.lang == "zh" else en

    def effective(self) -> State:
        return self.preview if self.preview is not None else self.device.snapshot()

    def management_commands(self) -> tuple[str, ...]:
        commands = MANAGEMENT + (":changes", ":changes clear")
        if self.ctx.view == "interface" and not self.pending:
            commands += (":interface config", ":interface status")
        if not self.device.simulation:
            hidden = {":verify", ":rollback", ":rollback preview", ":alternative", ":fault"}
            return tuple(cmd for cmd in commands if cmd not in hidden)
        commands += (":route-impact",)
        if not self.dry_run and self.profile.writable:
            commands += checkpoint.COMMANDS
        return commands + preview.COMMANDS if self.dry_run else commands

    def _ssh_help(self) -> str:
        """List local actions plus reads valid in this syntax and view. No device lookup."""
        cisco = self.ctx.syntax == "cisco"
        config = self.ctx.view not in ("user", "priv")
        prefix = "do " if cisco and config else ""
        reads = (["sh ver", "sh ip int br", "sh ip int <port> br", "sh int <port>", "sh vlan id <id>",
                  "sh ip ro <IPv4>"] if cisco else
                 ["dis ver", "dis ip int br", "dis ip int <port>", "dis int <port>", "dis vlan <id>",
                  "dis ip rou <IPv4>"])
        if cisco and self.ctx.view != "user":
            reads += ["sh int stat", "sh vl br", "sh run int <port>"]
        elif not cisco:
            reads += ["dis int br", "dis vl br", "dis cur int <port>"]
        lines = [
            f"SSH · {self.tr('只读', 'read-only')} · {SYNTAX[self.ctx.syntax]} · {self.ctx.view}",
            self.tr("按当前语法查询，端口编号以设备为准", "Queries in this syntax. Use device port numbers."),
            *["  " + prefix + command for command in reads],
            self.tr("IP 摘要可追加 | inc down", "Append | inc down to the IP summary"),
        ]
        if self.ctx.view == "interface":
            lines += [self.tr("当前接口", "Current port") + "   :interface config   :interface status"]
            lines += [self.tr("仅本地预览，先读 :interface config", "Local preview only. Read :interface config first"),
                      "  shutdown  /  " + ("no shutdown" if cisco else "undo shutdown"),
                      ("  do sh vl br  →  switchport access vlan <id>" if cisco else
                       "  dis vl br  →  port default vlan <id>")]
        elif self.ctx.view == "global":
            lines += [self.tr("从 IP 摘要选择端口", "Choose a port from the IP summary") + "   int <port>"]
            rename = "hostname <name>" if cisco else "sysname <name>"
            lines += [self.tr("改名预览会读取当前配置", "Name preview reads the current configuration") + "   " + rename]
        else:
            enter = "en  →  conf t" if cisco and self.ctx.view == "user" else "conf t" if cisco else "sys"
            lines += [self.tr("本地视图，不改变设备权限", "Local views. No change to device privileges.") + "   " + enter]
        lines += [self.tr(":plan / :diff 只看预览，:new 创建模拟器会话",
                          ":plan / :diff show previews. :new opens a simulator session."),
                  self.tr(":raw 查看上次回显，可包含筛选前的记录",
                          ":raw shows the last output, which may include unfiltered rows.")]
        commands = self.management_commands()
        lines.extend("  ".join(commands[i:i + 3]) for i in range(0, len(commands), 3))
        return "\n".join(lines)

    def route_impact(self) -> str:
        if not self.device.simulation or self.ctx.view != "interface":
            raise Error("E1002", hints=("simulate · interface <id>",))
        self.check_preview()
        state = self.effective()
        port = state.ports[self.ctx.target]
        if port.layer != 3:
            raise Error("E3002", "L3 required", level="L5")
        affected = dependent_routes(state, port)
        mode = "SIM DRY-RUN" if self.preview is not None else "SIM"
        label = self.tr("静态路由依赖", "Static route dependencies")
        header = f"[{mode}] {self.ctx.target} · {label} ({len(affected)})"
        return "\n".join([header, *affected])

    def check_preview(self) -> None:
        if self.preview_base is not None and self.device.snapshot() != self.preview_base:
            raise Error("E6003", hints=(":discard",))

    def inspect_preview(self, command: str) -> str:
        if not self.dry_run or not self.device.simulation:
            raise Error("E1002", hints=("simulate --dry-run",))
        if self.preview is None or self.preview_base is None:
            raise Error("E6004", hints=(self.tr("请先预演一条配置命令", "Preview a change first"),))
        self.check_preview()
        header = "SIM DRY-RUN · " + self.tr("累计预演，未执行", "Cumulative preview, not applied")
        key = command.partition(" ")[2]
        if not key:
            return header + "\n" + preview.changes(self.preview_base, self.preview, self.lang)
        output = (display_brief(simulated_rows(self.preview), self.ctx.syntax) if key == "brief" else
                  simulated(key, self.preview, self.profile, self.ctx.syntax))
        return f"[{header}] {self.driver.query(key)}\n" + output

    def prompt(self) -> str:
        if self.offline:
            return "[SSH OFFLINE] :reconnect >"
        return self.ctx.prompt(self.effective().hostname)

    def summary(self) -> str:
        if self.offline:
            return f"JuiceNetCLI · SSH OFFLINE · {self.device.destination}\n" + self.recovery_hint()
        p = self.profile
        software = (f"  /  VRP software {p.vrp_software_version}" if p.vrp_software_version
                    and p.os_version != f"VRP Version {p.vrp_software_version}" else "")
        selected = f"Interface       {self.ctx.target}\n" if self.ctx.view == "interface" else ""
        return (f"JuiceNetCLI Session · {self.mode}\n"
                f"Target Device   {self.device.snapshot().hostname}  /  {p.model}\n"
                f"Target OS       {p.vendor.title()}  /  {p.os_version}{software}\n"
                f"Input Syntax    {SYNTAX[self.ctx.syntax]}  /  {self.ctx.view}\n"
                f"{selected}"
                f"Transport       {'Memory' if self.device.simulation else 'SSH'}  /  {self.device.view}\n"
                f"Write access    {p.writable and not self.dry_run and not self.blocked}  /  {p.mechanism}" +
                ("\n" + self.device.inventory_warning if getattr(self.device, "inventory_warning", "") else ""))

    def event(self, event: str, plan: Plan | None = None, result="", correlation="") -> None:
        try:
            self.journal.record(self.id, self.profile.vendor, self.mode, event,
                                plan.intent.resource if plan else "", plan.risk if plan else "",
                                result, correlation)
        except Error:
            self.audit_failed = True
            raise

    def check_approval(self) -> None:
        if self.pending is None:
            return
        try:
            if self.blocked:
                raise Error("E7001")
            check_pending(self.device, self.pending)
        except Error as exc:
            exc.d.suggestions += (":discard",)
            raise

    def _interface_state(self) -> State:
        """Retain partial rows for diagnosis, never offer them for navigation."""
        state = self.effective()
        if not self.device.simulation and self.device.inventory_warning:
            return State(state.hostname)
        return state

    def complete(self, prefix: str) -> list[str]:
        if self.closed:
            return [s for s in (":sessions", ":use", ":exit") if s.startswith(prefix.lstrip())]
        if self.offline:
            return [s for s in OFFLINE_COMMANDS if s.startswith(prefix.lstrip())]
        if prefix.lstrip().startswith(":"):
            opts = list(self.management_commands())
            if self.pending and (":apply " + self.code).startswith(prefix.lstrip()):
                try:
                    self.check_approval()
                except Error:
                    # Completion must not consume the plan or interrupt the terminal.
                    pass
                else:
                    opts.append(":apply " + self.code)
            return [s for s in opts if s.startswith(prefix.lstrip())]
        return offers(self.ctx, prefix, self.profile, list(self._interface_state().ports), ssh=not self.device.simulation)

    def run(self, line: str) -> str:
        if not line.strip():
            return ""
        ticket, self.point.ticket = self.point.ticket, ""
        op = None
        try:
            if self.closed:
                raise Error("E2003")
            if not line.lstrip().startswith(":"):
                # Even a rejected follow-up request must not display a previous VIP.
                self.alternative = None
            if len(line) > 1024:
                raise Error("E1003", "≤ 1024")
            if line.strip().endswith("?"):
                return "  ".join(self.complete(line.rstrip()[:-1])) or "∅"
            self.history.append(clean(line))
            if line.strip().startswith(":"):
                # A valid confirmation consumes the plan before any native step can fail.
                if self.pending and line.strip() == ":apply " + self.code:
                    op = self.pending.intent
                return clean(self.manage(line.strip(), ticket), simulated_output=self.device.simulation)
            if self.offline:
                raise Error("E2003")
            if self.pending:
                self.check_approval()
                raise Error("E7003", hints=(":plan", ":apply " + self.code, ":discard"))
            op = parse(line, self.ctx)
            return clean(self.dispatch(op), simulated_output=self.device.simulation)
        except Error as exc:
            if ((op is None or op.action in ("enter", "leave"))
                    and not line.lstrip().startswith(":") and not self.pending
                    and not self.recovery_failed and not self.offline and not self.closed):
                # A valid interface token can still fail inventory lookup during navigation.
                self.last = self.expected = None
                self.ssh_preview = ""
                self.forget_interface_read()
            if exc.d.error_code == "E7004":
                self.audit_failed = True
            if exc.d.error_code == "E6002" or exc.d.configuration_state in ("unknown", "partial"):
                self.recovery_failed = True
                self.alternative = None
                self.expected = None
            if op and exc.d.source_span == (0, 0):
                exc.d.source_span = op.span
                exc.d.ir = clean(f"{op.action} {op.resource} {op.target} {op.prop}")
            if self.offline:
                if not self.strict_queries:
                    exc.d.suggestions += (self.recovery_hint(),)
            elif exc.d.error_code.startswith("E2") and not self.device.connected:
                self.closed = True
            source = op.source if op is not None and op.source else line
            exc.bind(source[:1024], self.ctx, self.profile)
            if exc.d.error_code != "E7004":
                try:
                    result = exc.d.error_code
                    if exc.d.rollback_state != "not needed":
                        result += f" {exc.d.configuration_state}/{exc.d.rollback_state}"
                    self.event("error", result=result, correlation=exc.d.correlation_id)
                except Error:
                    exc.d.suggestions += ("E7004 / audit unavailable",)
            raise
        finally:
            if self.offline:
                self.ctx = Context(self.ctx.syntax)
                self.changes.clear()
                self.raw = self.ssh_preview = ""
                self.alternative = None

    def forget_interface_read(self) -> None:
        if not self.device.simulation:
            self.device.clear_interface_read()
            if self.ctx.view == "interface":
                self.ssh_preview = ""

    def dispatch(self, op: Intent) -> str:
        if op.action in ("enter", "leave"):
            self.forget_interface_read()
            next_ctx = navigate(self.ctx, op, self.profile, self._interface_state())
            if next_ctx is None:
                self.closed = True
            else:
                self.ctx = next_ctx
                if (not self.device.simulation and op.resource == "interface"
                        and op.target.casefold() != next_ctx.target.casefold()):
                    label = self.tr("SSH 本地只读视图", "SSH local read-only view")
                    return f"[{label}] {next_ctx.target}"
            return ""
        if op.action == "query":
            selection = op.extensions[0] if op.extensions else None
            # Only one explicit unfiltered membership read can corroborate a selected port.
            if (not self.device.simulation and self.ctx.view == "interface" and not selection
                    and op.resource == "vlans" and op.prop == "brief"):
                self.ssh_preview = ""
                return self._vlan_overview(None, selected=self.ctx.target)
            self.forget_interface_read()
            if op.resource == "ports" and op.prop == "status":
                return self._port_overview(selection)
            if op.resource == "vlans" and op.prop == "id":
                return self._vlan_detail(op.value)
            if op.resource == "vlans" and op.prop == "brief":
                return self._vlan_overview(selection)
            if op.resource == "routes" and op.prop == "lookup":
                return self._lookup_route(op.value)
            if op.prop == "selected":
                return self._selected_query(op.resource)
            return self.query(op.resource, selection, interface=op.target)
        if not self.device.simulation:
            self.ssh_preview = self.raw = ""
            self.event("preview." + op.resource)
            admin = op.resource == "interface" and op.prop == "enabled"
            access = op.resource == "interface" and op.prop == "access_vlan"
            summary = "do sh vlan brief" if self.ctx.syntax == "cisco" else "dis vlan brief"
            try:
                self.ssh_preview = self.device.preview(op)
            except Error as exc:
                if access and exc.d.error_code == "E3003":
                    exc.d.suggestions += (self.tr(
                        f"先依次执行 :interface config 和 {summary}。核实当前 Access VLAN 和目标 VLAN。",
                        f"Run :interface config then {summary}. Check the access VLAN and target VLAN."),)
                if admin and exc.d.error_code == "E3003":
                    exc.d.suggestions += (self.tr(
                        "需未分配地址的千兆 Access 口，且当前接口配置明确写出管理状态并与摘要一致。",
                        "Requires an unnumbered Gigabit Access port with explicit admin state matching the summary."),)
                raise
            if admin:
                self.ssh_preview += "\n" + self.tr(
                    "仅预览管理状态，未下发。无法确认管理路径或业务影响。再次预览前请重读接口配置。",
                    "Administrative state only. Nothing sent. Check access and traffic impact independently. "
                    "Read the interface configuration again for another preview.")
            if access:
                self.ssh_preview += "\n" + self.tr(
                    "只预览已列出的 VLAN。未下发，管理路径和业务影响未知。再次预览前请重读接口配置和成员表。",
                    "Listed VLANs only. Nothing sent. Management and traffic impact unknown. "
                    "Read configuration and membership again for another preview.")
            return self.ssh_preview
        if not self.profile.writable or self.blocked:
            raise Error("E7001")
        # Verification belongs to the latest change attempt. The undo stack is independent.
        self.expected = None
        self.last = None
        self.check_preview()
        baseline = self.effective()
        try:
            plan = plan_change(self.profile, baseline, op)
        except Error as exc:
            if exc.d.compatibility_level == "L4" and op.prop == "hsrp" and op.target in baseline.ports:
                self.alternative = GatewayReview(op.target, dict(op.extensions)["group"], str(op.value),
                                                 baseline.ports[op.target])
            raise
        self.last = plan
        self.event("plan", plan)
        if self.dry_run:
            if self.preview_base is None:
                self.preview_base = plan.before
            self.preview = plan.after
            self.enter_vlan(op)
            return "DRY-RUN · " + self.tr("仅预览，未修改", "preview only, unchanged") + "\n" + info(plan, self.driver)
        if not plan.steps:
            verify(self.device, plan.before)
            self.expected = plan.before
            self.enter_vlan(op)
            return self.tr("已回读，无需变更", "Read back, no change")
        if self.manual or plan.risk == "high":
            self.pending, self.code = plan, token_hex(3)
            return info(plan, self.driver) + "\n" + self.tr("未执行，确认请键入 ", "Pending, type ") + (
                f":apply {self.code}   /   :discard")
        return self.apply(plan)

    def enter_vlan(self, op: Intent) -> None:
        if op.resource == "vlan" and op.action == "create" and op.target:
            self.ctx = Context(self.ctx.syntax, "vlan", op.target)

    def apply(self, plan: Plan) -> str:
        if self.dry_run or self.blocked or not self.device.simulation:
            raise Error("E7001")
        self.event("execute", plan)
        try:
            execute(self.device, plan)
        except Error as exc:
            exc.d.compatibility_level, exc.d.risk_level = plan.level, plan.risk
            raise
        self.undos.append(plan)
        self.point.advance(1, len(self.undos))
        self.expected = plan.after
        self.enter_vlan(plan.intent)
        try:
            self.event("verified", plan)
        except Error as exc:
            exc.d.configuration_state, exc.d.rollback_state = "changed", "pending"
            raise
        return info(plan, self.driver) + "\n" + self.tr("SIM · 已回读验证", "SIM · verified by readback")

    def _lookup_route(self, address: str) -> str:
        self.raw = ""
        self.event("query.routes")
        if self.device.simulation:
            routes = configured_routes(self.device.snapshot().routes)
            label = self.tr("SIM · 仅已配置的静态路由", "SIM · configured static routes only")
            if self.preview is not None:
                label += self.tr(" · 实际状态，查看预演请用 :preview", " · actual state, see :preview for candidate")
        else:
            routes = self.device.route_table()
            label = self.tr("IPv4 · 表内最长前缀 · 未验证转发", "IPv4 · longest listed prefix · forwarding unverified")
        result = lookup(routes, address)
        self.raw = "\n".join(row.raw for row in result)
        view = display_routes(result, self.ctx.syntax, self.profile.vendor, self.lang == "zh")
        return f"[{label} · {len(result)}] {self.driver.query('routes')}\n{view}"

    def _vlan_overview(self, selection: tuple[str, str] | None, *, selected: str = "") -> str:
        self.raw = ""
        self.event("query.vlans")
        if self.device.simulation:
            state = self.device.snapshot()
            self.raw = simulated("vlans", state, self.profile, self.profile.vendor)
            view = simulated_vlans(state, self.ctx.syntax, selection, self.lang == "zh")
            label = self.tr("SIM · VLAN · (T) 表示模拟 Trunk", "SIM · VLAN · (T) simulated trunk")
            if self.preview is not None:
                label += self.tr(" · 实际状态，查看预演请用 :preview", " · actual state, see :preview for candidate")
        else:
            records = self.device.vlan_overview(selected)
            self.raw = "\n".join(item.raw for item in records)
            view = display_vlans(records, self.ctx.syntax, selection, self.lang == "zh")
            label = self.tr("VLAN 摘要 · ? 未知 · - 未列出端口", "VLAN summary · ? unknown · - no ports listed")
            if self.profile.vendor == "huawei":
                label += self.tr(" · TG 带标签 · UT 无标签", " · TG tagged · UT untagged")
        return f"[{label}] {self.driver.query('vlans')}\n{view}"

    def _vlan_detail(self, vid: int) -> str:
        self.raw = ""
        self.event("query.vlans")
        if self.device.simulation:
            state = self.device.snapshot()
            if vid not in state.vlans:
                raise Error("E4002", "VLAN · missing")
            state.vlans = {vid: state.vlans[vid]}
            self.raw = view = simulated("vlans", state, self.profile, self.ctx.syntax)
            label = "SIM · VLAN"
            if self.preview is not None:
                label += self.tr(" · 实际状态，查看预演请用 :preview", " · actual state, see :preview for candidate")
        else:
            vlan = self.device.vlan_detail(vid)
            self.raw = vlan.raw
            view = vlan.display(self.ctx.syntax, self.lang == "zh")
            label = self.tr("单 VLAN · 仅列出的端口 · ? 未知", "one VLAN · listed ports only · ? unknown")
        return f"[{label}] {self.driver.query('vlans')}\n{view}"

    def _port_overview(self, selection: tuple[str, str] | None) -> str:
        self.raw = ""
        self.event("query.ports")
        if self.device.simulation:
            state = self.device.snapshot()
            self.raw, view = simulated_overview(state, self.ctx.syntax, selection, self.lang == "zh")
            label = self.tr("SIM · 模拟管理状态 · 链路未知", "SIM · simulated admin state · link unknown")
            if self.preview is not None:
                label += self.tr(" · 实际状态，查看预演请用 :preview", " · actual state, see :preview for candidate")
        else:
            records = self.device.port_overview()
            self.raw = "\n".join(item.raw for item in records)
            view = display_overview(records, self.ctx.syntax, selection, self.lang == "zh")
            label = self.tr("状态摘录", "observed states") + f" · {len(records)}"
        return f"[{label}] {self.driver.query('ports')}\n{view}"

    def _port_status(self, name: str) -> str:
        if self.device.simulation:
            state = self.device.snapshot()
            key = interface_key(name)
            matches = {port: data for port, data in state.ports.items() if interface_key(port) == key}
            if key is None or len(matches) != 1:
                raise Error("E4002", "interface · missing or ambiguous")
            # Snapshot only. The simulator has administrative state, no observed line protocol.
            state.ports = matches
            self.raw = simulated("ports", state, self.profile, self.profile.vendor)
            output = self.raw
            label = self.tr("SIM · 单接口状态 · 模拟管理状态", "SIM · one interface · simulated admin state")
            if self.preview is not None:
                label += self.tr(" · 实际状态，查看预演请用 :preview", " · actual state, see :preview for candidate")
        else:
            status = self.device.port_status(name)
            self.raw = status.raw
            output = status.display(self.ctx.syntax)
            label = self.tr("单接口状态 · 仅状态行", "one interface · status lines only")
        return f"[{label}] {self.driver.query('ports')}\n{output}"

    def _selected_query(self, key: str) -> str:
        """Resolve the current local interface before reading. Never fall back to an unscoped query."""
        if self.offline:
            raise Error("E2003")
        if self.pending:
            self.check_approval()
            raise Error("E7003", hints=(":plan", ":discard"))
        if self.ctx.view != "interface":
            raise Error("E1002", hints=("interface <id>",))
        target = self.ctx.target
        if not interface_key(target) or target not in self._interface_state().ports:
            self.raw = ""
            raise Error("E3003", "interface")
        return self.query(key, interface=target)

    def query(self, key: str, selection: tuple[str, str] | None = None, *, interface: str = "") -> str:
        cmd = self.driver.query(key)
        scoped = selection if key == "brief" and selection and selection[0] == "interface" else None
        self.raw = ""
        if key == "config":
            self.ssh_preview = ""
        self.event("query." + key)
        if key == "ports" and interface:
            return self._port_status(interface)
        if self.device.simulation:
            state = self.device.snapshot()
            native = simulated(key, state, self.profile, self.profile.vendor)
            if interface:
                from .ssh import filtered_interface
                self.raw = output = filtered_interface(native, interface)
            else:
                self.raw = single_ip_raw(native, scoped) if scoped else native
                if key == "brief":
                    rows = simulated_rows(state)
                    output = display_brief(rows, self.ctx.syntax, selection, self.lang == "zh")
                    self.changes.observe(rows)
                else:
                    output = simulated(key, state, self.profile, self.ctx.syntax)
            label = "SIM · native" if key == "config" else "SIM"
        else:
            try:
                checked = selection is not None or self.live_report is not None
                if interface:
                    text = self.device.read(key, interface=interface)
                else:
                    text = self.device.read(key, require_header=True) if checked else self.device.read(key)
                self.raw = "" if scoped else clean(text)
            finally:
                if key == "brief" and self.live_report is None:
                    if self.device.checked_brief:
                        self.changes.observe(self.device.brief_rows)
                    else:
                        self.changes.clear()
                if (key == "brief" and self.ctx.view == "interface" and
                        self.ctx.target not in self._interface_state().ports):
                    self.ctx = Context(self.ctx.syntax, "global")
            output, label = self.raw, self.tr("原生输出，未转换", "native output, untranslated")
            if key == "brief":
                if (self.strict_queries or checked) and self.device.inventory_warning:
                    raise Error("E4002", self.device.inventory_warning,
                                hints=(self.tr("请检查接口摘要的列和完整性",
                                               "Check the interface summary for missing fields"),))
                if self.device.brief_rows and self.live_report is None:
                    output = display_brief(self.device.brief_rows, self.ctx.syntax, selection, self.lang == "zh")
                    if scoped:
                        self.raw = single_ip_raw(clean(text), scoped)
                    label = self.tr("已解析行，缺失字段为 ?，:raw 查看原文", "parsed rows, ? unknown, :raw for original")
                if self.device.inventory_warning:
                    label += " · " + self.device.inventory_warning
            if self.live_report is not None:
                self.live_report.add(self.ctx.syntax, key, self.device.brief_rows, selection)
                return ""
        if interface:
            if converted := interface_view(self.raw, self.profile.vendor, self.ctx.syntax):
                output = converted
                label = "SIM · " if self.device.simulation else ""
                label += f"{SYNTAX[self.profile.vendor]} → {SYNTAX[self.ctx.syntax]}"
                label += self.tr(" · 只读对照，:raw 看原文", " · read-only view, :raw for original")
            label += self.tr(" · 单接口片段", " · one interface, partial")
        if self.device.simulation and self.preview is not None:
            label += self.tr(" · 实际状态，查看预演请用 :preview", " · actual state, see :preview for candidate")
        return f"[{label}] {cmd}\n{output}"

    def undo_last(self, *, preview: bool) -> str:
        # Audit outages allow recovery. A failed or uncertain recovery never allows a blind retry.
        if self.dry_run or self.pending or not self.device.simulation or self.recovery_failed:
            raise Error("E7001")
        if not self.undos:
            raise Error("E7001" if self.blocked else "E6004")
        plan = self.undos[-1]
        if preview:
            check_rollback(self.device, plan)
            lines = [self.tr("SIM · 回滚预览，未修改", "SIM · rollback preview, unchanged"),
                     diff(plan, reverse=True)]
            for step in reversed(plan.steps):
                lines.extend(self.driver.wrap(plan.scope, list(step.inverse)))
            return "\n".join(lines)

        audit_error = None
        try:
            self.event("rollback", plan)
        except Error as exc:
            audit_error = exc
        try:
            rollback(self.device, plan)
        except Error as exc:
            if exc.d.error_code == "E6002" or exc.d.configuration_state in ("unknown", "partial"):
                self.failed_undo = plan, exc.d.error_code
            raise
        self.expected = self.undos.pop().before
        self.point.advance(-1, len(self.undos))
        self.alternative = None
        self.ctx = Context(self.ctx.syntax)
        self.last = None
        try:
            self.event("restored", plan)
        except Error as exc:
            audit_error = audit_error or exc
        if audit_error:
            audit_error.d.configuration_state, audit_error.d.rollback_state = "restored", "verified"
            raise audit_error
        return self.tr("SIM · 回滚成功，已验证 · user", "SIM · rollback verified · user")

    def manage(self, line: str, ticket: str = "") -> str:
        if line in checkpoint.COMMANDS or line.startswith(":restore "):
            return self.point.handle(self, line, ticket)
        if line in (":exit", ":disconnect"):
            self.changes.clear()
            self.closed = True
            return ""
        if line == ":reconnect":
            if not self.offline:
                raise Error("E1002", hints=(":device info",))
            self.event("reconnect")
            fresh = self.device.reconnect()
            self.journal.register(fresh.destination, fresh.profile.vendor)
            self.event("reconnected", result="read-only")
            self.device, self.profile = fresh, fresh.profile
            self.changes.clear()
            self.ctx = Context(self.ctx.syntax)
            return self.tr("已重新核对设备。仍然只读，请从头选择操作。",
                           "Device checked. Still read-only. Select the next operation.") + "\n" + self.summary()
        if line == ":help" and self.offline:
            return self.recovery_hint() + "\n" + "\n".join(OFFLINE_COMMANDS)
        if line == ":help" and not self.device.simulation:
            return self._ssh_help()
        if line == ":help":
            return ("\n".join(self.management_commands()) + "\n:apply <code>   ·   ? / Tab\n" +
                    self.tr(":rollback 只撤销最近一次已验证变更，可先用 :rollback preview 查看",
                            ":rollback undoes only the last verified change. Inspect with :rollback preview"))
        if line == ":device info":
            return self.summary()
        if line in (":changes", ":changes clear"):
            if self.offline:
                raise Error("E2003")
            return self.changes.report(self.lang == "zh", reset=line.endswith(" clear"), syntax=self.ctx.syntax,
                                       in_config=self.ctx.view not in ("user", "priv"), simulated=self.device.simulation)
        if line in (":interface config", ":interface status"):
            self.forget_interface_read()
            return self._selected_query("config" if line == ":interface config" else "ports")
        if line == ":capabilities":
            return self.profile.evidence + "\n" + "\n".join(
                f"{k:<20} {v}" for k, v in sorted(self.profile.features.items()))
        if line == ":compatibility":
            return self.tr("L1 等价 · L2 组合 · L3 条件 · L4 仅供评估 · L5 拒绝 · UNKNOWN 阻止写入",
                           "L1 direct · L2 composed · L3 conditional · L4 review only · L5 blocked · UNKNOWN no write")
        if line == ":history":
            return "\n".join(self.history)
        if line == ":audit":
            return self.journal.recent(self.id)
        if line == ":raw":
            return self.raw or "∅"
        if line == ":alternative":
            review = self.alternative
            if not review or not self.device.simulation or self.ctx.target != review.interface:
                return "∅"
            try:
                self.check_preview()
                return review.render(self.effective(), self.lang, candidate=self.preview is not None)
            except Error:
                self.alternative = None
                raise
        if line in preview.COMMANDS:
            return self.inspect_preview(line)
        if line == ":route-impact":
            return self.route_impact()
        if line in (":plan", ":diff"):
            self.check_approval()
            if not self.device.simulation:
                return self.ssh_preview or "∅"
            self.check_preview()
            if self.failed_undo:
                plan, code = self.failed_undo
                detail = self.tr("撤销未验证，已暂停写入。以下为撤销目标，请另行核对当前状态。",
                                 "Undo unverified. Writes paused. Intended undo only. Check current state.")
                return f"ROLLBACK FAILED · {code} · {detail}\n" + diff(plan, reverse=True)
            if not self.last:
                return "∅"
            if line == ":diff":
                if self.expected is None and not self.dry_run and not self.pending:
                    return "FAILED · " + self.tr("计划未通过验证", "Plan not verified") + "\n" + diff(self.last)
                return diff(self.last)
            if self.pending:
                header = "PENDING · :apply " + self.code
            elif self.dry_run:
                header = "DRY-RUN"
            elif self.expected is None:
                header = "FAILED · " + self.tr("此计划未通过验证", "Plan not verified")
            else:
                header = self.tr("最近计划 · 用 :verify 检查状态", "Last plan · check state with :verify")
            return header + "\n" + info(self.last, self.driver)
        if line == ":discard" or re.fullmatch(":syntax [a-z]+", line):
            arg = line.split()[-1]
            if line != ":discard" and arg not in ("cisco", "huawei", "native"):
                raise Error("E1003", hints=(":syntax native",))
            if line != ":discard" and (self.pending or self.preview):
                raise Error("E7003", hints=(":discard",))
            syntax = self.ctx.syntax if line == ":discard" else arg
            self.forget_interface_read()
            self.ctx = Context(self.profile.vendor if syntax == "native" else syntax)
            self.pending = self.preview = self.preview_base = self.last = None
            self.code = self.raw = self.ssh_preview = ""
            self.alternative = None
            return SYNTAX[self.ctx.syntax] + " · user"
        if line.startswith(":apply"):
            if not self.pending or line != ":apply " + self.code:
                reason = self.tr("执行确认码无效", "Invalid apply confirmation") if self.pending else self.tr(
                    "当前没有待确认的计划", "No plan is awaiting confirmation")
                raise Error("E7003", reason, hints=(":plan",))
            plan, self.pending, self.code = self.pending, None, ""
            return self.apply(plan)
        if line == ":verify":
            if not self.expected or self.preview or self.pending:
                raise Error("E6004")
            verify(self.device, self.expected)
            return self.tr("SIM · 已回读验证", "SIM · verified by readback")
        if line in (":rollback", ":rollback preview"):
            return self.undo_last(preview=line == ":rollback preview")
        if line in (":lang zh", ":lang en"):
            self.lang = line.split()[1]
            return self.lang
        if line in (":errors brief", ":errors standard", ":errors debug"):
            self.errors = line.split()[1]
            return self.errors
        if line == ":fault" and self.device.simulation:
            return ("SIM · " + self.tr("当前故障 ", "Active fault ") + (self.device.fault or "∅") +
                    "\n:fault verify | partial | fail:<n> | disconnect | rollback | clear")
        if line == ":fault clear":
            if not self.device.simulation:
                raise Error("E7001")
            self.device.fault = ""
            return self.tr("SIM · 已清除故障注入", "SIM · Fault injection cleared")
        if re.fullmatch(r":fault (verify|partial|disconnect|rollback|fail:[1-9]\d*)", line):
            if not self.device.simulation:
                raise Error("E7001")
            self.device.fault = line.split()[1]
            return "SIM · " + self.device.fault
        raise Error("E1001", hints=(":help",))
