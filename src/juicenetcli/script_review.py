"""Explain simulated changes with fixed categories, never command text or device values."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .model import Intent, Plan

if TYPE_CHECKING:
    from .session import Session

CHANGES = {
    "hostname": ("设置设备名", "Set hostname"),
    "create_vlan": ("创建 VLAN", "Create VLANs"),
    "delete_vlan": ("删除 VLAN", "Delete VLANs"),
    "name_vlan": ("设置 VLAN 名称", "Name a VLAN"),
    "create_route": ("添加静态路由", "Add a static route"),
    "delete_route": ("移除静态路由", "Remove a static route"),
    "description": ("设置端口描述", "Set port description"),
    "clear_description": ("移除端口描述", "Clear port description"),
    "enable": ("启用端口", "Enable port"),
    "disable": ("关闭端口", "Disable port"),
    "mode": ("切换端口模式", "Change port mode"),
    "access_vlan": ("设置接入口所属 VLAN", "Set access VLAN"),
    "native": ("设置端口默认 VLAN", "Set native VLAN"),
    "add_allowed": ("增加可通过的 VLAN", "Allow more VLANs"),
    "remove_allowed": ("移除可通过的 VLAN", "Remove allowed VLANs"),
    "replace_allowed": ("替换允许通过的 VLAN 列表", "Replace allowed VLAN list"),
    "address": ("设置接口地址", "Set interface address"),
    "clear_address": ("移除接口地址", "Clear interface address"),
    "preview": ("累计预演", "Cumulative preview"),
    "configuration": ("配置变更", "Configuration change"),
}
STATUS = {
    "verified": ("已在模拟器回读验证", "Verified on simulator"),
    "preview": ("仅预演", "Preview only"),
    "unchanged": ("无需变更", "No change needed"),
    "needs_confirmation": ("需确认，未执行", "Confirmation required, not executed"),
    "undo_preview": ("预览撤销，未执行", "Undo preview only"),
    "undone": ("已撤销", "Undone"),
    "discarded": ("已丢弃", "Discarded"),
    "blocked": ("已阻止", "Blocked"),
}
RISK = {"low": ("低风险", "Low risk"), "medium": ("中风险", "Medium risk"), "high": ("高风险", "High risk")}


def _category(op: Intent) -> str:
    if op.resource == "vlan" and op.prop == "name":
        return "name_vlan"
    if op.resource in ("vlan", "route"):
        key = f"{op.action}_{op.resource}"
    elif op.prop == "allowed":
        key = f"{op.action}_allowed"
    elif op.prop == "enabled":
        return "enable" if op.value else "disable"
    elif op.prop in ("description", "address") and not op.value:
        key = "clear_" + op.prop
    else:
        key = op.prop
    return key if key in CHANGES else "configuration"


def event(line: int, change: str, status: str, *, risk: str | None = None,
          steps: int | None = None, source: int | None = None) -> dict:
    return {"line": line, "change": change, "status": status, "risk": risk if risk in RISK else None,
            "planned_steps": steps, "source_line": source}


class Review:
    def __init__(self, events: list[dict]):
        self.events = events
        self.origins: list[tuple[int, str]] = []

    def record(self, number: int, cmd: str, session: Session, previous: Plan | None, had_preview: bool) -> None:
        if cmd in (":rollback", ":rollback preview"):
            # A no-op may have replaced session.last since the most recent real change.
            undo = cmd == ":rollback"
            origin, change = self.origins.pop() if undo else self.origins[-1]
            self.events.append(event(number, change, "undone" if undo else "undo_preview", source=origin))
        elif cmd == ":discard" and had_preview:
            self.events.append(event(number, "preview", "discarded"))
        elif (plan := session.last) is not None and plan is not previous:
            change = _category(plan.intent)
            if not plan.steps:
                status = "unchanged"
            elif session.pending:
                status = "needs_confirmation"
            elif session.dry_run:
                status = "preview"
            else:
                status = "verified"
                self.origins.append((number, change))
            self.events.append(event(number, change, status, risk=plan.risk if plan.steps else None,
                                     steps=len(plan.steps)))


def show_events(events: list[dict], zh: bool) -> None:
    lang = 0 if zh else 1
    for item in events:
        number, source = item["line"], item["source_line"]
        fields = [f"第 {number} 行" if zh else f"Line {number}", CHANGES[item["change"]][lang],
                  STATUS[item["status"]][lang]]
        if source:
            fields.append(f"对应第 {source} 行" if zh else f"From line {source}")
        if item["risk"]:
            fields.append(RISK[item["risk"]][lang])
        if count := item["planned_steps"]:
            fields.append(f"计划 {count} 步" if zh else f"Planned steps {count}")
        print("  " + " · ".join(fields))
