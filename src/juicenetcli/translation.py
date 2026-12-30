"""Offline translation of a validated batch into fixed reads and local operations."""
import json
import sys
from collections.abc import Iterator
from typing import Literal

from . import __version__
from .ensp_live import console_queries
from .errors import Error
from .model import SYNTAX, Intent, Vendor
from .parser import QUERIES
from .ssh import query_intents

_ACTIONS = {
    "enable": ("本地特权视图", "local privileged view"),
    "disable": ("本地用户视图", "local user view"),
    "interface": ("选择接口", "select interface"),
    "port_status": ("提取链路状态", "extract link status"),
    "vlan_brief": ("汇总 VLAN", "summarize VLANs"),
    "vlan_id": ("选择 VLAN", "select VLAN"),
    "longest_prefix": ("最长前缀匹配", "longest prefix match"),
    "include": ("包含筛选", "include filter"),
    "exclude": ("排除筛选", "exclude filter"),
}


def _actions(intent: Intent) -> list[str]:
    actions = []
    if intent.target:
        actions.append("interface")
    label = {("ports", "status"): "port_status", ("vlans", "brief"): "vlan_brief",
             ("vlans", "id"): "vlan_id", ("routes", "lookup"): "longest_prefix"}
    if (intent.resource, intent.prop) in label:
        actions.append(label[intent.resource, intent.prop])
    actions.extend(key for key, _ in intent.extensions)
    return actions


def _steps(commands: list[str], syntax: Vendor | None, ensp: bool) -> Iterator[tuple[Vendor, str | None, list[str]]]:
    if ensp:
        for source, key, selection in console_queries(commands, syntax):
            yield source, key, [selection[0]] if selection else []
        return
    if syntax is None:
        raise Error("E1003")
    for intent in query_intents(commands, syntax):
        if intent.action == "query":
            yield syntax, intent.resource, _actions(intent)
        else:
            yield syntax, None, [intent.resource]


def _render(plan: dict, zh: bool) -> str:
    title = "离线翻译 · 未连接设备" if zh else "Offline translation · no connection"
    channel = "eNSP" if plan["transport"] == "ensp" else "SSH"
    lines = [f"{title} · {channel} · {SYNTAX[plan['vendor']]}"]
    if plan["reads_config"]:
        lines.append("需要读取完整配置的权限。单接口筛选在本地完成。" if zh else
                     "Requires permission to read the full configuration. Interface selection is local.")
    lines.append("预计设备查询顺序，第一条核对设备身份" if zh else
                 "Expected reads in order. The first checks device identity.")
    lines.extend(f"  #{i}  {value}" for i, value in enumerate(plan["commands"], 1))
    lines.append("输入对应的查询编号和本地操作" if zh else "Input to read number and local actions")
    for entry in plan["steps"]:
        index = entry["native_index"]
        detail = [f"#{index}"] if index is not None else []
        detail.extend(_ACTIONS[key][0 if zh else 1] for key in entry["local"])
        lines.append(f"  -c {entry['command_index']}  {SYNTAX[entry['syntax']]}  →  " + " · ".join(detail))
    return "\n".join(lines)


def translate_batch(target: Vendor | Literal["ensp"], syntax: Vendor | Literal["native"] | None,
                    commands: list[str], *, lang: str, as_json: bool) -> int:
    """Emit a complete plan or a position and error code. Never repeat user-supplied arguments."""
    ensp = target == "ensp"
    vendor: Vendor = "huawei" if target == "ensp" else target
    source = vendor if syntax == "native" else syntax
    native = QUERIES[vendor]
    reads = [native["version"]]
    first = True
    steps = []
    error = None
    try:
        for i, (dialect, key, local) in enumerate(_steps(commands, source, ensp), 1):
            number = None
            if key is not None:
                if not first or key != "version":
                    reads.append(native[key])
                first = False
                number = len(reads)
            steps.append({"command_index": i, "syntax": dialect, "native_index": number, "local": local})
        if first:
            raise Error("E1003")
    except Error as exc:
        error = {"code": exc.d.error_code, "command_index": min(len(steps) + 1, len(commands))}
        steps, reads = [], []
    plan = {"schema_version": 1, "version": __version__, "offline": True, "ok": error is None,
            "vendor": vendor, "transport": "ensp" if ensp else "ssh", "commands": reads,
            "steps": steps, "reads_config": native["config"] in reads, "error": error}
    if as_json:
        print(json.dumps(plan, ensure_ascii=True))
    elif error:
        label = "整批未执行" if lang == "zh" else "Batch not executed"
        print(f"{label} · -c {error['command_index']} · {error['code']}", file=sys.stderr)
    else:
        print(_render(plan, lang == "zh"))
    return int(error is not None)
