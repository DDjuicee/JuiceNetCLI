"""Structured diagnostics. Never persist arbitrary input or device transcripts."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from uuid import uuid4

from .model import SYNTAX, Context, Profile

CODES = {
    "E1001": ("无法识别该命令或参数", "Unknown command or argument"),
    "E1002": ("当前视图不允许该命令", "Wrong view"),
    "E1003": ("参数无效或超出范围", "Invalid parameter or range"),
    "E1004": ("缩写有歧义", "Ambiguous abbreviation"),
    "E1005": ("本地文件或输入输出失败", "Local file or I/O failure"),
    "E1006": ("会话已断开，请用 :sessions 查看并用 :use 编号选择",
              "Disconnected. List sessions with :sessions and select one with :use <number>"),
    "E2001": ("SSH 连接超时，请检查地址、端口和网络", "SSH timed out, check host, port and network"),
    "E2002": ("SSH 身份认证失败，请检查账号与密钥", "SSH authentication failed, check account and key"),
    "E2003": ("连接中断或无法建立，请检查网络和 SSH 服务", "Connection failed or lost, check network and SSH"),
    "E2004": ("主机密钥未通过验证，请通过可信渠道核验", "Host key verification failed, verify out of band"),
    "E2005": ("无法确认仍是原设备，请核对设备和系统版本后重新连接",
              "Cannot confirm the original device. Check the target and release before connecting again"),
    "E2006": ("本机 eNSP 控制台不可用，请核对 Windows 客户端、已启动的节点和工程",
              "Local eNSP console unavailable. Check the Windows client, running node and project"),
    "E2007": ("eNSP 控制台需要登录或确认。请在客户端处理后重新连接",
              "Login or confirmation needed. Use the eNSP client and reconnect"),
    "E3001": ("协议不兼容，替代方案仅供评估", "Incompatible protocol, alternative for review only"),
    "E3002": ("目标设备或接口不支持此操作", "Unsupported on this device or port"),
    "E3003": ("缺少可靠能力或状态证据，禁止写入", "Unknown capability or state, write blocked"),
    "E3004": ("配置依赖或现有状态冲突", "Configuration dependency or state conflict"),
    "E4001": ("NOT_IMPLEMENTED · 兼容层尚未实现此转换", "NOT_IMPLEMENTED · engine rule unavailable"),
    "E4002": ("无法可靠解析设备输出", "Cannot reliably parse device output"),
    "E5002": ("设备执行失败，请核对下方命令及状态", "Device command failed, inspect command and state"),
    "E6001": ("回读与预期不一致，请检查实际配置", "Readback mismatch, inspect actual configuration"),
    "E6002": ("回滚未通过验证，请人工检查", "Rollback not verified, inspect manually"),
    "E6003": ("快照已过期，请重新读取并规划", "Stale snapshot, read and plan again"),
    "E6004": ("没有可验证或可回滚的记录", "No eligible verification or undo record"),
    "E7001": ("权限不足或会话只读", "Insufficient permission or read-only session"),
    "E7002": ("安全策略拒绝操作", "Operation blocked by safety policy"),
    "E7003": ("请核对计划或预演", "Check the plan or preview"),
    "E7004": ("本地审计不可用，停止后续写入", "Local audit unavailable, writes suspended"),
    "E9000": ("兼容层内部异常，请保留事件 ID", "Internal engine error, retain the event ID"),
}
STAGES = {
    "1": "parse", "2": "transport", "3": "capability", "4": "translation",
    "5": "execution", "6": "verification", "7": "policy", "9": "internal",
}
SENSITIVE = re.compile(
    r"(?i)(?a:\b)(?:pass(?:word|phrase|wd)|(?<!-)pass|secret|community|username|token|private[- ]key|"
    r"key-string|cipher|authentication-key|pre-shared-key|shared-key|snmp-server|"
    r"local-user|radius-server|tacacs-server|key-chain|public-key|credential|"
    r"enable\s+sec\w*|user\s+pass\w*|api[-_]key)(?a:\b)"
)
_DESCRIPTION = "|".join("description"[:n] for n in range(4, len("description") + 1))
FREE_TEXT = re.compile(rf"(?i)^\s*(?:{_DESCRIPTION}|name)\s+\S")
LABEL_WORD = re.compile(
    r"""(?i)\b(?:username|community|secret|snmp-server)(?=-[a-z0-9][a-z0-9_-]*(?:\s|['"]|$))"""
)
TOKEN_LAB_DESCRIPTION = re.compile(rf"\s*(?:{_DESCRIPTION})\s+token-lab\s*", re.IGNORECASE)
TOKEN_LAB_OUTPUT = re.compile(r"""(?<![\w-])token-lab(?=\s*$|['"])""", re.IGNORECASE)


def invalid_script_line(line: str) -> bool:
    """Input has already been split on CR/LF. A tab is the only permitted control."""
    return any(ch != "\t" and unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in line)


def clean(text: str, *, simulated_output: bool = False) -> str:
    text = re.sub(r"(?is)-----BEGIN [^-]*KEY-----.*?(?:-----END [^-]*KEY-----|$)", "[redacted]", text)
    text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c)[0] != "C")
    rows = []
    for line in text.split("\n"):
        # Only exempt the label prefix. Keep scanning the suffix and any other fields.
        checked = LABEL_WORD.sub("", line) if simulated_output or FREE_TEXT.match(line) else line
        # A token may itself contain hyphens. Only the literal lab label is safe on input.
        if simulated_output or TOKEN_LAB_DESCRIPTION.fullmatch(line):
            checked = TOKEN_LAB_OUTPUT.sub("", checked)
        # Scan compatibility forms too, without rewriting legitimate descriptions.
        sensitive = SENSITIVE.search(checked) or (
            not checked.isascii() and SENSITIVE.search(unicodedata.normalize("NFKC", checked)))
        rows.append("[redacted]" if sensitive else line)
    return "\n".join(rows)


@dataclass
class Diagnostic:
    error_code: str
    severity: str = "error"
    category: str = ""
    message: str = ""
    original_command: str = ""
    source_span: tuple[int, int] = (0, 0)
    source_syntax: str = ""
    current_view: str = ""
    required_view: str = ""
    target_vendor: str = ""
    target_model: str = ""
    target_os_version: str = ""
    destination: str = ""
    processing_stage: str = ""
    root_cause: str = ""
    possible_causes: tuple[str, ...] = ()
    responsibility: str = ""
    compatibility_level: str = ""
    risk_level: str = ""
    suggestions: tuple[str, ...] = ()
    generated_commands: tuple[str, ...] = ()
    executed_commands: tuple[str, ...] = ()
    failed_command: str = ""
    device_raw_response: str = ""
    configuration_state: str = "unchanged"
    rollback_state: str = "not needed"
    correlation_id: str = field(default_factory=lambda: uuid4().hex)
    ir: str = ""

    def render(self, lang: str = "zh", mode: str = "standard") -> str:
        zh = lang == "zh"
        msg = CODES[self.error_code][0 if zh else 1]
        lines = []
        if self.original_command and mode != "brief":
            a, b = self.source_span
            cmd = self.original_command
            if "[redacted]" in cmd:
                a, b = 0, len(cmd)
            def width(s):
                return sum(2 if unicodedata.east_asian_width(c) in "FW" else 1 for c in s)
            lines.extend([cmd.expandtabs(), " " * width(cmd[:a].expandtabs()) +
                          "^" * max(1, width(cmd[:b].expandtabs()) - width(cmd[:a].expandtabs()))])
        detail = " ".join(filter(None, (self.compatibility_level, self.root_cause)))
        lines.append(f"[JuiceNetCLI {self.error_code}] {msg} {detail}".rstrip())
        if self.destination:
            lines.append(("已确认目标 " if zh else "Confirmed target ") + self.destination)
        if self.required_view:
            lines.append(("所需视图 " if zh else "Required view ") + self.required_view)
        if self.possible_causes and mode != "brief":
            lines.append("可能原因" if zh else "Possible causes")
            for cause in self.possible_causes:
                chinese, _, english = cause.partition(" / ")
                lines.append("  " + (chinese if zh or not english else english))
        lines.extend(("建议 " if zh else "Try ") + s for s in self.suggestions)
        if mode != "brief":
            context = (self.source_syntax, self.current_view, self.target_vendor,
                       self.target_model, self.target_os_version)
            if any(context):
                lines.append(f"{self.source_syntax} · {self.current_view} → {self.target_vendor} "
                             f"{self.target_model} {self.target_os_version} · {self.processing_stage} "
                             f"({self.responsibility}) {self.risk_level}")
            elif self.processing_stage:
                lines.append(f"{self.processing_stage} ({self.responsibility}) {self.risk_level}".strip())
            if self.failed_command:
                done, total = len(self.executed_commands), len(self.generated_commands)
                label = (f"失败步骤 {done + 1}/{total} · 此前已验证 {done} 步" if zh else
                         f"Failed step {done + 1}/{total} · {done} previously verified")
                lines.append(f"{label} · {self.failed_command} {self.device_raw_response}".rstrip())
            lines.append("ID " + self.correlation_id)
        if mode == "debug":
            lines.append(str(asdict(self)))
        states = {"unchanged": "未修改", "unknown": "未知，请重新连接并检查实际配置",
                  "partial": "部分修改", "changed": "已修改", "restored": "已恢复",
                  "verified": "成功，已验证", "not needed": "无需回滚", "unconfirmed": "无法确认",
                  "failed": "失败", "pending": "待处理"}
        if zh:
            lines.append(f"配置状态 {states[self.configuration_state]} · 回滚状态 {states[self.rollback_state]}")
        else:
            lines.append(f"Configuration {self.configuration_state} · rollback {self.rollback_state}")
        return clean("\n".join(lines))


class Error(Exception):
    def __init__(self, code: str, detail: str = "", *, span=(0, 0), hints=(), level="", required=""):
        super().__init__(code)
        stage = STAGES[code[1]]
        owner = {"1": "input", "2": "transport", "3": "target", "4": "engine",
                 "5": "device", "6": "undetermined", "7": "policy", "9": "engine"}[code[1]]
        self.d = Diagnostic(code, category=stage, message=CODES[code][1], source_span=span,
                            processing_stage=stage, root_cause=clean(detail), responsibility=owner,
                            compatibility_level=level, suggestions=tuple(map(clean, hints)), required_view=required)

    def bind(self, source: str, ctx: Context, profile: Profile) -> Error:
        d = self.d
        d.original_command = clean(source)
        if "[redacted]" in d.original_command:
            d.suggestions = ("?",)
            d.ir = d.root_cause = d.device_raw_response = "[redacted]"
        d.source_syntax, d.current_view = SYNTAX[ctx.syntax], ctx.view
        # A failed read retains the identity observed before the session expired.
        d.target_vendor = d.target_vendor or profile.vendor
        d.target_model = d.target_model or profile.model
        d.target_os_version = d.target_os_version or profile.os_version
        return self
