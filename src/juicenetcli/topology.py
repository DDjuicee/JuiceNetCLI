"""Read the declared, wired part of an eNSP project without running the simulator."""
import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET

from . import __version__
from .errors import Error

_MAX_BYTES = 2 * 1024 * 1024
_MAX_ELEMENTS = 32768
_MODELS = {name.lower(): name for name in (
    "AR201", "AR1220", "AR2220", "S3700", "S5700", "AC6005", "AP6050",
    "PC", "Laptop", "Cloud", "STA", "FRSW", "MCS",
)}
_CHILDREN = {
    None: ("topo",), "topo": ("devices", "lines", "shapes", "txttips"),
    "devices": ("dev",), "dev": ("slot",), "slot": ("interface", "interfaceMap"),
    "lines": ("line",), "line": ("interfacePair",), "shapes": ("shape",), "txttips": ("txttip",),
}
_FIELDS = {
    "dev": ("id", "model", "name", "com_port"), "interface": ("count",),
    "line": ("srcDeviceID", "destDeviceID"), "interfacePair": ("srcIndex", "tarIndex"),
}
_ENCODING = re.compile(rb"""^(?:\xef\xbb\xbf)?<\?xml\s+[^?]*?\bencoding\s*=\s*["']([^"']*)["']""")


class _Invalid(Exception):
    def __init__(self, reason: str, **location: int):
        super().__init__(reason)
        self.detail = {"reason": reason, **location}


class _ProjectTree(ET.TreeBuilder):
    """Retain connectivity and local console fields. The hierarchy bounds nesting depth."""

    def __init__(self):
        super().__init__()
        self.stack = [None]
        self.elements = 0

    def doctype(self, name, pubid, system):
        raise _Invalid("unsupported_xml")

    def start(self, tag, attrs):
        self.elements += 1
        if self.elements > _MAX_ELEMENTS:
            raise _Invalid("too_many_elements")
        if tag not in _CHILDREN.get(self.stack[-1], ()):
            raise _Invalid("invalid_structure")
        self.stack.append(tag)
        return super().start(tag, {k: attrs[k] for k in _FIELDS.get(tag, ()) if k in attrs})

    def end(self, tag):
        self.stack.pop()
        return super().end(tag)

    def data(self, data):
        if data.strip():
            raise _Invalid("invalid_structure")


def _read(path: Path) -> str:
    if str(path).replace("\\", "/").startswith("//") or path.is_symlink() or not path.is_file():
        raise OSError
    with path.open("rb") as stream:
        data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise OSError
    declaration = _ENCODING.match(data)
    encoding = declaration[1].lower() if declaration else b"utf-8"
    if encoding in (b"gbk", b"gb18030"):
        return data.decode("gb18030")
    if encoding not in (b"unicode", b"utf-8", b"utf8"):
        raise _Invalid("unsupported_encoding")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Legacy eNSP projects can declare UNICODE but contain Chinese Windows text.
        if encoding != b"unicode":
            raise
        return data.decode("gb18030")


def _number(value: str | None, **location: int) -> int:
    if not value or not re.fullmatch(r"[0-9]{1,9}", value):
        raise _Invalid("invalid_number", **location)
    return int(value)


def _inventory(text: str) -> dict:
    root = ET.fromstring(text, parser=ET.XMLParser(target=_ProjectTree()))
    return _validate(root)


def _validate(root: ET.Element) -> dict:
    devices, lines = root.find("devices"), root.find("lines")
    if devices is None or lines is None or len(root) != len({child.tag for child in root}):
        raise _Invalid("invalid_structure")
    if len(devices) == 0:
        raise _Invalid("empty_topology")

    nodes = {}
    for index, dev in enumerate(devices, 1):
        key, model = dev.get("id", "").strip(), dev.get("model", "").strip()
        if not key or not model:
            raise _Invalid("invalid_node", node=index)
        if key in nodes:
            raise _Invalid("duplicate_node", node=index)
        ports = sum(_number(port.get("count"), node=index) for port in dev.iterfind("slot/interface"))
        nodes[key] = {"index": index, "model": _MODELS.get(model.lower(), "other"),
                      "ports": ports, "linked_ports": 0}

    used = set()
    links = 0
    for group, line in enumerate(lines, 1):
        src, dst = (line.get(k, "").strip() for k in ("srcDeviceID", "destDeviceID"))
        if src not in nodes or dst not in nodes:
            raise _Invalid("unknown_node", link_group=group)
        if len(line) == 0:
            raise _Invalid("empty_link", link_group=group)
        for pair, edge in enumerate(line, 1):
            where = {"link_group": group, "pair": pair}
            for key, field in ((src, "srcIndex"), (dst, "tarIndex")):
                port = _number(edge.get(field), **where)
                if port >= nodes[key]["ports"]:
                    raise _Invalid("port_out_of_range", **where)
                if (key, port) in used:
                    raise _Invalid("reused_port", **where)
                used.add((key, port))
                nodes[key]["linked_ports"] += 1
            links += 1
    return {"devices": len(nodes), "links": links, "nodes": list(nodes.values()),
            "cloud_nodes": sum(n["model"] == "Cloud" for n in nodes.values())}


def console_target(path: Path, name: str) -> tuple[str, int]:
    """Resolve exactly one authorized node. Never use a host address from XML."""
    try:
        if path.suffix.casefold() != ".topo" or not name.strip() or not name.isprintable():
            raise _Invalid("invalid_node")
        root = ET.fromstring(_read(path), parser=ET.XMLParser(target=_ProjectTree()))
        if _validate(root)["cloud_nodes"]:
            raise _Invalid("external_link")
        devices = root.findall("devices/dev")
        matches = [d for d in devices if d.get("name", "").strip().casefold() == name.strip().casefold()]
        if len(matches) != 1:
            raise _Invalid("invalid_node")
        node = matches[0]
        model = _MODELS.get(node.get("model", "").strip().lower())
        if model not in ("S3700", "S5700", "AR201", "AR1220", "AR2220"):
            raise _Invalid("invalid_node")
        port = _number(node.get("com_port"))
        if not 1024 <= port <= 65535 or sum(_number(d.get("com_port", "0")) == port for d in devices) != 1:
            raise _Invalid("invalid_number")
        return model, port
    except (OSError, UnicodeError):
        raise Error("E1005", "local .topo") from None
    except (_Invalid, ET.ParseError, ValueError, LookupError):
        raise Error("E1003", "eNSP · .topo / node / model / com_port / Cloud") from None


def inspect_topology(path: Path) -> dict:
    report = {"schema_version": 1, "version": __version__, "mode": "offline", "ok": False,
              "device_checked": False, "isolation_verified": False}
    try:
        report.update(_inventory(_read(path)), ok=True)
    except (OSError, UnicodeError):
        report.update(error_code="E1005", reason="unreadable_file")
    except _Invalid as exc:
        report.update(error_code="E1003", **exc.detail)
    except (ET.ParseError, ValueError, LookupError):
        report.update(error_code="E1003", reason="invalid_xml")
    except Exception:  # noqa: BLE001 - Never include arbitrary parser details or settings in the report.
        report.update(error_code="E9000", reason="internal")
    return report


_REASONS = {
    "unreadable_file": ("请检查本机文件、编码和 2 MiB 上限", "Check local file, encoding and 2 MiB limit"),
    "unsupported_encoding": ("不支持此编码声明", "Unsupported encoding declaration"),
    "unsupported_xml": ("不接受文档类型声明", "Document type declarations are unsupported"),
    "too_many_elements": ("元素超过 32768 个", "More than 32768 elements"),
    "invalid_xml": ("XML 格式有误", "Malformed XML"),
    "invalid_structure": ("工程结构不受支持", "Unsupported project structure"),
    "empty_topology": ("没有节点", "No nodes"),
    "invalid_node": ("缺少节点标识或型号", "Missing node ID or model"),
    "duplicate_node": ("节点标识重复", "Duplicate node ID"),
    "invalid_number": ("端口数量或索引无效", "Invalid port count or index"),
    "unknown_node": ("连线未引用有效节点", "Unknown link endpoint"),
    "empty_link": ("缺少端口对", "Missing port pair"),
    "port_out_of_range": ("端口索引越界", "Port index out of range"),
    "reused_port": ("端口重复占用", "Port used more than once"),
    "internal": ("内部错误", "Internal error"),
}


def run_topology(path: Path, *, lang: str, as_json: bool) -> int:
    report = inspect_topology(path)
    zh = lang == "zh"
    if as_json:
        print(json.dumps(report, sort_keys=True))
    elif not report["ok"]:
        parts = [report["error_code"], _REASONS[report["reason"]][0 if zh else 1]]
        for field, label in (("node", "节点"), ("link_group", "连线组"), ("pair", "端口对")):
            if field in report:
                parts.append(f"{label if zh else field.replace('_', ' ')} {report[field]}")
        print(" · ".join(parts))
    else:
        count, links = report["devices"], report["links"]
        print(f"eNSP 离线工程 · {count} 个节点 · {links} 条连线" if zh else
              f"eNSP offline project · Nodes {count} · Wired links {links}")
        print("序号  型号  已连端口 / 声明端口" if zh else "Index  Model  Linked / declared ports")
        for node in report["nodes"]:
            print(f"{node['index']:>4}  {node['model']:<8}  {node['linked_ports']} / {node['ports']}")
        if report["cloud_nodes"]:
            print("含 Cloud 节点，请在 eNSP 内核实外部绑定。" if zh else
                  "Cloud nodes present. Check external bindings in eNSP.")
        print("未连接设备，未验证运行状态、IP 接口或网络隔离。" if zh else
              "No device connection. Runtime state, IP interfaces and network isolation are unverified.")
    return 0 if report["ok"] else 1
