# 用独立清单核对只读回显

只检查文本能否解析时，一份少了最后一行的接口摘要也可能通过。`jncli replay --expect-file` 会把每个解析结果和实验人员独立确认的记录比对。以下示例全部使用合成数据。

## 离线检查 eNSP 工程

先确认手头的工程是否符合实验计划。将 `lab.topo` 换成本机保存的工程文件路径。只在本机运行，不要把工程上传到仓库。

```sh
jncli ensp-topology "lab.topo"
jncli ensp-topology "lab.topo" --json
jncli ensp-topology "lab.topo" --lang en
```

终端按工程中的设备顺序列出型号、已连端口数及声明端口总数。例如 `S3700  2 / 6` 表示工程为该节点声明了 6 个端口，其中 2 个有线连接已记录。未列入型号表的节点统一显示为 `other`。输出不包含设备名称、原始 ID、MAC、地址、路径、配置或连接对端。

| 核对内容 | 规则 |
| --- | --- |
| 输入 | 单个本机普通文件，最多 2 MiB、32,768 个 XML 元素。支持 UTF-8（可带 BOM）、声明为 GBK 或 GB18030 的中文文本。对于旧式 `UNICODE` 声明，先试 UTF-8，失败后试 GB18030。请勿据此推断支持任意 Unicode 编码 |
| 节点 | `topo` 下各有一个 `devices` 和 `lines`，允许可选的 `shapes` 和 `txttips`。至少有一个 `dev`。节点标识须唯一，型号须非空。`ports` 累加各槽位 `interface` 的 `count`，空槽不增加端口 |
| 连线 | `links` 逐对统计 `line` 里的 `interfacePair`。同一组可以有多对。每端的索引从 0 开始，必须小于该节点声明的端口数，同一端口只能出现一次。数字字段只接受一至九位十进制 ASCII 数字 |
| 结果 | 退出码 0 仅表示上述结构检查通过。JSON 中 `nodes` 按文件顺序编号，`linked_ports` 为已连端口数，`cloud_nodes` 为识别出的 Cloud 数量。`device_checked` 和 `isolation_verified` 始终为 `false` |
| 错误 | 退出码 1 时，`E1005` 表示文件、读取大小或解码问题，`E1003` 表示声明、格式或连接结构不符合这些规则，`E9000` 表示内部错误。按 `reason` 及可用的 `node`、`link_group`、`pair` 查找问题，位置从 1 开始。检查失败不返回部分清单 |

**下一步先确认隔离条件。** 有 Cloud 节点时，请逐一核实其绑定。即使没有 Cloud，也要独立核实实际运行环境。工具不读取虚拟机镜像或其他引用文件，不启动 eNSP。它无法判断无线关联、设备是否已开机、端口是否为 UP，或哪些接口配有 IP 地址。不要按连线数量填写 `huawei-expect.json`。需要验收设备回显时，继续使用下文的控制台核对流程。

## 华为 eNSP 只读核对

### 从菜单选择文件夹

1. 双击单版 ZIP 解压目录的 `JuiceNetCLI.cmd`，或在终端运行 `jncli start`。选择 **15**。
2. 普通摘要选 **1**，分页摘要选 **2**。两种模式分别读取 `huawei-brief.txt` 和 `huawei-paged.txt`。选中的文件缺失时会停止，不会改用另一份文件。
3. 输入存放两份脱敏文本和独立清单的本机文件夹路径。可直接粘贴资源管理器复制的带双引号路径。请使用本机磁盘上的文件夹，避免网络映射和指向外部位置的链接。菜单不展开环境变量，不接受 UNC 路径和网址，不执行目录中的脚本。
4. 核对接口数、页数、计数行和清单结果。交互时，在摘要类型或目录提示处直接按回车可取消。取消后不会读取当前目录，也不会显示通过。

想先看合成样例时，从单版 ZIP 启动菜单后依次输入下面四行。用全版本合集的 `Versions.cmd` 或独立安装的 wheel 时，请把第三行换成已解压样本目录的完整路径。

```text
15
1
examples/vrp-console
0
```

文件重定向或管道输入时必须写出摘要类型和目录。缺少任一行、类型无效、目录为空或引号不成对时，程序报告 E1003 和输入行号，返回 1。读取或比对失败也会返回 1。需要 JSON 报告时使用下方的命令行入口。

### 用命令查询已核对的记录

`jncli ensp-query 目录 "命令"` 接受下表中的完整命令。请加引号，允许大小写变化及多个空格或制表符。命令只能有一行，最多 1024 个 ASCII 字符。输入先由用户视图语法解析成查询意图，再按华为驱动映射。程序读取保存的查询回显，不向设备发送命令。

| 输入 | 要核对的华为查询 | 本机显示字段值时的结果 |
| --- | --- | --- |
| `show version` 或 `display version` | `display version` | 华为型号和 VRP 版本。清单另有 `vrp_software_version` 时再列出已核对的软件数字 |
| `show ip interface brief` | `display ip interface brief` | 使用 IP-Address 和 Status 标题，省略掩码，保留 VRP 状态标记和原有 VPN 列 |
| `display ip interface brief` | `display ip interface brief` | 保留 IP Address/Mask、Physical、Protocol 和原有 VPN 列 |

```sh
jncli ensp-query examples/vrp-console "show ip interface brief"
jncli ensp-query examples/vrp-console "display ip interface brief" --show-values --lang en
jncli ensp-query examples/vrp-version-pages "show version" --json
```

每条命令都核对完整的版本回显、IP 摘要和独立清单。摘要有分页时，即使查询版本，也要加 `--paged-brief`。版本分页仍由清单中的 `version_page_lines` 指定。保留回显中的接口顺序，不会按清单重新排列。任一环节失败时，没有可显示的字段值。采集时间、设备来源和当前状态需要另行确认。

- 默认只看摘要。接口查询按解析出的记录计算 Physical 和 Protocol 的 UP/DOWN 数，保留 `^down`、`!down`、`*down` 和 `up(s)` 等原标记。没有原始统计行时会注明计数来自接口记录。
- `--json` 使用 `ensp-check` 的报告，加上 `input_syntax`、`query`、`command` 和 `mapped_command`。成功的接口查询还有 `status_counts`。只有 `status_counts_checked` 为真才表示核对过四项原始计数。命令无效时在读文件前返回 `query` 阶段的 E1003，其他失败沿用核对阶段和位置。
- `--show-values` 与 `--json` 互斥。只在可信的本机窗口和脱敏记录上显示字段值。不要重定向到共享日志。字段包含不适合直接打印的字符或非 ASCII 内容时，停止显示整张表。用默认摘要核对这些记录。

### 从命令行指定目录

已有两份带用户视图提示符的脱敏回显和独立清单时，直接指定目录。下面三条命令都使用仓库中的合成样本。

```sh
jncli ensp-check examples/vrp-console
jncli ensp-check examples/vrp-console --lang en
jncli ensp-check examples/vrp-console --json
```

Windows 解压版也可以从项目根目录直接运行，无需安装依赖。

```powershell
Push-Location -LiteralPath .\src
try {
    py -3 -B -S -m juicenetcli ensp-check ..\examples\vrp-console
} finally {
    Pop-Location
}
```

核对自己的样本时，每台设备、每次采集使用单独的目录。例如 `jncli ensp-check captures/eNSP`。只读取以下三个文件，每份最多 2 MiB。不要用同一个解析器生成独立清单。

1. `huawei-version.txt` 保存从 `display version` 命令行到结束提示符的脱敏文本。实际分页时保留全部分页行，并按[版本分页说明](#版本回显有多页时)补充清单。
2. `huawei-brief.txt` 保存从 `display ip interface brief` 命令行到结束提示符的脱敏文本。若分为多页，改用 `huawei-paged.txt`，并在命令末尾添加 `--paged-brief`。程序不会自动切换两种文件。
3. `huawei-expect.json` 填写[独立核实的记录](#准备独立清单)，省略 `config`。配置片段不在这一项检查范围内。

该命令启用下文的提示符和差异位置检查。文件不可读或超限时报告 E1005，清单结构错误时报告 E1003，提示符或数据行异常时报告 E4002，解析完成但与清单不同则报告 E6001。缺少清单不会退回仅解析模式。只有正文或暂时没有清单时，请用普通 `replay` 辅助排查。

成功返回 0，仅表示本次文件核对通过。失败返回 1，参数错误返回 2。请将报告与本次实验记录一同保存在本地。相同的设备名可能出现在不同节点，程序不能证明文件来源、真实设备兼容性或转发效果。

## 华为控制台回显

在已获准使用的 eNSP 隔离实验里，先确认节点和用户视图。保持设备状态不变，分别执行下面两次查询。每次从带尖括号的命令行复制到再次出现的独立提示符，保留原有空行、列间距、图例、统计和分页。只保存必要的脱敏文本。

| 本地文件 | 首行示例 | 最后一个非空行 |
| --- | --- | --- |
| [huawei-version.txt](../examples/vrp-console/huawei-version.txt) | `<EXAMPLE-SW>display version` | `<EXAMPLE-SW>` |
| [huawei-brief.txt](../examples/vrp-console/huawei-brief.txt) | `<EXAMPLE-SW>display ip interface brief` | `<EXAMPLE-SW>` |

将两份文件中的相同设备名一致地替换成同一个实验代号，不同设备用不同代号。代号为 1 至 64 个 ASCII 字符，首字符为字母或数字，其余还可用点、连字符和下划线。移除序列号等真实标识。每份文件最大 2 MiB，使用 UTF-8。不要提交原始回显或完整配置。

先在源码根目录核对[合成清单](../examples/vrp-console/huawei-expect.json)和示例，再替换成独立采集的文件路径。

```sh
jncli replay --vendor huawei --vrp-console --version-file examples/vrp-console/huawei-version.txt --brief-file examples/vrp-console/huawei-brief.txt --expect-file examples/vrp-console/huawei-expect.json
```

- 首行必须包含完整查询命令，可有空格和制表符。命令大小写不影响识别。四处提示符按原样区分大小写，缺失、混用或多出提示符都会失败。系统视图、命令缩写和管道过滤不在此模式的检查范围内。
- 摘要必须包含正确的表头。只支持可识别的图例和统计前言。若摘要有多页，请保留分页提示并同时使用 `--paged-brief` 和独立清单。版本分页另由 `version_page_lines` 指定。不要删除异常行来通过检查。
- 两份文件的提示符匹配后，JSON 中出现 `console_prompts_matched: true`。即使匹配，后续解析或清单比对仍可能失败。检查整份报告的 `ok` 和退出码。不同节点可能使用相同的默认提示符，不能靠它证明设备身份。
- 报告中的 `line` 和 `rejected_lines` 仍按各自原始文件计数，包括开头的空行和命令行。缺少结束提示符时，行号指向最后一个非空行之后应出现提示符的位置。
- 该选项只用于 `--vendor huawei`，不能同时使用 `--config-file`。只有输出正文时，使用普通 `replay`。工具不会启动 eNSP、回答分页或向设备发命令。

### 分别核对两个版本号

[合成示例](../examples/vrp-version-pages/huawei-version.txt)中的 `VRP (R) software, Version 5.120 (AR2200 V200R003C00)` 包含两种信息。仅提供 `os_version` 时，程序优先核对产品版本 `VRP V200R003C00`。如果软件数字也要纳入验收，在[独立清单](../examples/vrp-version-pages/huawei-expect.json)根对象中另写 `"vrp_software_version": "5.120"`。请从可信的独立记录核实，保留每一位。`"5.12"` 与 `"5.120"` 不同，JSON 数字会丢失末尾的零。

菜单 15、`ensp-check` 和使用 `--expect-file` 的 `replay --vrp-console` 都支持这项检查。单页可以只添加该字段，分页时仍需 `version_page_lines`。检查只识别一条 `VRP (R) software, Version` 开头的软件行，数字后可以带一组圆括号内的产品说明。不会从 BootROM、板卡或机箱行提取数字。请保留原始文本，格式不受支持时记录限制。

在 `jncli ensp-check examples/vrp-version-pages --json` 的结果中，`vrp_software_version_checked` 为 `true` 表示软件数字一致。还需核对整体 `ok`，型号、产品版本和接口可能另有差异。可以在示例的临时副本中只改清单的 `"5.120"` 为 `"5.12"`，应在第 1 页第 3 行报告 `vrp_software_version_mismatch`，此时还没有读取接口摘要。


### 版本回显有多页时

先从原控制台独立记下每一屏的**非空正文行数**，按出现顺序填写清单。只数 `display version` 的输出，不计命令行、首尾提示符、空白行或独立的 `---- More ----` 分页提示。保留这些行的原位置。原始行号包含这些行。若终端折行或复制过程使行数无法复核，保留样本并记录限制。

例如[合成版本文件](../examples/vrp-version-pages/huawei-version.txt)的第 2–4 行是首屏正文，第 5 行是分页提示，第 6–7 行是第二屏正文。在[清单](../examples/vrp-version-pages/huawei-expect.json)的根对象中填写 `"version_page_lines": [3, 2]`。文件名仍为 `huawei-version.txt`。单页版本省略这个字段。

```sh
jncli ensp-check examples/vrp-version-pages
jncli ensp-check examples/vrp-version-pages --json
```

应看到 2 个接口、1 页摘要和 2 页版本。JSON 中 `version_pages` 为 2，`version_page_lines_checked` 为 `true`。`pages` 仍只用于分页的接口摘要。两份输出都分页时，保留 `version_page_lines`，另用 `huawei-paged.txt` 和 `--paged-brief`。菜单 15 的 1、2 也只区分摘要。若单独使用 `replay`，必须同时指定 `--vendor huawei`、`--vrp-console` 和 `--expect-file`。

| 现象 | 复核方法 |
| --- | --- |
| 清单格式错误 | `version_page_lines` 至少有两项，每项都是正整数。禁止小数、布尔值或以字符串填写的数字。E1003 在读取版本文件前停止 |
| 分页无效 | 保留完整的 VRP 软件标识开头和独立的分页行。无分页行、空页、整页重复、正文被遮盖、独立的省略号或提示符异常会停止检查。未填清单字段时仍拒绝分页 |
| 页数或行数不符 | `stage` 为 `version`，返回 E6001。`failed_page` 从 1 开始。行数不符时 `line` 指向该页首条正文，不能据此判定丢失的具体行。多出分页时检查首条多出的分隔行，少了分隔时从最后一页开始核对 |

程序逐页核对结构，另用全部页识别机箱型号和软件版本。页面计数无法发现所有等长替换、顺序变化或伪造的来源。仍须核实采集记录，不要据解析结果重填期望值。参考[华为版本输出示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_s/cn/content/s/21_edesk_Fan_Failure/edesk_Fan_Failure_edesk002.html)和[华为命令行分页示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_s/cn/content/s/48_edesk_snmp_fail_to_report/edesk_snmp_fail_to_report_edesk004.html)。随包文件为合成数据。

## 一条命令核对四份摘要

```sh
jncli replay-suite examples/replay
jncli replay-suite examples/replay --json
```

命令只读取指定目录里的 10 个固定文件。准备自己的样本时请新建目录，使用 UTF-8，先在本地脱敏，不要将真实回显提交到仓库。

| 样本 | Cisco IOS | Huawei VRP |
| --- | --- | --- |
| 版本 | `cisco-version.txt` | `huawei-version.txt` |
| 普通摘要 | `cisco-brief.txt` | `huawei-brief.txt` |
| 分页摘要 | `cisco-paged.txt` | `huawei-paged.txt` |
| 配置片段 | `cisco-config.txt` | `huawei-config.txt` |
| 独立清单 | `cisco-expect.json` | `huawei-expect.json` |

每个厂商的两种摘要须来自相同的设备状态，并共用一份独立确认的清单、版本回显和配置片段。每个文件最多 2 MiB。清单必须包含配置投影，解析失败时不会退回宽松检查。某项失败后仍会继续其他项。只检查单台设备或没有分页样本时，使用下文的 `replay` 命令。

全部通过返回 0。任一项失败返回 1，先查看该项的阶段、错误编号和行号。JSON 字段 `cases` 按 Cisco 普通、Cisco 分页、华为普通、华为分页排列，`comparison` 记录差异字段及序号。报告不含路径、地址、配置原文或设备名。内置示例是合成数据，检查程序不会验证采集来源，也不会独立认证硬件。

## 哪些接口摘要需要重新采集

### 华为摘要中的状态计数

复制 `display ip interface brief` 时保留表头前的统计行。部分 VRP 版本会分别给出 Physical 和 Protocol 列中 UP、DOWN 的数量。程序按[华为 AR 示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_ar/cn/content/ar/27_edesk_gre_tunnel_cannot_configuration/edesk_gre_tunnel_cannot_configuration_edesk004.html)的英文格式识别。下面是合成片段。

```text
The number of interface that is UP in Physical is 2
The number of interface that is DOWN in Physical is 0
The number of interface that is UP in Protocol is 1
The number of interface that is DOWN in Protocol is 1

Interface    IP Address/Mask    Physical   Protocol
NULL0        unassigned         up         up(s)
GE0/0/2      unassigned         up         down
```

上例有两个物理状态为 UP 的接口，协议状态为 UP 的只有一个。统计时 `up(s)` 归入 UP，`*down` 归入 DOWN。清单比对仍检查标记原文。表头和四项统计均可识别、各项数量一致时，JSON 包含 `status_counts_checked: true`。无统计行时省略该字段。

[华为 IP 接口摘要示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_security/en/content/security/29_edesk_net_server_access_intarnet_server_failed_V5R1/edesk_net_server_access_intarnet_server_failed_edesk007.html)还列出了 `^down`（备用）和 `!down`（FIB 过载）的图例。程序在华为 Physical 列接受这两个完整标记，按 DOWN 核对数量。假设回显是 `^down`，清单里写的却是 `down` 或 `!down`，数量可以一致，字段核对仍会返回 E6001 并指出 `physical`。请保留原有大小写和前缀。这两种前缀不能加在 UP 前，也不能用在 Protocol 列。

如果只复制了上例的第一条接口，`interfaces` 为 1、`skipped` 为 0，但报告会在 `brief` 阶段以 E4002 停止。此时 `reason` 为 `status_count_mismatch`，`line` 指向第一个不符的统计行。统计缺项、重复、数值无效分别对应 `incomplete_status_counts`、`duplicate_status_count`、`invalid_status_count`。先处理表内存在的残行，再检查统计。请重新采集并核对范围，保留原始异常。

一条接口记录被另一条同状态的记录替换时，四项计数可能仍然一致。请继续提供独立的 `--expect-file`。只读 SSH 查询遇到统计问题时，交互模式显示可解析的行并标记清单 UNKNOWN，脚本模式返回错误。

### 表头和数据行

复制时如果丢失了第一列的 `Interface`，例如首行只剩 `IP Address/Mask Protocol Physical VPN`，程序会拒绝这张表及其后续数据。请重新采集含完整表头的输出。完全没有表头的片段无法证明列的原始顺序，只适合在已知列顺序时辅助排查。

表头里的两个状态字段都可能出现 `up` 或 `down`。如果把它们的列顺序颠倒，单看数据行无法发现。检查器会核对 IOS 和 VRP 各自的表头。遇到无法识别的表头时，该行和后续无法可靠定位的记录都在拒绝范围内。不要通过删除异常表头让样本通过。

表头或第一条完整记录之前允许有说明文字。像 `GE0/0/`、`Gi0/` 这样以分隔符结尾的接口残片仍会报告 E4002，无论出现在第一条完整记录之前还是之后。只读会话会标记清单不完整，保留可核对的有效行。

首列接口名缺失、仅剩地址和状态的记录也算残行。例如 `unassigned *down down --` 出现在表头前时，报告会指出该行，仍会统计后面的有效记录。

无表头的 VRP 片段以首条有效记录推断是否包含 VPN 列，后面的记录需要保持一致。表格开始后，无法识别的非空行也会报告 E4002。请核对 `rejected_lines` 中的原始行号，确认采集是否中断或混入了其他命令输出。普通摘要中重复表头也会导致拒绝，保存分页时应保留真实分页标记并使用下面的检查方式。

## 核对保存的多页摘要

把同一次查询的各页按原顺序保存在一个脱敏的 UTF-8 文件中，保留分页提示。每个文件最多 2 MiB。以下命令在项目根目录运行，不连接设备。

```sh
jncli replay --vendor cisco --paged-brief --version-file examples/replay/cisco-version.txt --brief-file examples/replay/cisco-paged.txt --config-file examples/replay/cisco-config.txt --expect-file examples/replay/cisco-expect.json
jncli replay --vendor huawei --paged-brief --version-file examples/replay/huawei-version.txt --brief-file examples/replay/huawei-paged.txt --config-file examples/replay/huawei-config.txt --expect-file examples/replay/huawei-expect.json
```

两条命令都应返回 0，报告中的 `pages` 和 `interfaces` 均为 2。Cisco 样本的第 2 页直接接着列接口，华为样本重复了表头。

读取分页摘要后，`pages` 表示实际识别的分隔符数量加一，包含空页。失败时若能定位，`failed_page` 给出首个异常页的编号，`line` 或 `rejected_lines` 给出原始行号，均从 1 开始。若最后一页只剩分隔符，行号会指向分隔符之后应有的第一行。

- 第一页必须有对应厂商的表头。华为表头前可保留已识别的状态图例和四项统计，统计按所有页合并核对。后续页可以省略表头，若重复表头，列名和顺序必须相同。每页至少有一个接口，跨页也不能重复。
- 分隔符须独占一行，例如 `--More--`、`---- More ----` 或 `---- More ( Press 'Q' to break ) ----`。允许颜色标记。最后一行仍停在翻页提示，说明没有收齐，程序会拒绝这份摘要。
- 多页模式必须提供独立的 `--expect-file`。整页连同分隔符一起丢失时，余下的行可能都合法。只有对照独立记录，才能发现少了哪些接口。`pages` 统计收到的页数，不代表设备原本的总页数。
- 选项只用于本地 IP 接口摘要。版本和配置片段仍需完整提供。普通回放和 SSH 查询遇到分页时会停止，也不会发送按键继续翻页。

例如，在华为样本的**副本**里删掉最后一条接口记录，保留第二页表头。使用副本再次检查，预期在 `brief` 阶段收到 E4002 和 `empty_page`。若整份摘要只有一页，请先确认内容完整，再省略 `--paged-brief` 并保留独立清单。

## 试一次缺失接口的检查

在项目根目录运行下列 PowerShell 命令。它把华为样本的前两行写入临时文件，保留表头和一个合法接口，不改动原文件。

```powershell
$brief = New-TemporaryFile
try {
    Get-Content examples/replay/huawei-brief.txt -TotalCount 2 | Set-Content -Encoding utf8 -LiteralPath $brief.FullName
    jncli replay --vendor huawei --version-file examples/replay/huawei-version.txt --brief-file $brief.FullName --config-file examples/replay/huawei-config.txt --expect-file examples/replay/huawei-expect.json
    $LASTEXITCODE
} finally {
    Remove-Item -LiteralPath $brief.FullName
}
```

预期退出码为 1。`stage` 是 `compare`，错误码为 E6001。`interfaces` 为 1，`skipped` 为 0。`comparison.missing` 为 1，`differences` 中的 `expected_index` 为 2，说明清单中第二个接口没有出现。改回原摘要后应返回 0。省略清单时，单独这条有效接口记录也能通过解析。

## 准备独立清单

同一份清单或同一张回显表里，端口别名不能占两行。`Gi`、`Gig`、`GE`、`GigabitEthernet` 归为一组，`Lo` 和 `Loopback` 一组，`Vlan` 和 `Vlanif` 一组。只在完整编号一致时判冲突，包括分页前后。`GE0/1`、`GE0/0/1`、`GE0/1.1` 和 `10GE0/1` 互不代替。对照两份记录时请保留原拼写，大小写差异可忽略。

华为交换机的软件标识可能只写产品系列。请从机箱运行时间行独立确认具体型号，保留后缀。例如 `Quidway S5700-28C-HI Routing Switch` 对应的 `model` 为 `S5700-28C-HI`。只提供软件行、板卡或启动版本信息时，程序不会推测机箱型号。若有两个不同的机箱型号，回放会在 `version` 阶段报告 E3003。

参考 [IOS 样本](../examples/replay/cisco-expect.json) 和 [VRP 样本](../examples/replay/huawei-expect.json)。从实验人员确认的设备资料和接口记录编制清单，避免用同一个解析器从待测回显自动生成期望值。先划定本次 IP 摘要应覆盖的接口。另行记录不在该命令范围内的二层端口。回显与清单采用相同的脱敏映射，保留名称区分、掩码和状态标记。

| JSON 字段 | 填写规则 |
| --- | --- |
| `schema_version` | 整数 1。拒绝其他版本、重复键及未定义的字段 |
| `vendor` | `cisco` 或 `huawei`，与命令行一致 |
| `model`、`os_version` | 精确匹配。示例有 `C9200L`、`IOS XE 17.9.1` 和 `VRP Version 5.0`。VRP 软件行有明确产品版本号时优先采用 `VRP V200R019C10SPC500` 这类形式 |
| `vrp_software_version` | 可选，仅用于华为控制台。原样填写含至少两段 ASCII 数字的点分字符串，详见[分别核对两个版本号](#分别核对两个版本号) |
| `version_page_lines` | 仅在华为控制台版本输出分页时添加。每页独立确认的非空正文行数，按页组成正整数数组。详见[版本分页说明](#版本回显有多页时) |
| `interfaces` | 非空数组。每项必须包含 `name`、`address`、`physical`、`protocol`、`vpn`。名称不区分大小写且不得重复，接口顺序不影响匹配。其余字段按解析后的文本逐一核对，不展开别名、不补推掩码 |
| `vpn` | 回显没有该列时填 JSON 的 `null`。有列时按原值填写，`"--"` 与 `null` 有区别。Cisco 样本填 `null` |
| `config` | 仅在同时提供 `--config-file` 时必填，其他情况下省略。写成去掉行首尾空白的字符串数组，按白名单投影中的顺序排列。须含唯一的 `hostname` 或 `sysname` |

接口段需要保留完整的 `interface` 声明。独立一行的 `!`、`#` 或退出命令会关闭这段配置。若下一个端口声明丢失，随后出现的地址、启停和 VLAN 等子命令会触发 `missing_interface`。请从原始采集核对缺失的上下文，不要直接删掉分隔行。普通空行和 `! comment` 不会关闭接口段。

配置投影仅保留设备名、接口、部分 VLAN、端口模式、Trunk、启停和地址等字段。横幅、描述和凭据不在比较范围内。即使投影逐行相同，也不能证明完整配置相同。不要提供完整生产配置。

命令截断在 `switchport trunk allowed`、`port trunk allow-pass` 或 `port default` 等位置时，检查会报告 `invalid_config_line` 和行号。请重新核对采集内容，避免漏掉接口的 VLAN 设置。

受检命令缺少参数、VLAN 越界、地址或掩码不合法、Trunk 范围反向时，配置检查会以 E4002 停止。`invalid_config_line` 和 `line` 可用于定位问题。受检命令规范化后最多 1024 个字符。无法解析的扩展语法也可能被拒绝，例如动态获取地址的 `ip address dhcp`。请保留原始脱敏样本，记录未覆盖的语法，不要直接删掉错误行。参照清单中存在同样的问题时返回 E1003。

投影把字段之间连续的空格或制表符合并为一个空格。JSON 参照可使用连续空格，仍只接受可打印字符。若 `interface`、`hostname` 或 `sysname` 声明残缺、格式无法识别或在脱敏时被遮盖，会以 E4002 停止，避免把后续子命令误归到前一个接口。重复设备名仍按 E3003 处理。

## 定位清单填写错误

`ensp-check` 会自动解释独立清单中的首个错误。使用 `replay` 或 `replay-suite` 时加 `--explain` 可查看相同信息。清单无效时在 `expect` 阶段以 E1003 停止，尚未读取该项的版本或接口摘要。修正后请再次运行，并按独立记录核实内容。

例如，先把[华为合成样本](../examples/vrp-console)复制到一个临时目录。如果清单第二个接口漏填了 `vpn`，人类可读的报告会显示“接口第 2 项 · 缺少字段 vpn”。JSON 报告的 `reference_error` 对象如下。

```json
{"reason": "missing_field", "section": "interfaces", "index": 2, "field": "vpn"}
```

| 诊断 | 核对位置 |
| --- | --- |
| `invalid_json` | 可定位时，`line` 和 `column` 指向 JSON 解析器发现问题处。按字符计列，CR、LF 和 CRLF 均计一次换行。缺逗号等错误也可能在上一行 |
| `invalid_object`、`missing_field`、`unexpected_field`、`invalid_field` | 检查根对象或 `interfaces` 数组中指定项的结构和字段。只显示规范中定义的字段名。若有多个问题，优先列出缺失字段 |
| `duplicate_interface` | 名称不区分大小写。`index` 指向重复项，`first_index` 指向第一次出现的位置 |
| `invalid_config_item` | `section` 为 `config`，`index` 指向配置清单的数组项。仅适用于带配置的普通回放或批量回放 |
| `duplicate_key` | JSON 对象中有重复键。为了保留隐私，报告省略键名。无法可靠定位时也不提供行列或序号 |

行号、列号和序号都从 1 开始。数组序号只表示在清单中的位置。E1005 表示文件读取失败，E6001 表示清单有效但和回显有差异，这两种情况均不包含 `reference_error`。

## 定位差异所在的原始行

单台回放提供 `--expect-file` 后可以加 `--explain`。批量回放使用 `jncli replay-suite examples/replay --explain`，需要机器可读的报告时再加 `--json`。不加 `--explain` 时沿用原有报告格式。

| 位置字段 | 含义 |
| --- | --- |
| `expected_index` | 独立清单中第几个接口，从 1 开始 |
| `observed_index` | 按回显顺序解析出的第几个接口 |
| `observed_line` | 变化或多出的接口在摘要文件的原始行号，包括命令行、图例、空行、表头和分页提示 |
| `observed_page` | 使用 `--paged-brief` 时该接口所在的页，行号仍按整个文件计数 |
| `observed_config_line` | 配置投影的第一个差异在实际配置片段中的原始行号，包括被过滤掉的横幅和描述所占的行 |

在[控制台合成样本](../examples/vrp-console)的临时副本中，把摘要里的 `192.0.2.10/24` 改为 `192.0.2.10/25`，保留清单。对副本执行前面的华为控制台命令并加 `--explain`。结果应为 E6001，`comparison.differences` 指出清单第 1 项、摘要第 2 个接口的 `address` 有变化，`observed_line` 为 11。报告不显示实际地址。

缺少的接口只标清单序号，缺失的配置尾行只标投影位置。接口差异只展开前 20 项，总数完整保留。原始文件含有导致过滤后总行数变化的多行敏感内容时，位置检查以 E4002 停止。请在本地重新脱敏，保留行界。

## 读取结果

1. `expect` 阶段的 E1003 表示清单结构、内容或比较范围无效。E1005 表示文件不可读、编码错误或超过 2 MiB。清单无效时不会自动退回仅解析模式。
2. `version`、`brief`、`config` 阶段检查回显。`rejected_lines` 记录从 1 开始的原始摘要行号，包含表头和空行的偏移。若回显不可靠，停止检查，不会把解析失败当成接口丢失。
3. `compare` 阶段的 E6001 表示解析已完成，但与清单有差异。`device_fields` 列出不同的设备字段名。`differences` 最多列出 20 个接口，分别用 `expected_index` 和 `observed_index` 指向清单数组和已解析接口序列中的位置，均从 1 开始。总计数不截断。
4. `config_matches` 为 `null` 时未比较配置。`first_config_difference` 指向第一条不同、缺失或多出的投影行，行号从 1 开始。投影行号不等于原始配置行号。

JSON 报告不含设备名、型号值、版本值、接口名、地址、VPN 名、文件路径或原始回显。保存报告时仍应按组织要求管理拓扑计数与差异信息。硬件验收还需完成[授权实验室清单](verification.md)中的独立检查。
