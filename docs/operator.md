# 跨厂商操作速查

在已授权的设备上继续使用自己熟悉的命令。左列目标是华为，右列目标是 Cisco。版本与 IP 接口摘要也能在本机华为 eNSP 上查询。真实连接只读，配置变更只支持下文列出的本地预览。

## 选入口

完整解压 [ZIP](https://github.com/DDjuicee/JuiceNetCLI/releases)，双击 `JuiceNetCLI.cmd`。安装 wheel 后也可以在交互终端运行 `jncli`。

| 按键 | 目标 | 第一条命令 |
| --- | --- | --- |
| `H` | 通过 SSH 连接华为 VRP，使用 Cisco 语法 | `sh ip int br` |
| `C` | 通过 SSH 连接 Cisco IOS，使用华为语法 | `dis ip int br` |
| `E` | Windows 上已经启动的 [本机华为 eNSP](ensp-connect.md) | `sh ver` 或 `dis ver` |

SSH 需预先核实主机密钥，配置公钥认证与只读权限。确认目标、账号与端口后输入 `CONNECT` 或“连接”。eNSP 需要工程路径与画布上的节点名。保持控制台空闲并停在用户视图。遇登录或确认提示请停止。输入 `:exit` 结束。

## 在连接之前看会发出哪些查询

`jncli translate` 在本机解析 `-c`，不需要主机或工程文件。`--target` 表示实际目标。下面每行都可独立运行。

```text
jncli translate --target huawei -c "sh ver" -c "sh ip int br | inc down"
jncli translate --target cisco -c "dis ip int br" -c "dis ip rou 192.0.2.30"
jncli translate --target ensp -c "sh ip int Vlan1 br" -c "dis ip int br"
jncli translate --target huawei -c "en" -c "sh run int Gi0/0/7" --json
```

最后一行的设备查询为 `display version` 和 `display current-configuration`。程序先读完整配置，再在本地选择端口。没有完整配置读取权限时请跳过这类操作。`en` 只改变本地语法视图。查询序列假设每一步都成功，离线翻译无法确定权限、端口是否存在或具体机型是否支持。

## 常用查询

| 操作 | 用 Cisco 命令查华为 | 用华为命令查 Cisco |
| --- | --- | --- |
| 查看版本 | `sh ver` | `dis ver` |
| IP 接口摘要 | `sh ip int br` | `dis ip int br` |
| 匹配文字 down | `sh ip int br \| inc down` | `dis ip int br \| inc down` |
| 单接口 IP 状态 | `sh ip int Vlan10 br` | `dis ip int Vlanif10` |
| 某个端口链路状态 | `sh int Gi0/0/7` | `dis int GE0/7` |
| VLAN 成员 | `sh vlan id 10` | `dis vlan 10` |
| 匹配目的 IPv4 的路由 | `sh ip ro 192.0.2.30` | `dis ip rou 192.0.2.30` |
| 链路摘要 | 先 `en`，再 `sh int stat` | `dis int br` |
| VLAN 摘要 | 先 `en`，再 `sh vl br` | `dis vl br` |
| 端口配置 | 先 `en`，再 `sh run int Gi0/0/7` | `dis cur int GE0/7` |

前四行可用于 eNSP，其余为 SSH 操作。使用目标设备实际的槽位和接口编号。缩写可对应类型，程序不会推测编号。华为摘要的 `up(s)` 保留标记，Cisco 回显未提供掩码时保留未知。更完整的限制见[兼容矩阵](compatibility.md)。

## 排查变化

1. 查 IP 接口摘要，然后输入 `:stats` 查看最近整表的物理与协议计数。物理 down 包括管理关闭。
2. 输入 `:changes pin` 固定当前整表。需要检查时再次查询摘要，可以只筛出 down 或只显示一个接口。
3. 输入 `:changes` 对比完整记录。`:changes unpin` 恢复最近两次对比。`:changes clear` 清空对比和统计依据。

这些冒号命令只使用内存中的记录。SSH 的 `:raw` 可能包含筛选之前的数据，注意保护终端输出。

## 批量巡检

下列主机和账号是示例。请替换为有权限访问的目标。

```text
jncli connect vrp.example.net -u operator --target huawei -c "sh ip int br" --stats-only
jncli connect ios.example.net -u operator --target cisco -c "dis ip int br | inc down" --stats-only
```

检查退出码为 0 且 `ok=true`。`total` 是完整表行数，`selected` 是筛选命中数，其余计数仅针对选中行。文字 down 也可能出现在协议列。只关心物理 down 数量时对整表读取 `physical.down`。需要设备、端口和地址时改用 `--json`。有独立核对清单时使用 `--verify-only --expect-file <清单路径>`，它核对筛选之前的整表。

## 在 SSH 会话中预览 Access 口变更

先查 IP 摘要。Cisco 输入 `en`、`conf t`、`int Gi0/0/7`，华为输入 `sys`、`int GE0/7`。在本地接口视图输入 `:interface config`，确认明确记录了 Access 模式与管理状态。

- 管理启停可预览 `shutdown`，或使用 `no shutdown`、`undo shutdown` 预览启用。
- 更换 Access VLAN 前还需立即读取未筛选的 VLAN 摘要。Cisco 输入 `do sh vl br` 再输入 `switchport access vlan 40`，华为输入 `dis vl br` 再输入 `port default vlan 40`。

预览仅限满足[核验条件](../README.md#预览当前-access-口的-vlan-调整)的接口。输入 `:plan` 或 `:diff` 查看候选变化。缺少依据会拒绝。没有写入、保存或回滚设备配置的步骤。
