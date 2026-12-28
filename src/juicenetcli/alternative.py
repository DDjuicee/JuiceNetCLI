"""Non-executable gateway review for the simulator. No command generation."""
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Interface

from .errors import Error
from .model import Port, State


@dataclass(frozen=True)
class GatewayReview:
    interface: str
    group: str
    vip: str
    port: Port

    def render(self, state: State, lang: str, *, candidate: bool) -> str:
        if state.ports.get(self.interface) != self.port:
            raise Error("E6003")
        zh = lang == "zh"
        mode = "SIM DRY-RUN" if candidate else "SIM"
        lines = [
            f"[{mode} · L4] " + ("仅供评估，禁止执行" if zh else "Review only, execution blocked"),
            f"{self.interface} · HSRP {self.group} · VIP {self.vip}",
            ("候选协议 VRRP · 能力 UNKNOWN · VRID 未选定" if zh else
             "Candidate VRRP · capability UNKNOWN · VRID unassigned"),
        ]
        if int(self.group) == 0:
            lines.append("组号 0 超出 VRRP 的 VRID 范围 1–255。" if zh else
                         "Group 0 is outside the VRRP VRID range 1–255.")
        else:
            lines.append("不能自动沿用 HSRP 组号，请先核对两端的 VRID。" if zh else
                         "Do not assume the same group number. Review the VRID on both peers.")
        lines.extend(self.local_checks(zh))
        lines.append("两种协议不能互通。需核对两端协议、优先级、定时器和抢占策略，切换可能导致网关中断。" if zh else
                     "Protocols do not interoperate. Check peers, priority, timers and preemption. "
                     "A change could interrupt gateway service.")
        return "\n".join(lines)

    def local_checks(self, zh: bool) -> list[str]:
        p = self.port
        if p.management:
            return ["管理接口受保护，禁止修改。" if zh else "Protected management port. Changes are blocked."]
        if p.layer != 3:
            return ["当前是二层端口，缺少三层接口。" if zh else "Layer 2 port. A routed interface is required."]
        notes = []
        if not p.enabled:
            notes.append("接口已关闭。" if zh else "The interface is shut down.")
        vip = IPv4Address(self.vip)
        if vip.is_multicast or vip.is_unspecified or vip.is_loopback or int(vip) == 2**32 - 1:
            notes.append("虚拟地址不适合作为单播网关。" if zh else "Unsuitable unicast gateway address.")
        elif not p.address:
            notes.append("缺少接口 IPv4 地址，无法核对网段。" if zh else "No IPv4 address to check the subnet.")
        else:
            local = IPv4Interface(p.address)
            net = local.network
            if vip == local.ip:
                notes.append("虚拟地址与接口地址相同，需核对地址归属。" if zh else
                             "VIP matches the interface address. Check address ownership.")
            elif vip not in net:
                notes.append(f"虚拟地址不在直连网段 {net}。" if zh else f"VIP is outside the connected subnet {net}.")
            elif net.prefixlen < 31 and vip in (net.network_address, net.broadcast_address):
                notes.append("虚拟地址是网络地址或广播地址。" if zh else "VIP is a network or broadcast address.")
            else:
                notes.append(f"虚拟地址在直连网段 {net}，占用情况未知。" if zh else
                             f"VIP is in the connected subnet {net}. Availability is unknown.")
        return notes
