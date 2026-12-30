# 用 Cisco 命令操作本机华为 eNSP 节点

安装 Windows 版 Python 3.11+ 和 JuiceNetCLI 后，准备一个已授权的本机 eNSP 实验。打开可信的工程，启动目标模拟节点，在 eNSP 控制台确认它处于空闲的 `<设备名>` 用户视图。留在该视图，不要让其他终端同时输入命令。请保留原来的网络隔离和访问控制。

## 连接

也可从已完整解压的单版 ZIP 双击 `JuiceNetCLI.cmd`，或在交互终端运行 `jncli`。选择 `E`，依次粘贴本机工程路径和画布中的节点名。路径可以保留一对双引号。填写时输入 `:exit` 返回。进入后可混用 Cisco 和华为查询语法。原先的 `15` 只核对已经保存的文件。

在 PowerShell 输入下列命令。将示例路径和 `Edge7` 换成当前工程路径和画布上的节点名。无需在交换机上启用远程登录，也无需把控制台端口填到命令行。

```powershell
jncli ensp-connect "D:\Lab\Branch.topo" --node Edge7 --syntax cisco
```

出现 `eNSP>` 后直接输入 Cisco 命令。首条有效命令才打开连接。输入 `?` 查看可用查询，输入 `:exit` 仅关闭 JuiceNetCLI 这一侧的连接。

```text
show version
show ip interface brief
:exit
```

也可以一次完成两条查询。程序在连接前先验证全部 `-c` 参数，按顺序执行，第一处错误即停止。不会自动重试。

```powershell
jncli ensp-connect "D:\Lab\Branch.topo" --node Edge7 -c "show version" -c "show ip interface brief"
```

| 操作者输入 | 发到节点 | 终端结果 |
| --- | --- | --- |
| `show version` | `display version` | 华为机箱型号、VRP 系统版本和软件数字 |
| `show ip interface brief` | `display ip interface brief` | Cisco 栏目，保留华为接口名、状态标记和已有 VPN，省略掩码 |

省略 `--syntax` 时，也可以直接输入上表的华为原生命令。`display ip interface brief` 保留掩码。用 `--syntax huawei` 可限定华为语法。不会生成不存在的 IOS 版本或 OK?、Method 字段。首次直接查询接口前，会先用 `display version` 核对机型。重复查询会重新读设备，已有记录和内置模拟器均不参与。

## 常用短命令

| 查询 | Cisco 输入 | 华为输入 | 发给模拟节点 |
| --- | --- | --- | --- |
| 版本 | `sh ver` | `dis ver` | `display version` |
| IP 接口摘要 | `sh ip int br` | `dis ip int br` | `display ip interface brief` |

交互输入、标准输入和 `-c` 都接受上述写法。程序会显示完整命令。输入 `?` 可查看当前语法的例子。每个词都从头缩写，最短分别为 `sh` 或 `dis`、`ve`、`ip`、`int`、`b`。例如 `show ip int b` 可用，`sh v`、`dis v` 和 `sh ip int` 会被拒绝。允许大小写与空格、制表符变化。离线 `ensp-query` 和保存的控制台记录仍需使用完整命令。

## 在控制台补全命令

在 `eNSP>` 后面输入。下表中的按键应实际按下。

| 操作 | 结果 |
| --- | --- |
| 输入 `sh ip int ?` 后回车 | 只提示 `brief`，不会提交这一行 |
| 输入 `s` 按 Tab，再输入 `v` 按 Tab | 补成 `show version`，确认后按回车查询 |
| 输入 `dis ip int br\|i` 按 Tab | 补成 `include`，还需输入筛选词和回车 |
| 上下键 | 找到本次会话已解析的无筛选查询，向下回到当前草稿 |
| 输入 `:exit` 后回车 | 退出控制台 |

`?` 前紧接一个词时提示其完整拼写，留空格时提示下一词。`<cr>` 表示可以提交，`<text>` 表示需要筛选词。`--syntax` 会限制可选命令。按 Tab 有多个匹配时只显示候选。

Tab 和方向键需要 Windows 标准输入、输出都连到控制台。历史只记住本次会话里至多四条不同的无筛选完整命令。不要在这里输入凭据。`-c` 和管道只接收实际查询，输入问号会报错。

## 取回结构化清单

```powershell
jncli ensp-connect "D:\Lab\Branch.topo" --node Edge7 -c "sh ip int br" --json
```

`device` 包含华为型号、VRP 系统版本和独立的软件版本号。`results[0].interfaces` 是第一条命令查到的接口数组。输出包含设备实际地址等信息。程序在整批查询成功后才输出清单，字段和退出码见 [JSON 用法](../README.md#给巡检脚本返回-json)。

## 检查是否符合独立记录

只看结论时使用 `--verify-only`，需要实际设备字段时使用 `--json`。两者都在整批查询完成后才报告通过。

```powershell
jncli ensp-connect "D:\Lab\Branch.topo" --node Edge7 -c "sh ip int br | inc down" --verify-only --expect-file .\huawei-expect.json
```

如需 JSON 明细，使用以下命令。

```powershell
jncli ensp-connect "D:\Lab\Branch.topo" --node Edge7 -c "sh ip int br" --json --expect-file .\huawei-expect.json
```

使用与该节点对应的[独立清单](../README.md#实时核对独立清单)。程序先对照型号、系统版本和清单指定的软件数字，再对照每一条接口记录。仍然只发版本和 IP 摘要两条查询。即使加了 `| inc down`，其他接口也要符合记录才能通过。差异报告中的序号按筛选前的完整表计算。

## 按接口名精确查看一条 IP 摘要

假设表中列出了 `Vlanif10`，可用任一写法。

```text
sh ip int Vlan10 br
dis ip int Vlanif 10
```

本机只从 `display ip interface brief` 提取一行。接口名和编号不会发送给节点。显示范围限 IP 摘要，不提供详细 IP 统计。未找到唯一记录会返回 E4002。接口名不会进入方向键历史。查询后用 `:changes` 时仍然比较整张表。

## 比较前后两次查询

在 `eNSP>` 输入第一条查询，需要对比时再输入第二条，最后输入 `:changes`。

```text
sh ip int br
dis ip int br | inc down
:changes
```

默认接受两种语法。若指定 `--syntax`，两次都要使用指定语法。差异按筛选前的记录比较，IP 地址与 VPN 只显示是否改变。`:changes` 与 `:changes clear` 都不会发送设备命令。清除后需重新查两次。这两个本地命令只适用于交互输入。

输入 `:changes pin` 可固定最近一次完整 IP 摘要。此后需要对比时先查一次，再输入 `:changes`，不必每次重新固定。`:changes unpin` 恢复相邻两次的比较。`:changes clear` 一并清除固定基准。以上命令均在本地处理，只在交互输入时可用。

批量查询只需知道有多少个接口处于各状态时，运行 `jncli ensp-connect "D:\Lab\Branch.topo" --node Edge7 -c "sh ip int br" --stats-only`。程序输出一行 JSON，`results[0].physical.down` 包括管理关闭的接口，`admin_down` 单独列出其中的管理关闭数量。只在 `ok=true` 时读取这些数字。详见[只取接口计数](../README.md#只取接口计数)。

交互中可输入 `:stats` 显示最近一次 IP 接口摘要的整表统计。它使用筛选前的记录，无需连接或刷新。要看最新状态，请重新执行一次 `sh ip int br` 或 `dis ip int br`。`:changes clear` 同时清除统计依据。

## 在本地筛选接口

查询时会按当前终端宽度排列接口列。显示不下的行按接口逐项列出，长字段不省略。改变窗口大小后再查即可重新排版。

输入 `sh ip int br | inc down` 查看 down 行，或 `dis ip int br | exclude unassigned` 隐藏没有地址的行。只给节点发送原有 IP 接口摘要查询。整张表校验通过后，程序在换行前按整条接口记录做区分大小写的字面查找，保留字段名和选中行数。Cisco 栏目省略掩码，用掩码筛选时请使用华为输入。命令行写法见[筛选说明](../README.md#按接口名或状态筛选)。

标准输入按行处理，命令有误时报告行号并停止。除这一项本地筛选外，不支持其他管道、配置命令、特权操作或任意命令透传。外部真实设备请使用 [OpenSSH 只读入口](../README.md)，操作 Cisco 设备时用 `--target cisco` 即可默认输入华为命令。

## 连接失败时

| 现象 | 应检查的内容 |
| --- | --- |
| E1003 或 E1005 | 本地 `.topo` 文件是否可读、节点名和 `com_port` 是否唯一、工程是否有 Cloud 节点。当前识别 S3700、S5700、AR201、AR1220 和 AR2220 系列。识别型号不保证所有镜像均可用 |
| E2006 | 是否在同一台 Windows 电脑运行对应工程、模拟节点及 eNSP 客户端。程序只连接该节点声明的 IPv4 回环控制台，不打开新端口 |
| E2007 | 在 eNSP 中处理登录或确认，重新检查当前视图。不要在此处输入密码 |
| E2005 或 E3003 | 机箱型号与当前工程不匹配，或无法可靠识别设备和版本。检查节点选择，切勿忽略不一致 |
| E4002 或 E5002 | 检查命令回显、提示符、设备拒绝信息、字符编码、分页及完整表头。控制台入口只接受完整单页 UTF-8 回显。分页时停止，已保存材料另用 [离线核对](replay.md) |

程序在发出设备命令前使用 Windows 的 [TCP 连接表](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-getextendedtcptable) 和 [进程映像路径](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-queryfullprocessimagenamew) 核对监听端和本次连接是否归属同一 eNSP 客户端。只查询本地进程归属，不更改权限。请自行核实工程、授权和网络隔离，详见[安全范围](../SECURITY.md#本机-ensp-实时控制台)。
