# JuiceNetCLI 0.74.0 兼容性矩阵

下表使用双向记法。左列是 Cisco IOS 输入、右列是 Huawei VRP 目标命令，反向阅读时输入和目标交换。单向行另有标记。目标版本仅为 JN-SIM-4 的 IOS-SIM/1 和 VRP-SIM/1。两种原生输入也复用该模型。所有“通过”均指内置模拟器测试，**没有已认证的物理型号、系统版本或真实转发结果**。

| Cisco IOS | Huawei VRP | 统一语义 | 等级 / 风险 | 条件与验证方法 | 模拟 | 实机 | 边界 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| show version | display version | query version | L1 / 读 | 核对设备版本标识 | 通过 | 未测 | SSH 依赖回显格式 |
| show running-config | display current-configuration | query config | L1 / 敏感读 | Cisco 特权视图，核对原生回显 | 通过 | 未测 | SSH 仅保留白名单字段 |
| show running-config interface Gi0/0/1 | display current-configuration interface GE0/0/1 | query config | L1 / 敏感读 | 唯一声明、原始端口编号 | 通过 | 未测 | 全量读后在本地选择接口 |
| :interface config | display this | query config，当前接口 | 部分 / 敏感读 | 必须处于接口视图 | 通过 | 未测 | 只显示已识别字段 |
| :interface status | :interface status | query ports，当前接口 | 部分 / 读 | 必须处于接口视图 | 管理状态通过 | 未测 | 读取完整接口详情后选择状态行 |
| show vlan | display vlan | query vlans | L1 / 读 | 核对端口归属 | 通过 | 未测 | SSH 原生输出 |
| show interfaces | display interface | query ports | L1 / 读 | 核对端口层级及配置 | 通过 | 未测 | 无实时物理链路仿真 |
| show interfaces status | display interface brief | query ports，状态摘录 | 部分 / 读 | Cisco 需本地特权视图 | 管理状态通过 | 未测 | SSH 按可识别状态行筛选 |
| show interfaces Gi0/0/7 | display interface GE0/0/7 | query ports，单一接口 | 部分 / 读 | 按目标设备编号匹配唯一接口 | 管理状态通过 | 未测 | SSH 仅转换已识别的状态行 |
| show ip interface brief | display ip interface brief | query brief | L1 / 读 | 验证接口、地址和状态列 | 通过 | 未测 | 允许华为 VPN 尾列。残缺行触发清单 UNKNOWN，:raw 查看脱敏原文 |
| do show … | display … | 配置视图查询 | L1 / 读 | Cisco 全局、接口、VLAN 视图下复用上面六类查询，保留当前视图 | 通过 | 未测 | 仅 Cisco 输入，不透传 do 后面的命令 |
| show ip route | display ip routing-table | query routes | L1 / 读 | 核对静态路由 | 通过 | 未测 | 不保证路由已安装到转发表 |
| hostname Lab | sysname Lab | device.hostname | L1 / 中 | 全局视图，回读设备名和提示符 | 通过 | 未测 | SSH 仅支持部分预览 |
| vlan 10 | vlan 10 | create vlan | L1 / 中 | 1–4094，回读 VLAN 库 | 通过 | 未测 | 实际可用 ID 受平台限制 |
| vlan 50,60 | vlan batch 50 60 | create vlan set | L2 / 中 | 分别下发 vlan 50 和 vlan 60，逐步回读 | 通过 | 未测 | 批量最多 128 项 |
| no vlan 10 | undo vlan 10 | delete vlan | L1 / 高 | 无端口引用，回读并测试恢复名称 | 通过 | 未测 | 禁止删除 VLAN 1 |
| name Campus | name Campus | vlan.name | L1 / 中 | VLAN 视图，检查重名、回读 | 通过 | 未测 | 仅模型内名称，不映射描述 |
| interface Gi0/1 | interface GE0/0/1 | select interface | L3 / 读 | 必须在各自目标清单中存在 | 通过 | 未测 | 仅双目标离线实验（`preflight`、`compare`）按 JN-SIM-4 编号配对，真实设备不做推断 |
| switchport mode access / trunk | port link-type access / trunk | set mode | L3 / 中 | 二层口，回读模式与默认列表 | 通过 | 未测 | 已配置 Trunk 切回 Access 会拒绝 |
| switchport access vlan 10 | port default vlan 10 | set access_vlan | 模拟 L1 / SSH 预览 L3 | VLAN 已存在且端口是 Access，SSH 需核对配置与成员关系 | 通过 | 未测 | 不创建 VLAN，SSH 无执行确认码 |
| switchport trunk allowed vlan add 40 | port trunk allow-pass vlan 40 | add allowed | L3 / 中 | Trunk，比较完整集合 | 通过 | 未测 | 需核对厂商默认放行集合 |
| switchport trunk allowed vlan remove 20,30 | undo port trunk allow-pass vlan 20 30 | remove allowed | L3 / 高 | Trunk，回读并支持反向补偿 | 通过 | 未测 | 影响业务流量 |
| switchport trunk allowed vlan 10,40 | 先 add 40，后 undo 20 30，具体取决于原列表 | replace allowed | L3 / 高或中 | 单向，原列表 10、20、30，验证精确集合 | 通过 | 未测 | 有移除时高风险，临时扩大集合 |
| switchport trunk allowed vlan except 1-9,11-39,41-4094 | 计算出 10、40 后按目标增删 | replace allowed | L3 / 高或中 | 以 1 至 4094 为全集，依赖新增 VLAN 清单 | 通过 | 未测 | 不等同于删除指定成员 |
| switchport trunk native vlan 10 | port trunk pvid vlan 10 | set native | L3 / 高 | VLAN 已创建且放行，回读 PVID | 通过 | 未测 | 未验证标签策略及对端 |
| description Lab | description Lab | set description | L1 / 中 | 接口视图，回读内容 | 通过 | 未测 | 最多 80 个可打印字符。允许 snmp-server-lab 和完整的 token-lab 标签，拒绝敏感赋值 |
| shutdown / no shutdown | shutdown / undo shutdown | set enabled | 模拟 L1 / SSH 预览 L3 | 模拟器关闭需确认并保护管理口。SSH 需读取当前接口的明确状态 | 通过 | 未测 | 模拟器拒绝关闭静态路由依赖的端口。SSH 不提供执行确认码或回滚 |
| ip address 198.51.100.1 255.255.255.0 | ip address 198.51.100.1 24 | set address | L1 / 中或高 | 三层口，掩码和网段检查 | 通过 | 未测 | 单一主地址，替换或删除高风险。允许 /31 的两个端点和 /32 主机地址，拒绝 255.255.255.255 作为接口地址 |
| ip route 203.0.113.0 255.255.255.0 198.51.100.2 | ip route-static 203.0.113.0 24 198.51.100.2 | create route | L3 / 中 | 下一跳直连，回读前缀与下一跳 | 通过 | 未测 | 不仿真 AD、优先级或 ECMP |
| no ip route 0.0.0.0 0.0.0.0 198.51.100.2 | undo ip route-static 0.0.0.0 0 198.51.100.2 | delete route | L3 / 高 | 核对默认路由新增、删除和回滚 | 通过 | 未测 | 默认路由新增也需确认。模拟器允许默认目的前缀，禁止用 0.0.0.0/8 内的接口地址和下一跳 |
| standby 1 ip 198.51.100.254 | 拒绝，提供接口与 VRRP 条件评估 | HSRP request | L4 / 禁止 | 单向，确认无设备命令 | 拒绝通过 | 未测 | 不生成替代配置，不执行 |
| 不存在的接口 | 不存在的接口 | inventory lookup | L5 / 禁止 | 完整清单确认不存在 | 拒绝通过 | 未测 | 不完整清单返回 UNKNOWN |

## 证据和限制

- `translate` 仅预览只读 `-c` 序列。`--target huawei` 默认 Cisco 输入，`--target cisco` 默认华为输入，`--target ensp` 允许本机控制台的两种输入。不会核验目标、权限、接口或路由实际存在性。

- 交互输入 `:stats` 查看最近一次完整 IP 摘要的统计，在 eNSP 和 SSH 中按筛选前的记录计数。批量输出选中行统计使用 `--stats-only`。

- `--stats-only` 适用于 SSH 和本机 eNSP，至少包含一条 IP 接口摘要。结果为 `mode=stats` 的 JSON。支持整表、单接口和字面筛选，不读取外部清单。

- `:changes pin` 和 `:changes unpin` 支持 SSH、模拟器和交互式 eNSP。固定只影响 `:changes` 比较的起点，不能代替独立清单核对。

- SSH 的 `:help` 只列出对应输入语法和当前视图的示例。断线后保留恢复提示。管理命令和原有模拟器帮助仍可使用。

- SSH Access VLAN 预览仅适用于显式配置了 VLAN 和管理状态的无地址千兆 Access 口。只用成员表列出的信息核对。未实现 Voice VLAN、混合口、业务通断或写入。命令语法参考 [Cisco Catalyst 9300 Access 端口配置](https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9300/software/release/17-8/configuration_guide/vlan/b_178_vlan_9300_cg.pdf#page=39) 和[华为接口配置示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_ar/en/content/ar/29_edesk_user_cannot_ping_gateway/edesk_user_cannot_ping_gateway_edesk004.html)。具体目标设备须独立核对型号、VLAN 范围与端口限制。

- 目的地址查询仅接受一个点分十进制 IPv4 地址。支持 IOS 常见 C、L、S、O、R、B、D 行和 VRP Public 表的常见 Direct、Static、OSPF 等记录。未知协议或列会停止。没有 VRF、IPv6、递归下一跳解析或转发验证。

- `show ip interface <接口> brief` 与 `display ip interface <接口>` 仅显示 IP 摘要。没有详细 IP 统计。不能同时追加管道筛选。SSH 与 eNSP 的命令白名单保持不变。

- `show vlan brief` 和 `display vlan brief` 是本地摘要视图。前者需要 Cisco 特权视图或在配置视图使用 `do`。保留名称和状态的来源，不补充设备没有提供的值。

- SSH 单 VLAN 只识别 IOS 的 `VLAN Name Status Ports` 和 VRP 的 `VID Type Ports`（common）或 `VID Ports`。IOS 名称限单个 ASCII 标识符。特殊 VLAN 标记、非标准列和未知状态会停止查询。

- `:changes` 支持 SSH、模拟器和本机 eNSP 交互控制台。模拟器只比较快照。输入语法和排版不会影响对比。它无法发现两次查询之间已经恢复的短暂变化，也不能证明设备返回了全部端口。

- SSH 只读预览仅面向无地址、无已知 VPN、明确配置 Access 及启停状态的千兆物理端口。IP 摘要须提供一致依据。不支持子接口、Trunk、管理接口或缺失的默认状态。不验证流量与管理可达性。

- `display this` 只支持华为语法的接口视图。SSH 只显示过滤后的单接口字段，未知字段可能省略。两种输入语法都支持 `:interface config` 和 `:interface status`。

- SSH 的端口名补全和虚拟接口视图基于最近的 IP 接口摘要。没有可信表头时不生成跨类型名称，沿用原始名称的精确匹配。未在 IP 表中出现的二层端口无法由此推断。

- IP 接口摘要和参考清单在各自内部拒绝已支持的等价别名。跨表核对仍要求同一接口名称，忽略大小写。不会去掉前导零、变换编号、合并子接口或通过类型猜测速率。

- eNSP 逐键编辑需要 Windows 的标准输入和标准输出均为可交互控制台。压缩包和安装版不需要额外依赖。行尾问号帮助仅用于交互输入。

- `show interfaces status` 与 `display interface brief` 是查看链路状态摘录的入口。仅覆盖已识别的 IOS 和 VRP 接口状态行，不保证端口清单完整，不推断带宽、双工或 VLAN。

- 单接口状态仅接受已覆盖的 IOS 单行和 VRP 连续两行状态头。支持 up、down、administratively down、部分原因标记和可选的 VRP ifindex。未覆盖所有平台和字段。SSH 只经合成回显验证。

- 标准输出为控制台时，IP 接口摘要使用动态列宽。无法读取窗口宽度则沿用固定格式。逐项显示仍保留完整字段，超长单个值由终端自行折行。

- `--verify-only` 支持中英文摘要、命令序号、筛选计数和至多 20 条明细。eNSP 与 SSH 都使用现有版本及 IP 接口摘要读取范围。

- 交互启动菜单支持 Windows 本机 eNSP 和两种只读 SSH 方向，语言可选中英文。SSH 参数与取消流程由替身测试覆盖。没有新增实机或设备写入能力。

- `--expect-file` 要求实时 `--json` 或 `--verify-only` 中至少有一次 IP 接口摘要查询。支持两种输入语法和两种目标厂商。清单按目标设备填写，不含 `config` 或 `version_page_lines`。只支持现有 IPv4 接口摘要字段。

- 华为 SSH 在能识别 `VRP (R) software` 数字时记录 `vrp_software_version`。重连及同会话再次查询版本都要匹配。只有旧格式且带后缀时，在 `os_version` 中核对完整字符串。无独立软件数字时 JSON 字段为 `null`。

- 单接口配置查询按输入语法显示 Access、Trunk、IPv4 和管理启停。`VLAN =` 表示已观察到的替换集合，`∅` 表示显式空集合。PVID 与 Native VLAN 不做无条件等价转换，缺少的值显示为 `?`。

- 在 SSH 和内置模拟器可用 `sh run int`、`dis cur int` 加实际接口名。只匹配明确的类型别名和完整编号，拒绝猜测槽位。只显示已识别的配置字段。无真实 SSH 设备验收，不用于本机 eNSP 控制台和实时 JSON。

- `--json` 可配合 `connect --target … -c` 与 `ensp-connect … -c` 的版本和 IP 接口摘要查询。标记 `schema_version=1`，不输出配置。SSH 缺少独立 VRP 软件数字时该字段为 `null`。

- `show ip interface brief | include down` 与 `display ip interface brief | exclude unassigned` 支持本地筛选。固定为区分大小写的字面子串，保留表头，不实现设备正则表达式或任意管道。适用于 SSH、eNSP 实时入口和内置模拟器。

- `connect --target … -c …` 双向支持上表中的六类 SSH 查询，多次指定 `-c` 按顺序执行。未通过整批语法检查时不连接。需要 Cisco 的特权视图时先写 `-c enable`，仍使用原有设备权限。

- `connect --target` 仅接受 `cisco` 和 `huawei`，默认使用另一厂商的输入语法。测试覆盖两个方向的六类原生查询、命令行选择、重连、错误厂商和配置读取时机。使用合成回显检查 OpenSSH 参数，尚无真实 SSH 设备验收。

- [`ensp-connect`](ensp-connect.md) 在 Windows 从 Cisco 或华为用户视图语法向本机 eNSP 发送两个固定的 VRP 查询。实时支持 `sh ver`、`sh ip int br` 及对应的 `dis` 短命令。首条为接口查询时，先核对版本。返回型号、产品和软件版本以及真实回读的接口状态。仅限有完整回显、可识别用户提示符和完整表头的单页输出。未扩展实机写入或 SSH 白名单。

- `:alternative` 只检查模拟接口和用户提供的地址。按 [RFC 9568 第 6.1 节](https://www.rfc-editor.org/rfc/rfc9568.html#section-6.1)，VRRP 的虚拟路由器标识符 VRID 取值为 1–255。这里不自动选取 VRID。模拟器不能确定对端状态、地址归属、设备支持情况或切换后是否可达。

- `replay --paged-brief` 已用两组合成样本验证离线分页。支持 Cisco IOS 和 Huawei VRP 的 IP 接口摘要，要求提供独立清单。未验证实机分页交互。SSH 遇到翻页提示时丢弃本次结果。
- `replay --vrp-console` 用两份独立的华为用户视图回显检查查询命令和提示符，要求完整 IP 接口表头。合成测试覆盖输入错配、分页和清单差异。此模式没有控制台连接能力，不核验真实设备身份。
- 华为控制台可按[两个版本号](replay.md#分别核对两个版本号)分别核对软件数字与产品标识。仅清单给出 `vrp_software_version` 时增加逐字检查。普通正文和配置回放不使用此字段。实时 SSH 另按连接时看到的软件数字核对。
- `version_page_lines` 只用于带独立清单的华为控制台回放。合成测试覆盖版本与摘要分别分页、缺页、空页、重复页和正文行数差异。单页版本和 SSH 保留原策略。详见[版本分页](replay.md#版本回显有多页时)。
- `ensp-topology` 检查本地 `.topo` XML 中的节点、接口声明和有线端口对。合成测试覆盖多槽位、并行连线、Cloud 提醒、重复占用、索引越界和编码差异。未验证运行状态、转发或网络隔离。格式限制见[工程检查说明](replay.md#离线检查-ensp-工程)。
- [`ensp-query`](replay.md#用命令查询已核对的记录) 支持 Cisco 和华为的完整版本、IP 摘要查询。用已核对的华为记录按输入语法排版，保留华为型号、版本和状态语义。没有生成 IOS 版本、OK? 或 Method 值。
- `ensp-check` 从指定目录读取一台设备的版本、普通或分页 IP 摘要与独立清单，自动定位差异。已用合成文件检查命令、提示符、缺失清单和错误位置。此项不涉及 SSH 或设备操作。
- 菜单 15 复用 `ensp-check` 的文件核对。测试使用合成目录，覆盖普通与分页摘要、路径双引号、交互取消和脚本缺行。不会启动 eNSP，未验证运行中的模拟节点。
- 清单格式有误时，`ensp-check`、`replay --explain` 和 `replay-suite --explain` 会标注可确定的 JSON 行列、字段或数组序号。合成测试覆盖重复键、错误字段、重复接口和配置项。清单无效时不会读取设备回显。
- `replay --explain` 和 `replay-suite --explain` 对照 IOS、VRP 的独立清单，按脱敏原文件的换行记录接口及配置差异位置。合成回放覆盖图例、提示符、横幅、跨页和清单排序不同的情况。
- VRP 接口统计已用合成回放和模拟传输测试。程序核对 Physical 和 Protocol 的四项计数，保留 `*down`、`up(s)` 等状态原文。计数无法证明接口身份。格式参考[华为 AR 诊断示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_ar/cn/content/ar/27_edesk_gre_tunnel_cannot_configuration/edesk_gre_tunnel_cannot_configuration_edesk004.html)。

- `start` 与 `demo --simple` 在两个模拟目标上运行，覆盖网络分组创建、端口归属、回读与完整撤销。简明模式只使用模拟器。
- `:reconnect` 仅适用于意外断开的 SSH 会话。合成测试覆盖两个方向、密钥拒绝、型号与版本变化、查询中断、部分探测失败和审计失败。它重新读取状态，每条真实查询仍由独立的 SSH exec 请求完成。尚无硬件验证。

- 可选的[独立清单](replay.md)支持两家厂商的型号、系统版本、接口名单、地址、物理和协议状态、VPN 列与配置投影比对。通过仅说明样本与清单一致。配置投影不计算等价命令，不覆盖白名单之外的配置。
- 版本号取自软件标识行。IOS XE 标识优先于同一回显中的 IOS 兼容标识，VRP 软件行优先使用产品版本号。遇到同类标识冲突时，不能用该字段通过离线检查。VRP 表头声明掩码和 VPN 列时，缺失这些字段的地址行会失去可信状态。
- VRP 机箱型号行的合成测试覆盖 `Quidway` 前缀、`Terabit Routing Switch` 和 `Router`。格式参考华为的 [S5700 示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_s/en/content/s/21_edesk_Fan_Failure/edesk_Fan_Failure_edesk002.html)、[S12708 示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_s/en/content/s/21_edesk_Fan_Failure/edesk_Fan_Failure_edesk001.html)和 [AR 示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_ar/cn/content/ar/20_edesk_AP_online_failure/edesk_AP_online_failure_edesk003.html)。识别到型号不会自动增加设备能力或权限。

- `replay` 与 SSH 复用版本识别、回显检查、接口摘要和设备名解析。内置 IOS 与 VRP 文本均为合成样本。可识别 `10GE1/0/1`、`100GE1/0/2` 形式的接口名，仍须存在于目标清单中，不推断端口硬件能力。
- 地址摘要的重复、残缺、被脱敏或无法识别名称的数据行会让清单保持 UNKNOWN。显式脚本查询失败时返回非零状态，交互模式保留可解析的行和警告。
排除列表的语法对照 [Cisco Catalyst 9200 IOS XE 17.18 VLAN 指南](https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9200/software/release/17-18/configuration_guide/vlan/b_1718_vlan_9200_cg.pdf#page=62)。模拟器按 1 到 4094 的补集解释，集合定义另见 [Cisco VLAN 命令说明](https://www.cisco.com/c/en/us/td/docs/switches/campus-lan-switches-access/Catalyst-1200-and-1300-Switches/cli/C1300-cli/vlan-commands.html)。两份资料涉及不同产品，不能据此认定具体实机的可用范围和保留编号。

- Cisco 模拟端口初始允许集合包括全部编号。保留原有成员时无需对应的 VLAN 对象。例如重复执行 `switchport trunk allowed vlan all` 只回读。移除成员仍需确认，普通命令重新加入时需要先创建该 VLAN。回滚则按此前验证的原始允许集合恢复。
- Trunk 替换测试覆盖两个目标上 5 个实验 VLAN 的全部 32 种子集，包括空集和原集合。逐项核对最终集合、重复执行不下发命令，以及发生变更后回滚到原状态。

- Cisco 官方 [VLAN Trunks](https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst3650/software/release/16-8/configuration_guide/vlan/b_168_vlan_3650_cg/b_168_vlan_3650_cg_chapter_010.html) 和 [Catalyst 9200 配置指南](https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9200/software/release/17-5/configuration_guide/vlan/b_175_vlan_9200_cg.pdf) 用于核对 Trunk 列表语法、默认值及增删行为。
- 华为官方 [AP 与 AC 网络排查](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_wlan/cn/content/wlan/11_edesk_ap_online_fail/edesk_ap_online_fail_edesk003.html)、[交换机 Trunk 示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_s/en/content/s/44_edesk_l3_multicast_Pixelation_occurs_edesk002.html) 和 [静态路由示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_access/cn/content/access/07_one-Way_audio_during_communication/trouble_51232.html) 等公开资料供参考。不同设备系列命令拼写和提交行为可能不同，引用示例不能替代型号验收。
- VRP 的 Physical 列支持 `^down` 和 `!down`。已用合成的普通与分页回显核对状态总数、独立清单及丢失接口名的行。模拟传输测试确认只读查询能保留标记，未在设备上复现这些状态。
- 真实回显解析用合成数据做回归测试。SSH 仅声明实际观察到的查询能力，接口清单来自 IP 摘要，可能缺少二层接口。
- 启用 --trunk 后端口 2 的初始集合固定为 {10,20,30}。普通模拟器从 Access 切换 Trunk 时，Cisco 模型默认全部放行，华为模型默认仅 VLAN 1。直接输入 all 仍受 VLAN 存在检查约束。
