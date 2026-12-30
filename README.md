# JuiceNetCLI

**Different Vendors. One Language.** A bidirectional CLI compatibility engine bridging Cisco IOS and Huawei VRP through semantic command translation.

打破厂商边界，统一网络操作。

DDjuice · JuiceNet · 0.74.0 · Python 3.11+

[下载 JuiceNetCLI-v0.74.0.zip](https://github.com/DDjuicee/JuiceNetCLI/releases/download/v0.74.0/JuiceNetCLI-v0.74.0.zip) · [查看所有版本](https://github.com/DDjuicee/JuiceNetCLI/releases) · [回到旧版](docs/versions.md)

**用你熟悉的命令操作另一家设备。** 熟悉 Cisco IOS，就对华为设备输入 `show ip interface brief`。熟悉华为 VRP，就对 Cisco 设备输入 `display ip interface brief`。JuiceNetCLI 解析命令意图，生成目标厂商命令，并把设备返回的接口记录按输入语法排版。

[跨厂商操作速查](docs/operator.md) · [连接前检查翻译](#连接前检查翻译) · [只取接口计数](#只取接口计数) · [对比接口变化](#对比两次-ip-接口查询)

**直接连接**　安装 Python 3.11+ 后完整解压 ZIP，双击 `JuiceNetCLI.cmd`。已安装命令行工具时，在交互终端运行 `jncli` 即可。

| 选项 | 选择目标 | 接下来输入 |
| --- | --- | --- |
| `E` | Windows 本机华为 eNSP | 已启动节点的工程路径、画布节点名，然后输入 `sh ver` 或 `sh ip int br` |
| `H` | SSH 连接华为 | 确认连接后用 Cisco 命令，如 `sh ip int br` |
| `C` | SSH 连接 Cisco | 确认连接后用华为命令，如 `dis ip int br` |
| `L` | 离线工具 | 可直接在首页输入原菜单编号 1–15 |
| `0` 或回车 | 退出 | 默认不连接 |

SSH 依次询问主机、账号、端口和 `known_hosts` 文件。请预先核对主机密钥，配置只读账号与公钥认证。核实方向、地址和端口后输入 `CONNECT` 或“连接”，按回车则取消。不要输入密码。会话中用 `:exit` 退出。若只想在内存中保留 SSH 连接登记，运行 `jncli open --ephemeral`。

**直接指定目标**　脚本和一次性查询可用下列入口。

| 目标 | 在安装后的终端中连接 | 操作命令 |
| --- | --- | --- |
| Windows 上已经运行的本机华为 eNSP 节点 | `jncli ensp-connect "D:\Lab\Branch.topo" --node Edge7` | `show version`、`show ip interface brief` |
| 已授权的华为 VRP 设备 | `jncli connect vrp.example.net -u operator --target huawei` | `show ip interface brief` |
| 已授权的 Cisco IOS 设备 | `jncli connect ios.example.net -u operator --target cisco` | `display ip interface brief` |

请替换示例中的工程、节点、地址和账号。在[本机 eNSP 实时控制台](docs/ensp-connect.md)也可以输入 `sh ver` 和 `sh ip int br`，程序会向华为节点发送完整查询。设备连接使用只读权限。SSH 需预先核对主机密钥并配好公钥认证。eNSP 本机通道不需要在设备上开启 SSH 或 Telnet。

一次查询后退出时，SSH 和 eNSP 连接命令都可以追加 `-c "sh ip int br"`（Cisco 输入）或 `-c "dis ip int br"`（华为输入）。详见[授权设备的只读 SSH](#从命令行查询后退出)和[接口筛选](#按接口名或状态筛选)。

真实设备连接、eNSP 控制台和内置模拟器各有不同的执行范围。内置模拟器支持双向配置、预演、回读和回滚。`jncli start` 直接进入离线菜单。启动菜单的输入或输出重定向时也只提供离线工具。

**当前范围**　0.74.0 为 Alpha。本机 eNSP 支持两类实时查询。真实设备仅支持 OpenSSH 只读查询和有限预览，尚无实机验收记录。请勿直接把生成命令粘贴到生产设备。仓库已公开，作者尚未选择开源许可证，GitHub 版本为预览版，未发布到 PyPI。

[兼容矩阵](docs/compatibility.md) · [验收记录](docs/verification.md) · [安全边界](SECURITY.md) · [架构](docs/architecture.md) · [诊断](docs/error-codes.md) · [路线图](docs/roadmap.md) · [贡献](CONTRIBUTING.md)

**想保留所有版本时**，在最新的[预览版下载页](https://github.com/DDjuicee/JuiceNetCLI/releases)选择文件名以 `-history.zip` 结尾的合集。完整解压到新文件夹，双击最外层的 `Versions.cmd`。按功能选择编号，或直接输入版本号，例如 `v0.1.0`。不需要 Git，不会替换已安装的版本。详见[离线恢复说明](docs/versions.md)。

请先将 ZIP 完整解压，再双击其中的 `JuiceNetCLI.cmd`。如果看到 `Missing JuiceNetCLI source files`，说明程序文件缺失或为空。请重新解压到新文件夹，保留启动器旁边的 `src` 目录。菜单首行的版本号应与下载的版本一致。启动器只检查文件是否存在且非空，验证下载内容还需[核对 SHA-256](docs/versions.md)。

## 1　安装

在项目根目录运行。推荐使用虚拟环境。Windows 的 Python 启动器也可以使用 `py -3.12`。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\jncli.exe --version
.\.venv\Scripts\juicenetcli.exe --version
```

macOS / Linux 使用以下命令。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
jncli --version
```

### 不联网安装

安装源码时 pip 需要 setuptools 构建环境。已有 Python 3.11 或更高版本及 pip 时，可从[本版发布页](https://github.com/DDjuicee/JuiceNetCLI/releases/tag/v0.74.0)下载 `juicenetcli-0.74.0-py3-none-any.whl` 和 `SHA256SUMS.txt`。先核对同名文件的 SHA-256，方法见[版本恢复说明](docs/versions.md)。核心没有第三方运行时依赖，使用 wheel 无需下载构建工具。示例脚本另见同一页的单版 ZIP。

在下载目录中打开 Windows PowerShell，可用以下命令新建独立环境、安装并自检。

```powershell
python -m venv .venv-0.74.0
.\.venv-0.74.0\Scripts\python.exe -m pip install --no-index --no-deps .\juicenetcli-0.74.0-py3-none-any.whl
.\.venv-0.74.0\Scripts\jncli.exe --version
.\.venv-0.74.0\Scripts\jncli.exe doctor --require-metadata
.\.venv-0.74.0\Scripts\jncli.exe open
# 只使用离线工具时，上一行改用下面的命令
# .\.venv-0.74.0\Scripts\jncli.exe start
```

macOS 或 Linux 上，在下载目录中使用独立的 Python 环境。

```sh
python3 -m venv .venv-0.74.0
.venv-0.74.0/bin/python -m pip install --no-index --no-deps ./juicenetcli-0.74.0-py3-none-any.whl
.venv-0.74.0/bin/jncli --version
.venv-0.74.0/bin/jncli doctor --require-metadata
.venv-0.74.0/bin/jncli open
# 只使用离线工具时，上一行改用下面的命令
# .venv-0.74.0/bin/jncli start
```

按版本保留这些目录，可以随时打开旧版。只装 wheel 时请沿用上面对应目录的程序路径，替换最后的 `open` 来运行其他命令。双击启动器和示例文件需要另外解压 ZIP。

下文的 `jncli` 和 `juicenetcli` 指向同一程序。未激活虚拟环境时，Windows 可以直接用 `.\.venv\Scripts\jncli.exe`。Windows 默认使用内置控制台，支持问号帮助、Tab、历史和 Ctrl+Z。其他平台优先使用已安装的 prompt_toolkit，否则使用基础终端。在最简输入模式下可输入 `?` 后回车。

如果想在 Windows 上试用增强终端，在项目根目录运行下面两行。请沿用上面安装源码时创建的环境。安装可选组件通常需要联网，普通练习无需此步骤。

```powershell
.\.venv\Scripts\python.exe -m pip install ".[terminal]"
.\.venv\Scripts\jncli.exe start --enhanced-terminal
```

macOS 或 Linux 上可在已激活的项目虚拟环境中运行 `python -m pip install ".[terminal]"`，再运行 `jncli start --enhanced-terminal`。

## 2　马上试一遍

**手头只有 eNSP 工程文件时**，把下面的路径换成自己的本机 `.topo` 文件。可以先看有哪些节点、每台设备连了几个端口，确认工程是否选对。

```sh
jncli ensp-topology "lab.topo"
```

若显示 Cloud，请在 eNSP 中核实外部绑定。文件中的有线连接无法确定哪些接口会出现在 IP 摘要中。详见[离线检查 eNSP 工程](docs/replay.md#离线检查-ensp-工程)。

**节点正在运行时**，选择 `E`，或在安装后的终端使用 `jncli ensp-connect`。只需一次查询时可以追加 `-c "show ip interface brief"`。下方的菜单 15、`ensp-check` 与 `ensp-query` 面向已经保存的文件。

**已有华为 eNSP 实验记录时，选菜单 15。** 双击解压后的 `JuiceNetCLI.cmd`，输入 `15`，再选 `1` 核对普通摘要或 `2` 核对分页摘要。粘贴存放脱敏文件的本机文件夹路径，保留资源管理器添加的双引号也可以。交互时直接按回车可取消。

第一次试用可在单版 ZIP 里选 `15`、`1`，再输入 `examples\vrp-console`。使用命令行时也可以在项目根目录运行以下命令。

```sh
jncli ensp-check examples/vrp-console
```

看到“2 个接口”和“独立清单一致”表示示例通过。核对自己的记录时，把目录换成同一台模拟设备的采集目录。需要两份带提示符的查询输出和独立清单，详见[华为 eNSP 只读核对](docs/replay.md#华为-ensp-只读核对)。命令只读本地文件，不会启动 eNSP 或连接设备。

**用熟悉的命令查询这组记录。** 在项目根目录运行以下命令。第一条显示命令映射和 UP/DOWN 计数，后两条在本机显示合成样本中的型号、版本或接口表。

```sh
jncli ensp-query examples/vrp-console "show ip interface brief"
jncli ensp-query examples/vrp-version-pages "show version" --show-values
jncli ensp-query examples/vrp-console "display ip interface brief" --show-values
```

查询自己的记录时，默认隐藏字段值。`--show-values` 会在终端显示已核对的数据，可能含地址和 VPN。确认材料已经脱敏后再使用。Cisco 格式省略掩码，华为格式保留掩码。[四条离线查询](docs/replay.md#用命令查询已核对的记录)都只读取保存的文件。

如果同一行同时列出软件数字与产品版本号，可在控制台清单中增加 `"vrp_software_version": "5.120"`。这个数值须按原文写成字符串。`os_version` 仍按原规则填写。运行 `jncli ensp-check examples/vrp-version-pages` 可看到“VRP 软件版本一致”。详见[分别核对两个版本号](docs/replay.md#分别核对两个版本号)。

**如果 `display version` 有多页**，保留完整分页提示，在清单里按页记录非空正文的行数。运行 `jncli ensp-check examples/vrp-version-pages` 可试用两页版本、单页摘要的合成样本。菜单中选 15、1，再粘贴 `examples\vrp-version-pages`。选项 1 和 2 只区分接口摘要。详见[版本分页说明](docs/replay.md#版本回显有多页时)。

如果看到“独立清单 · E1003 · 接口第 2 项 · 缺少字段 vpn”，请检查 `huawei-expect.json` 中的第二项。摘要没有 VPN 列时，该字段应填 `null`。其他错误见[定位清单填写错误](docs/replay.md#定位清单填写错误)。

**想看一次脚本排错，直接在菜单输入 14。** 演示会在两个模拟器上运行同一份脚本。思科模拟器通过，华为模拟器在第 8 行提示 E3004。屏幕会指出要补的那一行命令，再预演修正后的脚本。看到“2/2 个目标通过预演”即可按回车退出。已安装命令行工具时，也可以运行 `jncli preflight-demo`。全程离线，无需准备文件。

**想看执行到一半出错怎么办，选择菜单 10。** 模拟端口原来允许 VLAN 10、20、30 通过。程序先预演改成 10、40，再让第二条变更故意失败。你会看到系统撤销先前加上的 40，并核对端口和整个模拟器是否回到原状。演示不需要输入设备命令。命令行也可运行 `jncli recovery-demo`，英文版加 `--lang en`。

**需要离线模拟一次完整变更时，可选菜单 7 或 8。** 选择 7 可用思科命令练习操作华为，选择 8 则方向相反。每步只做一件事，不知道该输入什么就键入 `?` 再按回车。程序会给出本步示例，接受无歧义的缩写。答错时不会发出命令，输入 `:exit` 可放弃本次练习。

练习中会创建 VLAN 10，把第一个端口加入该组，回读检查，然后预览并执行两次撤销。每次改变状态都会展示模拟设备实际收到的命令。完整状态恢复后才显示通过。练习全程使用临时模拟器和内存审计，不会连接设备。

通过命令行也可以直接进入练习。`--vendor` 选择目标模拟器，输入语法自动采用另一家厂商的命令。直接运行 `practice` 时，完成返回 0，提前退出或未完成返回 1。

使用文件重定向或管道时，中途缺少答案会指出下一行并返回 1。通过菜单 7、8、12 或 13 练习时，后续行仍可选择其他菜单项，显式输入 `:exit` 可放弃本次练习。单独运行 `practice` 时，普通文件中完成后的空行和注释可以保留，多余命令会触发 E1002。管道完成后直接结束，不等后续输入。

```sh
jncli practice --vendor huawei
jncli practice --vendor cisco --lang en
```

在交互终端用 `jncli open --lang en` 打开英文连接菜单。用 `jncli start` 或 `jncli start --lang en` 进入中英文离线菜单。选 1 或 2 看演示，选 3 至 5 自己练习，选 **6** 做离线自检，选 7 或 8 做分步练习，选 **9** 检查安装。退出后不保存练习进度。

**更新后不确定用的是哪一版**，双击 `JuiceNetCLI.cmd` 并输入 `9`。先看运行版本，再看当前 Python 能找到的 JuiceNetCLI 安装记录。直接解压运行时没有安装记录很常见。若同时看到几个不同的版本，请先把下载包完整解压到新文件夹再打开。通过 pip 安装的用户可按上文步骤新建独立虚拟环境，安装需要的 wheel。检查不会卸载或改写任何版本。

命令行可用 `jncli doctor`。在安装流程中用 `jncli doctor --require-metadata --json` 强制要求匹配的记录。版本冲突、记录不可读或任一模拟检查失败时返回 1，只有严格模式要求至少一条记录。相同版本的记录合并展示。检查范围仅限当前解释器可见的版本信息和六项模拟行为，文件完整性另按[校验说明](docs/versions.md)核对。

**检查刚安装或恢复的版本**，双击 `JuiceNetCLI.cmd`，输入 `6` 后按回车。程序会检查双向转换与撤销、预演隔离、故障恢复、静态路由依赖和管理端口保护。分配端口和逐步撤销时，程序会核对 VLAN 查询和 `:raw` 中的成员。看到 `6/6 项基础检查通过`，说明当前模拟器通过了这六项检查。失败时保留版本号、失败项和错误码。自检不会连接设备或写入本地审计文件，不能替代硬件验收。

```sh
jncli check
jncli check --lang en
jncli check --json
```

`--json` 输出一行结果，包含 `version`、`scope`、`ok` 和逐项的 `checks`。每项都有固定的 `id`、`ok` 和 `error_code`，不包含命令回显。全部通过返回 0，任一项失败返回 1。

**按编号检查 VLAN。** 例如 `jncli check --vlan-range 10 20` 会先做 6 项基础自检，再在同一个进程里执行 44 个场景。每个编号都用两种输入语法分别操作两种模拟器。VLAN 1 检查默认分组保护，其他编号检查创建、命名、端口分配、重复操作、拒绝删除仍在使用的分组、删除确认和逐步撤销。不会访问设备或启动外部命令。

```sh
jncli check --vlan-range 4094 4094 --json
jncli check --vlan-range 1 4094
```

两端编号都包含在内。全量检查需要较长时间，普通菜单自检不受影响。批量检查遇到第一个失败场景就停止，输出编号、输入语法、目标厂商和错误码。JSON 中的 `vlan_range` 记录 `first`、`last`、`expected`、`passed`、`failure`。可把两个参数都设为失败编号单独重试。发布分支的 GitHub Actions 将全量检查分给现有的 Windows 和 Linux 任务，共 16,376 个场景。

只看三步演示时可以跳过菜单。

```sh
jncli demo --simple
juicenetcli demo --simple --vendor cisco
```

简明演示会读取模拟器实际收到的命令，并分别撤销端口调整和新建分组。最后再次读取模拟器状态，只有与演示前一致才显示恢复成功。

安装后可在任意目录运行内置演示。`--vendor` 指定目标模拟器，输入语法自动选择另一厂商。默认目标为华为。

```sh
jncli demo
juicenetcli demo --vendor cisco
```

演示会创建 VLAN、为端口分配 VLAN、回读并预览回滚，最后撤销端口分配，再次核对状态。VLAN 本身仍保留到会话结束。演示只使用内存，不连接设备，不创建本地审计文件，也不依赖源码目录。

Windows 启动菜单会优先使用项目虚拟环境。在练习中输入 `:exit` 退出程序，`:help` 查看命令，`:device info` 查看当前设备与视图。

### 用 Cisco 命令配置华为

不知道端口全名时，在配置视图输入 `int GE0/0/?` 查看当前华为模拟器上的候选端口。换到思科模拟器时可以试 `int Gi0/?`。已输入唯一短名时按 Tab 可补成全名，问号帮助本身不进入端口视图。

```sh
jncli simulate --vendor huawei --syntax cisco
```

在出现的 `Huawei>` 提示符下逐行输入。

```text
enable
configure terminal
vlan 10
name Students
exit
interface GigabitEthernet0/0/1
switchport mode access
switchport access vlan 10
end
show vlan
:verify
```

`show vlan` 应显示 VLAN 10 下的 GigabitEthernet0/0/1。重新执行等价配置会得到无需变更的结果。设备名来自目标设备，提示符样式来自输入语法。

### 用华为命令配置 Cisco

```sh
jncli simulate --vendor cisco --syntax huawei
```

```text
system-view
vlan 20
name Campus
quit
interface GigabitEthernet0/1
port link-type access
port default vlan 20
return
display vlan
:verify
```

VLAN 20 应包含 GigabitEthernet0/1。接口编号绑定目标清单。两台模拟设备各有 4 个端口，1、2 为二层 Access，3 为可配置 IPv4 的三层口，4 为受保护的管理接口。Cisco 接口可缩写为 Gi0/1，华为为 GE0/0/1。普通会话和单目标检查均使用目标设备的编号。只有双目标的离线实验按 JN-SIM-4 约定匹配同序号端口。

### 用脚本演示和复测

以下六个文件随源码提供。在项目根目录运行，或通过 `--file` 指定脚本的完整路径。

```sh
jncli simulate --vendor huawei --syntax cisco --file examples/cisco-to-huawei.jncli
jncli simulate --vendor cisco --syntax huawei --file examples/huawei-to-cisco.jncli
jncli simulate --vendor cisco --syntax huawei --file examples/routing.jncli
jncli simulate --vendor huawei --syntax cisco --file examples/compatibility.jncli
jncli simulate --vendor huawei --syntax cisco --trunk --dry-run --file examples/trunk.jncli
jncli simulate --vendor huawei --syntax cisco --file examples/diagnostic.jncli
```

最后一条故意输入 `vlan 5000`，预期显示 E1003、范围 1–4094 和指向 5000 的四个标记，退出码为 1。脚本采用 UTF-8，忽略空行和以 # 开头的行，遇错即停。模拟会话之间不共享配置。

## 3　亲手检查 Trunk 差异

**想跟着提示一步一步练，就选菜单 12 或 13。** 两个方向都以同样的端口设置开始。先把允许通过的 VLAN 从 10、20、30 预演为 10、40，然后分别查看预演和实际端口，最后丢弃预演。输入 `?` 查看当前步骤示例。整个练习不会写入端口。

```sh
jncli practice --lesson trunk --vendor huawei
jncli practice --lesson trunk --vendor cisco
```

`--vendor` 指目标模拟器，在华为目标上练思科命令，在思科目标上练华为命令。原有接入口练习可使用 `--lesson access`，也可省略该选项。

也可以打开两份带注释的参考答案，逐行对照输入。文件名以目标模拟器命名。

- [练习 12，思科命令操作华为](examples/practice-trunk-huawei.jncli)
- [练习 13，华为命令操作思科](examples/practice-trunk-cisco.jncli)

**`remove` 和 `except` 有什么区别？** 在端口原本只允许 10、20、30 的实验里，`remove 20,30` 最后只剩 10。`except 20,30` 表示希望允许 1 到 4094 中除了 20、30 的所有编号。模拟器发现要新增的 VLAN 尚未创建时会报 E3004，不会擅自扩展放行范围。

如果想用排除写法只留下 10 和 40，可以在下方实验的接口视图输入 `switchport trunk allowed vlan except 1-9,11-39,41-4094`。用 `:plan` 核对它与直接指定 `10,40` 生成的变更步骤。移除成员仍需确认，预演不会写入。

**先试一次不改配置的预演**，在项目根目录运行以下命令。

```sh
jncli simulate --vendor huawei --syntax cisco --trunk --dry-run --file examples/trunk.jncli
```

`:preview` 汇总从预演开始到现在的净变化，示例中是 `10,20,30 → 10,40`。`:preview ports` 显示预演后的端口，普通的 `show interfaces` 仍显示模拟设备原有的 `10,20,30`。如果先修改再改回原值，汇总里就不再列出这一项。预演不能直接执行，输入 `:discard` 可以清空它。若有命令报错，之前成功预演的内容仍保留。

**在模拟器里实际操作**，另开一次会话。

```sh
jncli simulate --vendor huawei --syntax cisco --trunk
```

```text
enable
configure terminal
interface GE0/0/2
switchport trunk allowed vlan 10,40
:diff
:plan
```

初始允许 10、20、30，VLAN 40 已存在。Cisco 的替换操作保留 10，增加 40，删除 20 和 30。引擎会展示两条关键的华为命令。

```text
port trunk allow-pass vlan 40
undo port trunk allow-pass vlan 20 30
```

先增后删能保留原通路，期间放行范围暂时增大。此示例的 PVID 为 1，原允许列表已排除 VLAN 1。移除 VLAN 会触发高风险确认。按本次提示输入 `:apply` 和随机确认码，随后使用 `:verify` 检查、`:rollback` 撤回。也可用 `:discard` 取消并返回用户视图。确认码仅对当前会话的当前计划有效。

**较长的列表会自动分批。** 试试下面的例子。原列表中的 10 保留，100 到 226 之间的 64 个偶数 VLAN 分两批加入，最后一批移除 20 和 30。使用 `:preview ports` 查看预演结果，普通查询仍会显示 10、20、30。

```sh
jncli simulate --vendor huawei --syntax cisco --trunk --dry-run --file examples/trunk-batches.jncli
```

整组差量共用一个计划。实际执行时每批都会回读，成功后一次 `:rollback` 可以撤销整组。若中途失败，程序只在回读状态与已知步骤一致时尝试恢复。如果状态不明，会停止写入。每条生成的允许列表命令及其反向命令均不超过模拟器设定的 240 个字符。原始输入仍限 1024 个字符，创建 VLAN 每次最多 128 个。

如需演练故障，在确认前输入 `:fault partial`。第二步会失败，引擎仅撤销已验证的第一步，并回读原始状态。用 `:fault disconnect` 可以验证丢失回执后显示未知且停止发送。其他选项见 `:fault`。

在模拟器输入 `:fault` 可查看当前故障，`:fault clear` 可清除故障注入。`:fault fail:2` 和 `:fault partial` 都指向下一次实际执行中的第二条原生命令。系统会先排除无需修改的内容。如果只剩一步，程序会返回 E1003，不执行该计划，并清除这次故障。查询、预演和没有实际变更的操作不会消耗故障。清除故障不会解除回滚失败引起的写入锁定。

## 4　工作方式

每条命令最多指定一次 `--vendor` 和一次 `--syntax`，即使两次给出的值相同也会返回参数错误 2。例如，`compare --vendor both` 选定两个模拟器后，不能再追加 `--vendor cisco` 来改变检查范围。`preflight` 仍可多次使用 `--file` 追加文件。

```mermaid
flowchart TD
  A["Cisco IOS / Huawei VRP"] --> B["语法解析和虚拟视图"]
  B --> C["统一 IR"]
  C --> D{"操作类型"}
  D -->|查询| E["原生查询白名单"]
  D -->|配置| F["能力、依赖和风险检查"]
  F --> G["差异、预览和确认"]
  G --> H["模拟器执行原生命令"]
  H --> I{"回读符合预期"}
  I -->|是| J["记录验证结果"]
  I -->|否| K["检查状态后补偿或停止"]
  E --> L["模拟器或只读 SSH"]
```

| 级别 | 引擎行为 | 示例 |
| --- | --- | --- |
| L1 | 直接表达语义 | 设备版本、接口描述 |
| L2 | 拆分为有序步骤 | 批量创建 VLAN |
| L3 | 先读状态再计算 | Trunk、PVID、静态路由 |
| L4 | 明确拒绝原操作，单独查看替代评估 | 华为模拟器收到 HSRP，输入 `:alternative` 查看 VRRP 差异 |
| L5 | 目标清单或能力明确不支持 | 不存在的模拟端口、二层口配置 IP |

能力 UNKNOWN 或缺少条件证据时会阻止写入。风险与兼容等级分开。即使 L1 的 shutdown 也需要确认。模拟器普通变更默认即时执行并回读，`--manual` 对每次变更都要求确认。`--dry-run` 只对独立候选快照做推演，后续查询仍显示模拟设备的实际状态。它不会把预览当作已验证结果。

| 会话命令 | 作用 |
| --- | --- |
| `:syntax cisco` / `:syntax huawei` / `:syntax native` | 切换后重置到用户视图，保留设备状态。待确认计划或预览需先丢弃 |
| `:new cisco` / `:new huawei` / `:sessions` / `:use 1` | 新建、列出和切换会话。打开多个会话时，提示符开头的 `[2]` 表示当前在第 2 个会话。输入 `:use ?` 查看可用编号 |
| `:sessions` 里的 `[待确认]` | 该会话仍有计划等待决定，会阻止退出。先用 `:use 编号` 切回对应会话，再用 `:plan` 查看。若决定放弃，输入 `:discard`。多个会话都标记时逐个处理 |
| `:plan` / `:diff` / `:verify` | 查看最近计划和差异，或回读当前验证基线。计划执行失败时显示 FAILED，禁止用此前的成功记录代替本次验证 |
| `:preview` | 仅限 `simulate --dry-run`。查看累计净变化。实际状态改变后会拒绝过期预演，请用 `:discard` 清空并重新开始 |
| `:preview config` / `ports` / `vlans` / `brief` / `routes` | 在 `:preview` 后面选择一项，查看预演后的目标配置、端口、VLAN、地址或路由。不会覆盖 `:raw` |
| `:rollback preview` / `:rollback` | 查看反向差异和目标命令，或撤销最近一次已验证变更。成功后回到用户视图 |
| `:route-impact` | 在模拟器的三层接口视图中，列出依赖该接口的静态路由及下一跳。预演时查看候选状态 |
| `:alternative` | 在华为模拟器拒绝 HSRP 请求后，查看本次请求和当前接口的限制。仅供评估，不生成执行计划 |
| `:capabilities` / `:compatibility` / `:raw` | 能力、等级、上次查询的脱敏原生结果 |
| `:history` / `:audit` | 会话历史和最近的审计事件 |
| `:lang en` / `:lang zh` / `:errors brief` / `:errors standard` / `:errors debug` | 诊断语言和显示级别，默认为中文标准模式 |
| `:disconnect` / `:exit` | 关闭当前设备或结束整个工作区 |
| `:reconnect` | SSH 意外断开后，按原连接设置重新核对设备并读取当前状态 |

错误码按阶段分组。E1 表示输入，E2 表示连接，E3 表示能力和冲突，E4 表示引擎限制，E5 表示执行，E6 表示验证与回滚，E7 表示策略，E9 表示内部异常。详见[错误码](docs/error-codes.md)。

有待确认的计划时，查看 `:plan`、`:diff` 和确认命令补全都会重新核对模拟器。若另一会话改过配置，程序会提示 E6003 并停止推荐旧确认码。用 `:discard` 放弃旧计划后，重新查看配置并规划。权限或能力不足时也不会建议确认。实际执行前仍会独立检查。

设备命令解析失败或选择了不存在的接口时，`:plan` 和 `:diff` 不再展示之前的成功结果。此时 `:verify` 会提示 E6004。仍可用 `:rollback preview` 查看上一次实际变更，或用 `:preview` 检查已累积的预演。等待确认的计划请先明确确认或丢弃。

看到 `ROLLBACK FAILED` 时，`:plan` 和 `:diff` 展示的是中断时尝试恢复的目标，不能据此认定状态已经恢复。请用只读查询核对当前状态。此时写入和再次撤销均已暂停。普通 `FAILED` 表示正向计划未通过验证。

### 一次检查所有实验 Trunk 组合

运行 `jncli check --trunk-range 1 1024` 可以检查五个实验 VLAN 的每一种允许列表变化。五个编号为 1、10、20、30 和 40，每个编号都可选或不选，共 32 种列表。32 个起点与 32 个目标组成 1,024 对，每对分别用思科和华为语法操作两种模拟器，共 4,096 个场景。

同一条命令可以同时复查单个 VLAN 的生命周期和 Trunk 列表变更。例如，下面第一条命令在同一个进程中执行两项全量检查。第二条只复查第 35 组列表变化，起点为 VLAN 1，目标为 VLAN 10。

```sh
jncli check --vlan-range 1 4094 --trunk-range 1 1024 --json
jncli check --trunk-range 35 35
```

程序核对目标厂商收到的增删命令、需要确认时的原始状态、重复操作和回退后的完整快照。思科替换命令若同时需要增加和移除成员，还会模拟第二步失败。华为语法使用独立的增加和移除命令。失败时 `trunk_range.failure` 会列出编号和起止列表。这些结果只覆盖五个实验编号的组合，不代表所有厂商设备的行为。

### 验证批量操作在任意一步失败时能否复原

一条 `check` 命令可以同时检查四类范围，每类最多指定一次。重复同名范围选项会在检查开始前退出，返回码为 2。需要两个不连续区间时请分两次运行。

```sh
jncli check --vlan-range 10 20 --trunk-range 1 8 --route-range 0 32 --failure-range 1 3 --json
```

运行 `jncli check --failure-range 1 128`。程序在 128 步的批量创建和批量删除中，依次让第 1 至 128 条模拟命令失败。四种语法与目标组合共 512 组，每组含两次故障注入。删除场景还要逐个恢复原始名称。

第一步就失败时不应发出撤销命令。第 2 步至第 128 步失败时，程序会独立核对已完成的命令、逆序撤销的内容和整个模拟器的最终状态。要只复查某一个位置，例如第 65 步，可运行 `jncli check --failure-range 65 65 --json`。检查全程离线。

每次失败后，检查会在原会话继续创建 VLAN 88，并用原检查点恢复。只有该操作也通过完整状态和命令顺序核对，这个场景才算成功。

### 检查 IPv4 静态路由

运行 `jncli check --route-range 0 32`，从默认路由到主机路由，依次检查 33 种目的前缀长度。每种前缀都用两套命令语法操作两台独立的模拟器，共 132 个场景。两个数字均为前缀长度，包含两端。仅重试默认路由可用 `jncli check --route-range 0 0`。

每次从空路由表开始，通过一个 `/31` 直连接口配置下一跳。程序核对原生命令、查询结果、重复添加、错误下一跳、接口保护、删除确认和逐步撤销。这里检查的是模拟器中的配置，不测试真实转发。

`jncli check --vlan-range 10 20 --trunk-range 1 32 --route-range 0 32 --json` 可以一次跑三组检查。查看 `route_range` 中的 `passed` 和 `expected`。失败时 `failure.prefix` 为首个失败的目的前缀长度，`syntax` 和 `target` 指出输入语法和目标厂商。

### 脚本编码与错误行号

在 Windows 上，重定向到 `NUL` 可以丢弃输出。反过来把 `NUL` 作为输入时，程序按空脚本处理，菜单、练习和模拟会话会返回 1。

`simulate`、`connect` 和启动菜单的文件与管道输入按 UTF-8 解码，允许文件头的 BOM。支持 CRLF、LF 和 CR 换行。遇到 E1005 时请核对文件路径、权限及输入编码。交互终端沿用系统原有的输入设置。

制表符可以用作间隔。脚本和预检会在处理注释或去除空白前拒绝隐藏分隔符（如 U+2028）、控制符和格式字符，报告 E1003 和行号。遇到这类错误，请检查对应行的不可见字符。已完成的模拟操作不会因后面的输入错误自动撤销。

用 `<` 将普通文件重定向到模拟或连接会话时，程序会像 `--file` 一样检查提前退出后剩余的命令。实时管道收到 `:exit` 会立即退出，不等接下来的内容。非交互命令流只包含空行和注释时返回 E1003。

### 脚本运行到一半停止了

例如，第 4 行的 `shutdown` 等待确认，第 5 行的查询因此无法运行。E7003 指向受阻的第 5 行，W7001 指向未执行的第 4 行。脚本退出后，原会话的确认码就无法使用。请先用 `--dry-run` 查看模拟变更。

用普通文件重定向到 `jncli start` 时，行号从文件第一行起算。菜单选择、分步练习中的答案和 `?` 都占一行。若选择退出后还有待运行的命令，程序会指出第一条未运行命令的行号，不会回显该命令。

普通文件或管道中的菜单编号无效、练习答案与当前步骤不符时，程序报告原始行号并返回 1，不会跳到后面的正确答案。可用 `#` 写注释。菜单脚本为空或只有注释时会报告 E1003。练习中的空行会忽略，菜单中的空行仍表示按回车选择默认项。交互练习可以继续重试。

用 `--file` 或管道执行时，诊断开头会指出具体行号。行号从 1 开始，空行和注释也会占一行。例如 `examples/diagnostic.jncli` 会停在第 4 行。若看到 W7001，按提示的会话编号和行号检查未确认的变更，避免重跑之前已完成的操作。想先查看多份脚本的错误位置，可用下面的离线检查。

`simulate` 和 `connect` 每次只接受一份 `--file`。普通文件中若只有注释和空行，返回 E1003。会话退出后仍有命令，会提示首条未执行命令的行号并返回 E1002。管道在退出时直接结束，不会等待后续输入。文件和管道中的行尾 `?` 只表示交互补全请求，会以 E7002 停止。

### 两份脚本做出的配置一样吗

开发者可以在已安装本版本的环境中运行 `python -I .github/scripts/verify_pairs.py 0 1`。脚本会比对全部 VLAN 编号，并故意遗漏或改变一项端口设置，确认程序既能识别相同的结果，也能指出差异所在。发布时分给 8 个环境完成，所有输入都是内置模拟样本。

**第一次用，可以先选菜单 11，或运行 `jncli compare-demo`。** 看两份脚本在思科模拟器上相同、在华为模拟器上不同的原因，再看补上一行命令后发生了什么。演示只用内置脚本，依据两个 JN-SIM-4 模拟器的默认值，不推断真实设备的默认配置。

想知道换了目标厂商后结论会不会不同，可以一次检查两个模拟器。

```sh
jncli compare --vendor both --cisco-file examples/compare/ios.jncli --huawei-file examples/compare/vrp.jncli --require-change --explain
```

同一对脚本各读取一次，分别在 Cisco 和 Huawei 模拟器中运行比对，总计四个独立会话。`2/2` 表示在每个目标上，两份脚本产生了相同结果。不同厂商的出厂默认值仍有差异，程序不会强行把两个厂商的完整配置判为相同。

只有 `--vendor both` 将 JN-SIM-4 同序号的四个实验端口一一对应，例如 `Gi0/1` 与 `GE0/0/1`。第 4 个端口始终是受保护的管理口。单目标模式仍需使用所选目标的端口名，真实设备没有这项映射。JSON 的 `targets` 数组按 Cisco、Huawei 排列，某一侧失败也会给出另一侧的结果。

例如，把同一台华为模拟器的第一个端口加入 VLAN 10。使用思科命令写一份脚本，再用华为命令写一份。在项目根目录运行下面的命令即可比对。

```sh
jncli compare --vendor huawei --cisco-file examples/compare/ios.jncli --huawei-file examples/compare/vrp.jncli --require-change
```

两份脚本各自从相同的初始配置开始。程序检查最终的设备名、VLAN 与名称、端口属性和路由。试着把第二份脚本的 `port default vlan 10` 改为 `port default vlan 20`，两份脚本仍能单独通过，但比对会指出端口 1 的 `access_vlan` 不同。

**想知道差异是在哪一行产生的**，加上 `--explain`。例如，在上面命令末尾加上这个选项，再对照两个文件。程序会列出每个差异项上一次实际发生变化的行号。重复设置同一个值和查询不会覆盖该位置。若最后一次变化来自 `:rollback` 或 `:discard`，将指向这条命令。行号用于定位，仍需结合上下文判断该改哪一侧。

`--explain --json` 会多出 `source_lines`。每项只包含类别、端口序号、字段、两侧物理行号和数量。同一对行号产生的多个 VLAN 或路由差异合并计数。某侧从未修改过该项时行号为 `null`。两份脚本结果相同时列表为空，脚本失败未比较时整个字段为 `null`。

`--vendor` 选择共同的目标模拟器，两份脚本都用该目标的接口名称。`--trunk` 会在两边预置相同的 Trunk。`--dry-run` 比较累计预演，适合包含高风险命令的脚本，不自动确认任何操作。`--require-change` 可以防止两边都没改变初始状态时被判为通过。

单份脚本沿用 `preflight` 限制。任一脚本失败时仍检查另一份，跳过最终状态比对。使用 `--json` 可读取 `same_state`，未比对时为 `null`。比对成功返回 0，脚本失败、配置不同或没有满足变更要求时返回 1。报告仅含模拟结果、计数、序号和字段名。最终配置相同不能证明中间步骤、查询输出、流量影响或真机行为相同。

### 一次检查多份脚本

**想看哪一行改了什么**，在预检时加 `--explain`。例如运行下面的命令，程序会指出第 5 行计划替换允许通过的 VLAN 列表，共两步，风险高。结果只做预演。

```sh
jncli preflight --vendor huawei --syntax cisco --trunk --dry-run --explain --file examples/trunk.jncli
```

说明区分已经回读验证、仅预演、无需变更和等待确认。撤销及其预览会标明对应的变更行。`--json --explain` 在各文件中增加 `events` 数组，只记录行号、固定操作分类、状态、计划步数、风险及关联行号。计划步数不等于实际执行步数，预演被丢弃后仍可查看先前记录。仅需最终结果时可省略本选项。

**一份脚本能在两种模拟器上都通过吗？** 使用 `--vendor both`，同时指定这批文件用哪种语法。每次预检只接受一个 `--vendor` 和一个 `--syntax`，避免后面的参数覆盖先前的检查范围。以下两条命令分别演示思科和华为输入。

```sh
jncli preflight --vendor both --syntax cisco --require-change --explain --file examples/compare/ios.jncli
jncli preflight --vendor both --syntax huawei --dry-run --require-change --file examples/compare/vrp.jncli
```

同一拼写的路径只读取一次。双目标预检和比对都区分路径的大小写，以免在区分大小写的目录里漏掉另一份文件。程序把同一份内容分别交给独立的 Cisco 和 Huawei 模拟器。只有在两个目标都通过的脚本才计入总通过数。某个文件或目标失败时仍会检查其余项，最终返回 1。使用 `--json` 时，`passed` 是两边均通过的文件数，`total` 是提交的文件数，`targets` 按 Cisco、Huawei 顺序给出各自的明细。`--require-change` 要求每份脚本在每个目标上都留下净变化。

双目标预检按 JN-SIM-4 的固定端口序号映射，例如 `Gi0/1` 对应 `GE0/0/1`。管理口仍受保护。两个目标都通过只能说明脚本分别满足检查条件，目标的默认配置可能不同。若要比对两份不同语法脚本的最终配置，请使用 `compare`。

**试一次只有一个目标能通过的预演。** [第一份脚本](examples/dual-preflight/before.jncli)先创建 VLAN 10，把端口 1 改成 Trunk，再设默认 VLAN。两个模拟器对新 Trunk 的初始放行列表有不同设定。华为模拟器尚未放行 10，第 8 行会返回 E3004。思科模拟器已允许 10。

```sh
jncli preflight --vendor both --syntax cisco --dry-run --explain --file examples/dual-preflight/before.jncli
jncli preflight --vendor both --syntax cisco --dry-run --explain --file examples/dual-preflight/after.jncli
```

第一条命令会按设计返回 1。[修正脚本](examples/dual-preflight/after.jncli)在设置默认 VLAN 前先放行 10，第二条命令返回 0。查看第 8 行的说明，思科模拟器显示“无需变更”，华为模拟器显示“仅预演”。两次均不写入设备。

`preflight` 允许重复指定 `--file`。各组文件按参数顺序合并，合计最多 32 份。

打开项目文件夹，在终端运行以下任一行。每次调用只启动一个程序。每个文件从独立的模拟器开始，即使第一份文件报错也会检查后面的文件。

```sh
jncli preflight --vendor huawei --syntax cisco --file examples/cisco-to-huawei.jncli examples/diagnostic.jncli
jncli preflight --vendor cisco --syntax huawei --file examples/huawei-to-cisco.jncli examples/routing.jncli
jncli preflight --vendor huawei --syntax cisco --trunk --dry-run --json --file examples/trunk.jncli examples/trunk-batches.jncli
```

第一行故意包含一个错误。结果应为 `1/2`，第 2 份文件的第 4 行返回 E1003。行号从 1 开始，包含注释和空行。其余两个示例均应通过。

默认在临时模拟器中执行并回读，适合含 `:verify` 或 `:rollback` 的练习。若脚本需要人工确认，检查在对应行以 E7003 停止。用 `--dry-run` 可检查含高风险变更的累计预演，此时 `:verify` 和 `:rollback` 不适用。仅通过模拟检查无法确认真实设备上的效果。

每次最多 32 个 UTF-8 文件，每份最多 256 KiB、512 条命令，每行命令最多 1024 个字符。允许设备命令、查询、预演查看和基本练习操作。交互帮助、切换会话、注入故障、手动确认和恢复点命令会被拒绝。退出后若还有命令，会报告第一条未执行命令的行号。

**要确认脚本确实改了配置**，可以增加 `--require-change`。例如检查放行列表的预演结果。

```sh
jncli preflight --vendor huawei --syntax cisco --trunk --dry-run --require-change --file examples/trunk.jncli
```

每个文件独立判断。单纯查询、改完又撤销或丢弃全部预演，都会报告没有净变化并返回 1。选项开启后，JSON 的 `changed_from_start` 分别用 `true`、`false`、`null` 表示最终有变化、无变化和脚本失败无法判断。`reason` 区分 `no_net_change` 与 `script_failed`。`changes` 仍统计发生过的前向变更。默认检查仍允许查询和回滚练习。

报告按文件顺序编号，不回显路径、命令、配置或确认码。`--json` 的 `files` 记录通过与否、首个错误码和行号、命令数、变更数、前向步骤数、无需变更数、撤销数和高风险行号。变更数包含随后撤销的操作。全部通过退出码为 0，任何文件未通过返回 1，命令行参数错误返回 2。

### 如何核对华为地址摘要

原表带 VPN 列时，使用思科语法查看也会在最后显示 `VPN (VRP)`。它保留华为提供的字段，不推断 Cisco VRF，也不把 `--` 替换为默认网络。原表没有给出 VPN 列时，不会添加这一列。

如果设备返回列顺序异常的表头、表内残缺行或无法核对的续页，交互查询会提示清单不完整。用 `:raw` 查看脱敏原文。对分页回显的处理要求见[回显检查](docs/replay.md)。

### 开发测试时减少程序启动次数

要检查交替使用两种语法后的连续变更和恢复，在已安装当前版本的环境中运行 `python -I .github/scripts/verify_mixed.py --cases 32`。每组包含 24 次操作，检查点恢复后再开始下一组。每一步都用独立计算的预期配置核对。遇到问题按输出提示追加 `--first 编号 --cases 1` 即可重跑该组。`--minutes 5` 可在同一进程持续练习 5 分钟，最长 40 分钟。测试只使用临时模拟器。

快速检查用 `jncli check`。多个脚本可放进同一条 `jncli preflight` 命令，VLAN 和 Trunk 检查也可合并。无需让后台进程常驻。若使用外部工具的沙盒，沙盒的初始化和权限请求由外部工具决定，JuiceNetCLI 无法替它处理系统授权。

开发人员可参考[测试与发布说明](CONTRIBUTING.md)复查合并运行的结果，或在隔离环境中进行限时恢复测试。普通练习不需要运行这些开发检查。

### 进入练习后无法输入

在 Windows 内置终端里，上下键可以浏览历史，按下键回到当前草稿时会恢复刚才的文字和光标。Home、End 跳到行首和行尾。把光标放在某个单词中间按 Tab 时，补全会保留后面的参数，遇到不匹配的拼写只提示候选。

Windows 默认使用内置输入，避免可选组件在创建异步事件循环时卡住。若主动选择增强输入后在第一条命令前停住，可以重新打开终端，运行 `jncli start --basic-terminal`。其他平台的基础终端优先使用 readline。`--basic-terminal` 与 `--enhanced-terminal` 只能选一个，仅本次运行生效，不需要管理员权限。

使用解压版时，在对应文件夹的 PowerShell 中运行 `.\JuiceNetCLI.cmd --basic-terminal` 即可，不需要事先安装 `jncli`。加上 `--lang en` 可以切换到英文菜单。启动器先检查项目内的 `.venv` 能否运行 Python 3.11 或更高版本，失效时再尝试 `python` 和 `py -3`。它不会删除或重建已有的虚拟环境。

也可用 `jncli simulate --vendor huawei --syntax cisco --basic-terminal` 直接开始练习。`connect` 同样接受这个选项，连接仍限只读。脚本和管道输入原本就不会启动交互组件。该选项只选择输入方式，不改变系统权限或沙盒设置。

### 一次撤销整段练习

运行 `jncli simulate --vendor huawei --syntax cisco --ephemeral`，逐行输入下面的命令。

```text
:checkpoint
enable
configure terminal
vlan 25
name Blue
exit
interface GE0/0/1
switchport access vlan 25
:checkpoint status
:restore preview
```

预览会显示恢复时的净变化，并列出三步操作。先把端口移回 VLAN 1，再撤销命名，最后删除 VLAN 25。预览不会修改配置。确认后，紧接着输入屏幕上显示的 `:restore` 加六位确认码。成功时显示 `3/3`，回到用户视图，可输入 `:verify` 复查。若不想执行，输入其他命令即可让确认码失效。单独输入 `:restore` 也只会预览。

每个可写模拟会话可保留一个恢复点，可重复使用。`:checkpoint clear` 仅清除标记。普通 `:rollback` 仍只撤销最近一次变更。超过 32 次未撤销的变更、单步撤销越过起点或关闭会话，恢复点都会失效。未执行的计划、重复设置相同值和查询不占用名额。

每次恢复先检查完整记录、当前配置和能力，再按相反顺序逐项执行和回读。恢复中途出错会停止并报告已验证的步数，之前成功撤销的项目保持原样。遇到未知状态请先检查模拟配置。SSH、只读和预演会话均不能执行恢复。此功能不会替换程序版本或更改真实设备。

### 实验中常见的边界

**试一次无法直接转换的命令。** 启动 `jncli simulate --vendor huawei --syntax cisco --dry-run`，在交互窗口逐行输入以下内容。

```text
enable
configure terminal
interface GE0/0/3
ip address 198.51.100.1 255.255.255.0
standby 0 ip 198.51.100.254
:alternative
```

出现 E3001 符合预期。`:alternative` 会指出虚拟地址在预演的直连网段内，是否被占用仍未知。组号 0 也不能直接用作 VRRP 的 VRID。评估不会生成确认码。下一条设备输入会清除本次说明，脚本则会在 E3001 处停止。

- 在 SSH 只读会话中输入 `:new cisco` 或 `:new huawei` 可进入独立的可写模拟器，沿用当前输入语法。用 `:sessions` 查看编号，`:use 1` 可切回最初的 SSH 会话。模拟变更只保存在内存中，不能提交到 SSH 设备。
- 从模拟会话执行 `:new` 会保留 `--read-only`、`--dry-run` 和 `--manual` 设置。请先核对会话摘要中的目标和写入权限。
- 如果模拟会话意外断开，剩余会话不会自动接管下一条命令。输入 `:sessions` 核对列表，再用 `:use 1` 等命令明确选择。重新选择前只允许查看列表、选会话或退出。主动 `:disconnect` 仍会回到其他会话。
- Cisco 全局、接口和 VLAN 视图下可用 `do show vlan` 或 `do show ip interface brief` 查询。`do` 只接受已有的 `show` 查询。若刷新后当前 SSH 接口已无法确认，会退回全局视图。
- Access 口绑定其他 VLAN 后，需先显式恢复到 VLAN 1 才能切换为 Trunk。已配置的 Trunk 暂不支持切回 Access。移除当前 PVID 时请先检查 W3002 和对端设置。
- 删除静态路由前，先用 `do show ip route`（思科配置视图）或 `display ip routing-table` 核对前缀和下一跳。前缀存在但下一跳不一致会报 E3004。前缀已经不存在时，重复删除无需变更。
- 关闭三层接口或更改已有地址前，可以输入 `:route-impact`。例如运行 `jncli simulate --vendor cisco --syntax huawei --file examples/routing.jncli --ephemeral`，会列出经过第三个端口的 `203.0.113.0/24 via 198.51.100.2`。只要仍有静态路由依赖该端口，模拟器就会阻止此类变更。它不会自动删除路由。这里仅检查本地直连下一跳，不判断真实流量。
- `:rollback preview` 不消耗撤销记录。执行 `:rollback` 时会重新检查权限、能力和快照。若回滚失败或状态无法确认，应停止变更并检查实际状态。
- 恢复带名称的 VLAN 时，程序会先重建，再确认 VLAN 仍为空名且位于正确视图，最后才恢复原名。若途中已有其他修改，程序会保留该修改并停止写入。

## 5　授权设备的只读 SSH

### 根据所在视图查看可用操作

连上设备后，终端会按输入语法提示 `sh ver` 和 `sh ip int br`，或 `dis ver` 和 `dis ip int br`。以下操作都在本地完成。

| 输入 | 可以看到什么 |
| --- | --- |
| `:device info` | 目标系统、当前输入语法、所在视图和读写范围 |
| `:help` | 当前视图的查询示例、下一步和可用管理命令 |
| `?` 或 `sh ip ?` | 可选的下一词。支持补全的终端还可按 Tab |
| `:plan` 或 `:diff` | 最近一次仍有效的只读预览 |
| `:sessions` | 当前会话列表。`:new cisco` 和 `:new huawei` 会创建本地模拟器 |
| `:disconnect` 或 `:exit` | 断开当前会话或退出整个工作区 |

SSH 提示里不列出模拟器专用的执行确认、回滚或故障注入。进入本地配置视图后，Cisco 查询示例自动加 `do`。帮助中的 `<port>` 要替换为实际端口，`<id>` 要替换为编号。能看到提示也要核实目标账号有权读取相关回显。

### 从命令行查询后退出

已获授权、已核对 SSH 主机密钥并备妥公钥认证后，在终端运行。将地址和账号替换为实际值。

```sh
jncli connect vrp.example.net -u operator --target huawei -c "sh ver" -c "sh ip int br"
jncli connect ios.example.net -u operator --target cisco -c "dis ver" -c "dis ip int br"
```

每个 `-c`（或 `--command`）写一条查询，可以重复。`--target` 必填。只查版本时，只执行一次版本命令。如果第一条查询是接口摘要，程序先核对版本，再查接口。程序不显示交互菜单，不读取标准输入。需要脚本中的视图切换或其他本地命令时，请单独用 `--file`。

在 Cisco 语法下查询配置时，写 `-c enable -c "show running-config"`。`enable` 和 `disable` 仅改变本地视图，不能改变设备权限。整批命令必须至少包含一个查询。无效输入会在连接前报告序号。设备拒绝、分页或接口摘要不完整时返回非零退出码，不继续后面的查询。已输出的结果仅代表相应查询。

本机 eNSP 交互终端可用 `sh ip int ?` 加回车查看下一词。Windows 控制台还能用 Tab 补全、上下键调回无筛选查询。[查看操作示例](docs/ensp-connect.md#在控制台补全命令)。

### 精确查询一个接口的 IP 摘要

```sh
jncli connect vrp.example.net -u operator --target huawei -c "sh ip int Vlan10 br"
jncli connect ios.example.net -u operator --target cisco -c "dis ip int Vlanif 10"
```

在[本机 eNSP 终端](docs/ensp-connect.md)也可直接输入引号中的命令。使用 [Cisco 的接口名加 brief 写法](https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9500/software/release/16-6/command_reference/b_166_9500_cr.pdf#page=139) 或[华为的指定接口写法](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_wlan/en/content/wlan/23_edesk_failed_to_ping_the_gateway/edesk_failed_to_ping_the_gateway_edesk004.html)。这里只提供 IP 摘要中的地址和状态，不返回详细 IP 统计。

只向设备发送原有的 IP 摘要命令，检查整张表后在本地匹配唯一一行。`Vlan10` 可匹配 `Vlanif10`，不会选中 `Vlanif100`。`Gi0/1` 与 `GE0/0/1` 的编号不同。接口不存在或无法唯一匹配时报告 E4002，不退回整表。SSH 和模拟器的 `:raw` 只显示选中的数据行。

可以用 `--json`，此时 `filter` 为 `interface`，`total` 仍是完整记录数。`--expect-file`、`--verify-only` 和 `:changes` 均针对完整的 IP 摘要。不能再加 `| include` 或 `| exclude`。

### 连接前检查翻译

`jncli translate` 可在本机检查一次只读批量操作。指定目标，按顺序输入 `-c`，无需地址、账号或工程。所有命令都能解析才会展示预计的查询序列。`--target ensp` 只接受本机 eNSP 支持的查询。`--target huawei` 和 `--target cisco` 使用 SSH 的批量查询规则。

```text
jncli translate --target huawei -c "sh ip int br | inc down"
jncli translate --target cisco -c "dis ip int br" -c "dis ip rou 192.0.2.30"
jncli translate --target ensp -c "sh ver" -c "dis ip int br" --json
```

第一行会列出 `display version`、`display ip interface brief`，同时标记包含筛选在本机执行。版本核验占第一个设备查询。第一条读取本身查版本时复用这次查询。`enable` 与 `disable` 只改变本地视图。

输出 `--json` 时，`commands` 是固定设备查询，`steps` 每项对应一条输入。`command_index` 和 `native_index` 均从 1 开始，纯本地操作的 `native_index` 为 `null`。`local` 列出本地操作类型，不包含参数值。`reads_config` 标明是否会读取完整配置。失败时 `ok=false`，两个数组均为空，`error` 给出错误码与出错序号。

翻译只覆盖普通只读批量输入的语法与操作顺序。真实连接遇到身份不符、权限不足或回显无法核验会提前结束。请勿将输出用作配置脚本。

### 按接口名或状态筛选

**终端宽度**　IP 接口摘要会按当前控制台宽度缩短列间距。仍放不下时，每个接口的字段分行显示。长字段保留原值，特别窄的窗口中仍可能自然折行。每次查询都会重新读取窗口大小。筛选先匹配整条记录，窗口宽度不影响筛选结果。重定向到文件时沿用固定间距。脚本读取字段可使用 [JSON](#给巡检脚本返回-json)。

在连接后的终端直接输入下面的命令。前两行用 Cisco 语法，后两行用华为语法。

```text
sh ip int br | include down
show ip interface brief | exc unassigned
dis ip int br | inc Vlan
display ip interface brief | exclude down
```

用 `-c` 时给整个查询加引号，例如 `-c "sh ip int br | inc down"`。这样管道符才会交给 JuiceNetCLI 处理。

IP 接口摘要的筛选适用于 SSH、本机 eNSP 实时控制台和内置模拟器。SSH 和模拟器另支持链路状态总览筛选。先按输入语法显示列，再匹配接口行。`include` 保留包含文字的行，`exclude` 保留其余行。`inc` 和 `exc` 为简写。大小写敏感，连续空白按一个空格处理。表头始终保留，`0/3` 表示 3 行中没有符合条件的行。

[Cisco 命令参考](https://www.cisco.com/c/en/us/td/docs/ios-xml/ios/fundamentals/command/Cisco_IOS_Configuration_Fundamentals_Command_Reference/show_through_show_fm_summary.html)中的原生筛选支持正则表达式。JuiceNetCLI 仅在本地匹配字面文本。例如 `up(s)` 和 `192.0.2.` 中的括号和点都按原字符匹配。不能串接多个管道。SSH 的 `:raw` 仍可查看完整的脱敏回显。筛选不会改变设备上的命令或会话中的端口清单。

### 对比两次 IP 接口查询

在同一会话中先查一次，稍后重新查询。输入 `:changes`，程序就会比较最近两张完整的 IP 接口摘要。SSH 和模拟器要用本会话的语法。本机 eNSP 交互控制台默认可以混用两种语法。

```text
sh ip int br
sh ip int br | inc down
:changes
```

`+` 表示新出现，`-` 表示本次未见，`~` 表示同名端口字段变化。对比先于本地筛选，两次查询的行顺序可以不同。名称只忽略大小写。PHY 和 Protocol 显示状态变化，IP 地址和 VPN 不显示前后值。最多显示 20 项明细。模拟器比较的是两次查询到的本地快照。

`:changes` 不轮询设备。`:changes clear` 清除本会话的对比记录。SSH 遇到不完整的表、无有效表头、摘要读取失败或断线时需重新收集两次。跨会话核对请使用[独立清单](#实时核对独立清单)。

### 统计最近一张完整 IP 接口表

输入 `sh ip int br` 或 `dis ip int br` 后输入 `:stats`。程序在本地统计最近一次完整 IP 接口表。这里的“最近一次”指查询时看到的状态。要刷新统计，请再次执行查询。

即使先前只查看了一个接口或匹配了部分行，`:stats` 也统计筛选前的整表。管理关闭已包含在物理 down 内。`:changes pin` 不会固定统计，`:changes clear` 则会清空统计依据。批量查询如需对筛选后的结果计数，使用 [`--stats-only`](#只取接口计数)。模拟器显示管理启用和关闭数量，链路状态未知。

### 固定一次读数，持续核对接口变化

需要跨越多次查询与同一张表对照时，在第一份 IP 接口摘要后输入 `:changes pin`。后续可多次查询，输入 `:changes` 时会标明“固定基准”。

```text
sh ip int br
:changes pin
sh ip int br | inc down
:changes
sh ip int br
:changes
:changes unpin
```

华为语法下把查询换成 `dis ip int br`。固定的始终是筛选前的完整记录。重复固定不会覆盖旧表。解除后恢复相邻两次对比。`:changes clear` 清除全部对比记录，断线或 IP 摘要无法核实时也会清空。该基准只用于同一会话内查看变化，跨会话验收仍应使用独立来源的 `--expect-file`。

### 查到某个 IPv4 地址的路由

```sh
jncli connect vrp.example.net -u operator --target huawei -c "sh ip ro 198.51.100.7"
jncli connect ios.example.net -u operator --target cisco -c "dis ip rou 198.51.100.7"
```

沿用 [Cisco 目的地址查询](https://www.cisco.com/c/en/us/td/docs/routers/sdwan/command/iosxe/qualified-cli-command-reference-guide/m-troubleshooting-commands.pdf#page=163) 和[华为目的地址查询](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_security/en/content/security/02_edesk_multi-interface_internet_connect_failed/edesk_multi-interface_internet_connect_failed_edesk003.html)的输入。对端只收到原有的 `display ip routing-table` 或 `show ip route`。JuiceNetCLI 读取整表，在本地查找覆盖该地址的最长前缀。比如有默认路由、`198.51.100.0/24` 和 `198.51.100.128/25` 时，查询 `198.51.100.7` 选中 /24，查询 `198.51.100.130` 选中 /25。

命中同一前缀的路径会一起显示，`:raw` 只显示它们的原始数据行。读数沿用[华为 Public 表](https://info.support.huawei.com/info-finder/encyclopedia/en/Router.html)中的优先级和开销，或 [Cisco 表](https://www.cisco.com/c/en/us/support/docs/ip/routing-information-protocol-rip/16448-default.pdf#page=9)中的管理距离和度量，未知字段显示 `?`。括号内保留原协议名，方括号内保留原厂标记。原生整表命令仍可单独使用。

这只说明**当前回显列出了哪些路径**。IOS 等回显可能缺失一条完整记录而无法被发现。程序不会探测地址，也不验证下一跳、转发或负载分担。解析未支持、声明的统计矛盾或表内没有匹配时会停止。这一查询不支持 JSON、本机 eNSP 或管道筛选。模拟器只在已配置静态路由中查找，不会补推直连网络。

### 按成员筛选 VLAN 摘要

```sh
jncli connect vrp.example.net -u operator --target huawei -c enable -c "sh vl br | inc down"
jncli connect ios.example.net -u operator --target cisco -c "dis vl br | inc Gi0/7"
```

[Cisco 的 `show vlan brief`](https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9300/software/release/17-17/command_reference/b_1717_9300_cr/vlan_commands.html) 和[华为的 `display vlan brief`](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_wlan/en/content/wlan/01_terminal_network_slow/edesk_sta_rate_is_slow_edesk014.html) 在这里都从现有的 `display vlan` 或 `show vlan` 回显提取成员。华为回显带有标签和链路状态时，`TG:GE0/0/7(down)` 表示该端口带标签且报告为 down，`UT` 表示无标签。Cisco 主表通常没有这两项。`?` 表示未知，`-` 表示没有列出端口。

先检查整张主表，再将同一 VLAN 的端口合并为一条记录。`include` 和 `exclude` 区分大小写，按字面匹配整条记录。`Gi0/7` 也会匹配 `Gi0/70`。命中一个成员会显示同一 VLAN 下列出的其他成员。交互会话中 `:raw` 保留筛选前的全部成员行，不含附表。原生整表可用 `show vlan` 或 `display vlan` 单独查询。

本机 eNSP 控制台不支持 VLAN 查询。模拟器仅显示本地快照，`(T)` 表示模拟 Trunk。

### 按编号查看 VLAN 成员

```sh
jncli connect vrp.example.net -u operator --target huawei -c "sh vlan id 10"
jncli connect ios.example.net -u operator --target cisco -c "dis vlan 10"
```

输入一个 1–4094 的十进制编号。交互会话中也可在 Cisco 配置视图输入 `do sh vl id 10`。程序向华为发送 `display vlan`，向 Cisco 发送 `show vlan`，在本地精确选出 VLAN 10。`:raw` 只显示选中记录及其续行。模拟器从本地快照取值。本机 eNSP 控制台不支持本项。

在 [Cisco 主表](https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9300/software/release/17-17/command_reference/b_1717_9300_cr/vlan_commands.html) 中读取名称、状态和列出的端口。[华为含 Type 的主表](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_s/en/content/s/06_edesk_VLAN_Cannot_Communicate/edesk_VLAN_Cannot_Communicate_edesk003.html)和[省略 Type 的主表](https://info.support.huawei.com/storage/docs/en-us/dorado-6.1.0/hypermetro-userguide-file/aa_nas_044.html)中，TG 和 UT 分别显示为 `tagged` 和 `untagged`，括号内的 U 和 D 显示为 `up` 和 `down`。`?` 表示未知。请勿据此推断 Access、Trunk、PVID 或实际通信能力。表中未列出端口也不能排除端口承载该 VLAN。

遇到未知行、重复编号、同一 VLAN 下的重复端口或未找到指定编号时会报 E4002。表中没有总数时，程序无法发现整行缺失。成员表不支持 `--json`、`--verify-only` 或 `| include`。

### 一次查看多个端口的链路状态

排查暂时不通的端口，可先筛出含 `down` 的行，再按完整编号查单个接口。在 SSH 会话里操作华为时，先输入 `enable` 进入本地 Cisco 特权视图，然后输入 `sh int stat | inc down`。操作 Cisco 时直接输入 `dis int br | inc down`。

```powershell
jncli connect vrp.example.net --target huawei -u operator -c enable -c "sh int stat | inc down"
jncli connect ios.example.net --target cisco -u operator -c "dis int br | inc down"
```

完整命令分别为 `show interfaces status` 和 `display interface brief`。去掉管道可查看所有识别到的行。`Status` 或 `PHY` 显示链路状态，`Protocol` 单列协议状态。华为格式的 `*down` 表示管理关闭。回显提供原因或 VRP ifindex 时另列，缺失项显示 `?`。

请确认账户获准读取所有接口详情。SSH 仍只执行固定的 `display interface` 或 `show interfaces`。`:raw` 可看筛选前识别出的原生状态行。状态摘录的数量只统计可识别的接口，不能用来证明资产清单完整。模拟器只有本地 `Admin` 状态。本机 eNSP 实时控制台、JSON 和清单核对继续使用 `sh ip int br` 或 `dis ip int br`。

原生命令参考 [Cisco show interfaces status](https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9400/software/release/17-16/command_reference/b_1716_9400_cr/interface_and_hardware_commands.html) 和[华为 display interface brief](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_ce/en/content/ce/04_edesk_dc_failed_to_set_up_a_stack/edesk_dc_failed_to_set_up_a_stack_edesk004.html)。JuiceNetCLI 不补写未知的 VLAN、速率或双工数据。

### 用熟悉的端口简称进入接口视图

先查一次 IP 接口摘要，再使用目标设备上的完整编号。每一步都可在连接后的终端输入。以下示例假设华为上有 `GE0/0/1`，Cisco 上有 `GigabitEthernet0/1`。

| 操作 | 用 Cisco 语法查华为 | 用华为语法查 Cisco |
| --- | --- | --- |
| 读取端口名 | `sh ip int br` | `dis ip int br` |
| 进入本地配置视图 | `enable`，再输入 `conf t` | `system-view` |
| 查看可选接口 | `int Gi0/0/?` | `int GE0/?` |
| 选中接口 | `int Gi0/0/1` | `int GE0/1` |
| 确认实际接口名 | `:device info` | `:device info` |
| 返回上层 | `exit` | `quit` |

视图切换、补全和 `:device info` 都在本地进行，不会改动设备。用 `do sh ip int br` 或 `dis ip int br` 可在配置视图重新读取清单。程序只为带有效表头且通过检查的摘要建立别名，不会替换槽位编号。筛选不影响完整的候选集合。若表不可靠或当前端口消失，会返回本地全局配置视图。IP 摘要可能不包含二层端口，仍可按已知编号直接查询单个接口的状态或配置。

### 查看已经选中的接口

在接口视图中，可用 `:interface status` 查看该端口的链路与协议状态，用 `:interface config` 查看该端口的配置。用华为语法时也可以输入 `display this` 或 `dis th`。输入 `:device info` 可核实当前接口名。

例如，用华为语法连接 Cisco 后，在终端逐行输入下列命令。将编号改为设备上实际存在的端口。

```text
dis ip int br
system-view
interface GE0/1
display this
:raw
:interface status
quit
```

请先确认权限。配置查询会从 SSH 设备读取整份当前配置，状态查询会读取全部接口详情。程序在本地选取一个接口，`:raw` 也只保留这次选中的配置字段或状态行。模拟器显示本地快照。单独的 `-c` 和本机 eNSP 控制台没有当前接口视图。

[华为接口视图示例](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_security/en/content/security/15_edesk_traffic_restrictions_failed/edesk_traffic_restrictions_failed_edesk003.html)演示了 `display this`。JuiceNetCLI 只支持在接口视图使用它。

### 预览当前 Access 口的 VLAN 调整

仅限已授权的 SSH 只读会话。以下两列表示两个独立会话。先核对接口编号，并将 40 换成已有 VLAN 的编号。

| 操作 | 在华为上用 Cisco 语法 | 在 Cisco 上用华为语法 |
| --- | --- | --- |
| 获取完整 IP 摘要 | `sh ip int br` | `dis ip int br` |
| 进入本地视图 | `enable`，再输入 `conf t` | `sys` |
| 选择接口 | `int Gi0/0/7` | `int GE0/7` |
| 读取明确配置 | `:interface config` | `dis this` |
| 紧接着读完整成员摘要 | `do sh vl br` | `dis vl br` |
| 在本机预览 | `switchport access vlan 40` | `port default vlan 40` |
| 再看结果 | `:plan` | `:diff` |

配置和摘要查询会读取设备整表。要求无地址、无已知 VPN 的千兆物理口，配置中明确写出 Access 模式、当前 VLAN 和管理状态。端口必须恰好在当前 VLAN 列出一次。华为表中端口还须为无标签成员，链路状态与 IP 摘要一致。目标 VLAN 须已列出。Cisco 表中的当前和目标 VLAN 都要是 active。

例如当前 VLAN 是 20，目标为 40，华为预览会显示 `port default vlan 40`。若相同则显示 `∅`。预览不会再查询、创建 VLAN 或发送配置，也不会给出确认码。再次预览前需重新读取接口配置和 VLAN 摘要。切换会话或视图、再次查询或断线会清除已有依据。不能据此判断管理路径或业务切换是否安全。

### 预览当前 Access 口的管理启停

SSH 始终只读。只有经授权并且满足以下条件时，才可在本地查看目标语法的候选命令。

1. 先查 IP 接口摘要，再按完整编号进入接口视图。须有可靠表头，端口为无地址、无已知 VPN 的千兆物理口。
2. 输入 `:interface config`。使用华为语法时也可以输入 `display this`。设备需要明确报告 Access 模式和管理启停，且与 IP 摘要一致。缺失的默认值不参与推断。
3. 输入下面的一条命令。预览只计算一次。可用 `:plan`、`:diff` 再看结果。再次预览前请重新读当前接口配置。

| 所需管理状态 | 用 Cisco 语法查华为 | 用华为语法查 Cisco |
| --- | --- | --- |
| 启用 | `no shutdown` → `undo shutdown` | `undo shutdown` → `no shutdown` |
| 关闭 | `shutdown` → `shutdown` | `shutdown` → `shutdown` |

若已是所需管理状态，候选命令为 `∅`。预览不会额外发送查询，不会写设备，不提供 `:apply` 确认码。改变视图、重新读取或断线会使先前依据失效。管理状态无法证明链路会恢复，也无法确定业务或管理流量是否经过该端口。

原生命令参考 [Cisco 接口管理](https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9300/software/release/17-15/configuration_guide/int_hw/b_1715_int_and_hw_9300_cg.pdf#page=47)与[华为接口启停检查](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_security/en/content/security/05_edesk_optical_port_connect_failed/edesk_optical_port_connect_failed_edesk003.html)。

### 按端口核对链路状态

查华为接口 `GigabitEthernet0/0/7` 时输入 `sh int Gi0/0/7`。查 Cisco 接口 `GigabitEthernet0/7` 时输入 `dis int GE0/7`。请使用目标设备真实的数字编号。

```powershell
jncli connect vrp.example.net -u operator --target huawei -c "show interfaces Gi0/0/7"
jncli connect ios.example.net -u operator --target cisco -c "display interface GE0/7"
```

输出将物理状态和线路协议状态分开。下面是华为接口使用 Cisco 栏目显示的合成示例。

```text
GigabitEthernet0/0/7 is up, line protocol is down
  VRP ifindex: 14
```

需要获准读取完整接口详情。SSH 只发送固定的 `display interface` 或 `show interfaces`，在本机按接口类型和完整编号匹配。仅保留可识别的状态行，`:raw` 也限于这些行。没有匹配、同一编号匹配多次、状态行残缺或出现分页时会停止。不会假定接口别名可用于不同槽位。

此用法只核对选定接口的状态。要读原生计数器等详情，请省略接口参数，并妥善保管整台设备的输出。模拟器只能显示本地管理状态和配置。本机 eNSP 实时控制台不支持这项查询。

回显格式参考 [Cisco 交换机端口状态](https://www.cisco.com/c/en/us/support/docs/switches/catalyst-6500-series-switches/12027-53.html)、[华为物理和线路协议状态](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_s/en/content/s/50_edesk_arp_fail_to_learn/edesk_arp_fail_to_learn_edesk001.html)和[华为含 ifindex 的接口状态](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_ce/en/content/ce/02_edesk_dc_trunk_down/edesk_dc_trunk_down_edesk001.html)。

### 只看一个接口的配置

SSH 登录账号必须有权读取整份当前配置。下面的命令分别用 Cisco 习惯查华为的 `GigabitEthernet0/0/1`，用华为习惯查 Cisco 的 `GigabitEthernet0/1`。

```powershell
jncli connect vrp.example.net -u operator --target huawei -c "enable" -c "sh run int Gi0/0/1"
jncli connect ios.example.net -u operator --target cisco -c "dis cur int GE0/1"
```

连接后也可以直接输入 [Cisco 的接口查询](https://www.cisco.com/c/en/us/td/docs/switches/lan/catalyst9400/software/release/17-6/command_reference/b_176_9400_cr/system_management_commands.pdf#page=192) `show running-config interface GigabitEthernet0/0/1`，或[华为的接口查询](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_ar/cn/content/ar/17_edesk_ospf_peer_status_abnormal/edesk_ospf_peer_status_abnormal_edesk004.html) `display current-configuration interface GigabitEthernet 0/1`。Cisco 命令需要本地特权视图。在配置视图使用 `do show running-config interface …`。

- 用设备上的实际编号。`Gi`、`Gig`、`GE` 和 `GigabitEthernet` 可互换，另支持 `Vlan` 与 `Vlanif`、`Lo` 与 `Loopback`。`Gi0/1` 不会匹配 `GE0/0/1` 或 `Gi0/1.10`。
- JuiceNetCLI 只向 SSH 设备发已有的完整配置查询，按设备原生接口名匹配，在本地选出一个片段。不会把接口名拼进设备命令。`:raw` 也只保留这个接口通过白名单的字段。
- 片段可能只含接口名。缺少某字段不能证明设备使用了默认值。找不到唯一声明或结构有歧义时报告 E4002。此功能适用于 SSH 和内置模拟器。

#### 按输入语法读配置

例如在华为设备上查 `sh run int Gi0/0/1`，下表列出几个独立的字段示例。输入华为命令查 Cisco 时，常用字段按相反方向转换。键入 `:raw` 可核对同一个接口的原生配置片段。

| 华为设备的字段 | 用 Cisco 语法查询时显示 |
| --- | --- |
| `port link-type access` | `switchport mode access` |
| `port default vlan 27` | `switchport access vlan 27` |
| `undo shutdown` | `no shutdown` |
| `ip address 198.51.100.1 24` | `ip address 198.51.100.1 255.255.255.0` |
| `port trunk allow-pass vlan 20 to 23` | `switchport trunk allowed vlan add 20-23` |
| `port trunk pvid vlan 20` | `PVID 20 · Native VLAN ?` |

只读对照保留设备的实际接口名。读取 Cisco 的整份允许列表时，例如 `switchport trunk allowed vlan 20-23,100`，华为语法下显示 `VLAN = 20 to 23 100`。单独的添加、删除仍按原动作显示。只有 Native VLAN 值时，PVID 标成未知。请另行核实实际转发和报文标签行为。

识别到重复赋值或无法可靠转换的字段时，整段以白名单过滤后的原生格式显示。设备没有报告的默认值不会自动补全。**这些内容用于查阅，不可作为变更脚本。**

### 只取接口计数

批量巡检只需统计时使用 `--stats-only`。下例分别用 Cisco 语法查华为、用华为语法查 Cisco。

```text
jncli connect vrp.example.net -u operator --target huawei -c "sh ip int br" --stats-only
jncli connect ios.example.net -u operator --target cisco -c "dis ip int br | inc down" --stats-only
jncli ensp-connect "D:\Lab\Branch.topo" --node Edge7 -c "sh ver" -c "sh ip int br" --stats-only
```

确认退出码为 0 且 `ok=true` 后，逐项读取 `results`。`command_index` 从 1 开始，对应原来的 `-c` 顺序。版本命令不单独返回结果。`total` 是验证过的整表行数，`selected` 是实际选中的行数。其他数字只统计选中行。

| 字段 | 含义 |
| --- | --- |
| `physical.up` / `physical.down` | 物理状态。管理关闭已计入 down |
| `protocol.up` / `protocol.down` | 协议状态。`up(s)` 等带标记的 up 归入 up |
| `admin_down` | 物理列中带 `*down` 或 `administratively down` 的行数 |
| `unassigned` | 未分配 IPv4 地址的接口数 |

`| inc down` 匹配整行中的文字，可能命中协议列或其他字段。只看物理 down 时，直接读取未筛选结果的 `physical.down`。筛选为空时计数为 0。查询失败时 `ok=false` 且 `results` 是空数组。此模式不接受 `--json`、`--verify-only` 或 `--expect-file`，至少要有一条 IP 接口摘要。

### 给巡检脚本返回 JSON

在 `-c` 查询后加 `--json`。两个方向以及本机 eNSP 都使用同一组字段。

```powershell
jncli connect vrp.example.net -u operator --target huawei -c "sh ver" -c "sh ip int br | inc down" --json
jncli connect ios.example.net -u operator --target cisco -c "dis ver" -c "dis ip int br" --json
```

仅支持版本和 IP 接口摘要。程序校验完整表格，即使筛选后只剩一行。成功时标准输出只有一行 JSON，包含 `schema_version`、`version`、`transport`、`ok`、`device`、`results` 和 `error`。`device` 来自同次连接的版本核验。`results` 按 `-c` 顺序排列，内部身份查询不占序号。

| 接口摘要中的字段 | 含义 |
| --- | --- |
| `syntax`、`native_command` | 输入语法和对应的设备原生命令 |
| `total`、`filter` | 筛选前总数和本地筛选方式。无筛选时为 `null` |
| `interfaces` | 匹配的接口。无匹配时是空数组 |
| `name`、`address`、`prefix_length` | 设备接口名、IPv4 地址和实际观察到的前缀长度。未分配地址或缺失掩码用 `null` |
| `physical`、`protocol`、`vpn` | 设备报告的状态和 VPN 字段。保留 `*down`、`up(s)` 等标记 |

以下示例只查一条接口摘要。先检查进程退出码，再使用结果。

```powershell
$data = jncli connect vrp.example.net -u operator --target huawei -c "sh ip int br" --json
if ($LASTEXITCODE -ne 0) { throw "查询失败 $data" }
($data | ConvertFrom-Json).results[0].interfaces | Format-Table name,address,physical,protocol
```

输入命令无效或设备检查失败时返回 1，`ok=false`，`device=null`，`results=[]`。`error` 仅标明阶段、错误码和从 1 开始的命令编号。参数用法错误返回 2，说明在标准错误中。**结果中包含真实接口和地址信息，请按设备资料保管。**

### 实时核对独立清单

希望巡检脚本遇到变化就停下时，给实时查询加 `--expect-file`。先从授权运维记录独立确认型号、版本和完整接口清单。路径和地址请替换成实际值。

**只看核对结论**　使用 `--verify-only`，终端不列出型号、版本值、接口名、地址或 VPN。

```powershell
jncli ensp-connect "D:\Lab\Branch.topo" --node Edge7 -c "sh ip int br | inc down" --verify-only --expect-file .\huawei-expect.json
jncli connect vrp.example.net --target huawei -u operator -c "sh ip int br" --verify-only --expect-file .\huawei-expect.json
jncli connect ios.example.net --target cisco -u operator -c "dis ip int br" --verify-only --expect-file .\cisco-expect.json
```

成功时显示核对次数、每张完整表的接口数，以及每次筛选命中的行数。即使命中 0 行也会核对整张表。失败时标准输出为空，标准错误标出阶段、错误码和可用的命令编号。例如 `清单 #2 · 回显 #4 · address` 表示清单中第二项的地址和回显中第四条记录不一致。接口顺序可以不同。两处序号都从 1 开始。

**需要接口明细和机器可读报告**　使用 `--json`。

```powershell
jncli ensp-connect "D:\Lab\Branch.topo" --node Edge7 -c "sh ip int br | inc down" --json --expect-file .\huawei-expect.json
jncli connect vrp.example.net -u operator --target huawei -c "sh ip int br" --json --expect-file .\huawei-expect.json
jncli connect ios.example.net -u operator --target cisco -c "dis ip int br" --json --expect-file .\cisco-expect.json
```

同一张表中，`GE0/0/1` 与 `GigabitEthernet0/0/1` 会被判定为重复端口。清单和设备回显之间仍需保持原始名称一致，忽略大小写。请使用设备实际回显的名字。

清单按**实际设备**的字段填写，与操作者输入的语法无关。参见[独立清单格式](docs/replay.md#准备独立清单)和[华为合成示例](examples/vrp-console/huawei-expect.json)。下面是一个只含一个接口的 Cisco 合成示例。

```json
{
  "schema_version": 1,
  "vendor": "cisco",
  "model": "C9200L",
  "os_version": "IOS XE 17.9.1",
  "interfaces": [
    {"name": "Vlan10", "address": "192.0.2.1", "physical": "up", "protocol": "up", "vpn": null}
  ]
}
```

使用可信的本地 UTF-8 文件，最多 2 MiB。华为清单可加 `vrp_software_version` 独立核对软件数字，例如 `"5.130"`。地址无分配时填 `"unassigned"`，实际带掩码的地址要保留掩码。实时清单不接受 `config` 和 `version_page_lines`。成功查询产生的 JSON 是巡检报告，请单独保留独立参考文件。

- `--json` 与 `--verify-only` 必须二选一，且至少有一条 `-c` 查询 IP 接口摘要。无效命令和文件会在连接前被拒绝。
- 身份核对失败时停止，不再查询接口。每次摘要都先比较整张表，再按筛选条件显示。顺序变化不影响匹配。
- 通过时退出码为 0。JSON 中的 `verification.checks` 表示核对过的完整表数量，`verification.interfaces` 是每张表的接口数。`vrp_software_version_checked` 指明是否独立核对了软件数字。
- 不匹配时退出码为 1，错误为 E6001。JSON 模式清空 `device` 和 `results`。`verification` 只列出差异字段、数量和从 1 开始的位置。`expected_index` 指参考清单中的位置，`observed_index` 指原始接口表中的位置。详细差异最多 20 项。

### 交互会话

仅在已获授权的隔离实验环境中使用。先通过独立可信渠道核对主机指纹并准备 known_hosts。使用 OpenSSH 支持的密钥或 agent 身份，项目不接收或保存密码。

`--target` 填对端设备的厂商。指定 `huawei` 时，程序只发 `display version` 核对目标，然后接受 Cisco 命令。指定 `cisco` 时只发 `show version`，然后接受华为命令。厂商、机箱型号或系统版本无法确认时连接停止。接口摘要和当前配置按需读取。连接同一台设备时可用 `--syntax native` 选择其原生语法，也可用 `:syntax cisco` 或 `:syntax huawei` 切换输入语法。

| 在华为设备上输入 Cisco 命令 | 在 Cisco 设备上输入华为命令 |
| --- | --- |
| `show version` | `display version` |
| `show ip interface brief` | `display ip interface brief` |
| `show interfaces` | `display interface` |
| `show vlan` | `display vlan` |
| `show ip route` | `display ip routing-table` |
| `show running-config` | `display current-configuration` |

表中两列互为目标命令。IP 摘要按输入语法显示，Cisco 输出没有提供掩码时，华为格式以 `/?` 标记未知。其他输出保留原生格式和现有过滤。查询配置前请确认只读账号具有权限。Cisco 输入的 `enable` 仅改变本地命令视图，不向对端申请提权。未指定 `--target` 时沿用自动识别和启动时读取接口与配置的流程。

```sh
jncli connect 192.0.2.10 --user operator --target huawei --dry-run
jncli connect 192.0.2.20 --user operator --target cisco --known-hosts ./known_hosts
jncli connect 192.0.2.10 --syntax native --known-hosts ./known_hosts
jncli devices list
jncli capabilities --vendor huawei
```

地址是文档示例，替换为你的实验设备。命令行 `capabilities` 展示模拟能力，真实查询证据见会话内的 `:capabilities`。客户端要求目标支持 SSH exec。每次查询独立建立连接，启动时先探测版本，再读取 IP 接口摘要和设备名。对只提供交互式 shell 或需要分页应答的设备暂不保证可用。

真实设备不开放写入，即使没有指定 `--dry-run`。能从配置白名单识别唯一现有设备名时可预览改名。可在满足条件时预览当前接口的[管理启停](#预览当前-access-口的管理启停)或 [Access VLAN 调整](#预览当前-access-口的-vlan-调整)。其他配置会被拒绝。未实现在线提权、真实回滚、配置保存、许可证和硬件资源全量发现。配置回显仅保留有限白名单字段。不要把模拟验证状态当作设备选型建议。

**核对华为版本时**，可用 `:device info` 查看本次 SSH 连接识别到的产品版本和软件数字，例如 `VRP V200R009C01SPC012` 和 `5.130`。在批量 JSON 中查看 `device.os_version` 和 `device.vrp_software_version`。程序只提取明确的软件标识。旧格式仅有完整的带后缀版本时，软件数字为 `null`。即使产品版本没变，软件数字与初次观察不一致也会触发 E2005。

**意外断线时**，交互窗口会停在 `SSH OFFLINE`。程序不会自动切到另一个窗口，也不会继续处理设备命令。用 `:device info` 查看原连接地址，确认无误后输入 `:reconnect`。重连沿用原来的登录设置与主机密钥检查，先核对厂商、型号、系统版本和已观察到的 VRP 软件数字。指定 `--target` 的连接只复查版本，接口和配置仍按需读取。自动探测模式还会重新读取接口和设备名。重连成功后仍是只读模式，从用户视图开始。不再使用旧结果。若核对失败，请先查明原因。输入 `:disconnect` 可关闭这个会话。

核对时会保留型号和软件版本的完整后缀，例如 `C9200L/ALT` 和 `5.0SPC100`。无法可靠识别或发现不一致时，重连会在读取接口和配置前停止，返回 E2005。断线那条错误保留上次确认的型号和版本，已断开的会话不再沿用这些信息。

若设备确实升级或已换机，先独立核实目标和主机指纹，再新建连接。相同的型号和版本不代表同一台硬件。批处理遇到连接错误会停止并返回 1，不会执行后面的重连命令。

IP 摘要中若发现残缺、重复或无法识别状态的接口行，交互模式会显示 E4002 和 `inventory UNKNOWN`。可用 `:raw` 对照脱敏回显。通过 `--file` 或管道显式查询地址摘要时，如结果为空或不完整，脚本会报 E4002 并以状态码 1 停止。启动时的可选清单探测失败仍允许其他可用的只读查询。即使所有行都能解析，IP 摘要也可能没有列出全部二层端口。

数据目录默认是用户主目录下的 `.juicenetcli`，可通过 `JNCLI_HOME` 调整。`--ephemeral` 使用内存日志。审计范围和保留策略见 [SECURITY.md](SECURITY.md)。

## 6　离线检查脱敏回显

想一次核对两个厂商，打开解压后的项目目录并运行 `jncli replay-suite examples/replay`。没有用 pip 安装时，可以在源码根目录运行以下命令。

```powershell
Push-Location .\src
python -m juicenetcli replay-suite ..\examples\replay
Pop-Location
```

内置样本应通过 4/4 项。每个厂商都检查普通、分页两种接口摘要，同时核对版本、配置和独立清单。要检查自己的脱敏样本或导出 JSON，请看[批量回放说明](docs/replay.md)。此结果不能代替实机验收。

单次 `replay` 的 `--version-file`、`--brief-file`、`--config-file` 和 `--expect-file` 各自只能指定一次。重复提供同一类输入会在读取任何文件前停止，退出码为 2。

**在华为 eNSP 中复制了带提示符的回显时**，将 `display version` 和 `display ip interface brief` 分别保存为两份脱敏文本，保留各自的命令行和查询结束时单独一行的 `<设备名>`。可以先在项目根目录试用以下合成样本。

```sh
jncli replay --vendor huawei --vrp-console --version-file examples/vrp-console/huawei-version.txt --brief-file examples/vrp-console/huawei-brief.txt --expect-file examples/vrp-console/huawei-expect.json
```

预期 `ok`、`console_prompts_matched`、`status_counts_checked` 和 `comparison.ok` 都是 `true`，共 2 个接口。提示符相同只能排除部分复制错误，仍须独立确认设备和接口范围。详见[华为控制台采集步骤](docs/replay.md#华为控制台回显)。

`jncli replay` 从本地文件检查版本标识、IP 接口摘要和可选的配置片段。加上 `--expect-file` 可与独立清单比对，发现漏报的接口、字段变化和配置差异。它不会启动 SSH、写入审计库或显示原始配置。在项目根目录试用以下两组合成样本。

```sh
jncli replay --vendor cisco --version-file examples/replay/cisco-version.txt --brief-file examples/replay/cisco-brief.txt --config-file examples/replay/cisco-config.txt --expect-file examples/replay/cisco-expect.json
jncli replay --vendor huawei --version-file examples/replay/huawei-version.txt --brief-file examples/replay/huawei-brief.txt --config-file examples/replay/huawei-config.txt --expect-file examples/replay/huawei-expect.json
```

| 输入 | Cisco IOS | Huawei VRP |
| --- | --- | --- |
| `--version-file` | `show version` | `display version` |
| `--brief-file` | `show ip interface brief` | `display ip interface brief` |
| `--config-file`（可省略） | 包含 `hostname` 的脱敏片段 | 包含 `sysname` 的脱敏片段 |
| `--expect-file`（可省略） | [IOS 独立清单](examples/replay/cisco-expect.json) | [VRP 独立清单](examples/replay/huawei-expect.json) |

**接口摘要分成了几页？** 在上面的命令中加上 `--paged-brief`，把对应的 `-brief.txt` 换成 [cisco-paged.txt](examples/replay/cisco-paged.txt) 或 [huawei-paged.txt](examples/replay/huawei-paged.txt)。这个模式必须提供 `--expect-file`。两个样本都应报告 2 页、2 个接口。详见[多页样本与漏页检查](docs/replay.md)。SSH 在线查询遇到翻页提示会停止，不会自动按键。

每个文件使用 UTF-8，最大 2 MiB。请只使用已授权、已脱敏的样本。建议将自有样本放在 Git 忽略的 `captures/` 目录。示例文件随源码分发，安装 wheel 后可以直接指定自己的文件路径。

每一条 Trunk 放行命令应在一行内完整出现。发现紧随命令的数字或范围续行会报告 `invalid_config_line`，不会把前半行当成完整清单。全局静态路由、批量 VLAN 声明会结束当前接口段。之后若缺少新的接口声明，端口配置会触发 `missing_interface`。

结果为一行 JSON。通过返回 0，检查失败返回 1，参数用法错误返回 2。

- 厂商须符合 `--vendor`，型号与版本须可识别，至少要有一个有效接口且没有可疑数据行。若提供配置片段，还要识别到唯一设备名。
- 华为交换机请保留 VRP 软件版本行和带 `uptime` 的机箱型号行，包括 `Quidway` 等前缀。清单的 `model` 填写完整型号，例如 `S5700-28C-HI`。只写产品系列会造成比对差异。
- 请保留华为摘要开头的四行接口状态统计。程序会核对 Physical 和 Protocol 的 UP、DOWN 数量，全部一致时报告 `status_counts_checked: true`。出现矛盾时返回 E4002。没有统计行也没有独立清单时，仅凭剩余接口无法发现整行缺失。
- 若华为 Physical 列含 `*down`、`^down` 或 `!down`，请在独立清单中原样保留。三者都计入物理 DOWN 总数，具体标记不同仍会报告差异。
- 提供清单时还要求型号、系统版本、接口集合和各字段与独立记录相符。提供配置片段时，逐行核对按白名单保留的配置。`comparison.missing`、`unexpected`、`changed` 分别是缺失、多出和字段有变化的接口数。详见[清单格式和排查示例](docs/replay.md)。

失败时先看 `stage` 和 `error_code`。`interfaces` 是可解析接口数，`skipped` 是被拒绝的行数，`rejected_lines` 列出前 20 个异常行号，从 1 开始。检查在首个失败阶段停止，后续字段可能为空。离线结果仅覆盖提供的样本和清单，不能证明硬件兼容或实际转发正常。

**想定位清单差异时**，在带 `--expect-file` 的 `replay` 命令末尾加 `--explain`，或运行 `jncli replay-suite examples/replay --explain`。例如 [华为分页样本](examples/replay/huawei-paged.txt)中，第二个接口在第 2 页、文件第 5 行。它的字段与清单不一致时，报告会同时给出这两个位置。详见[差异定位](docs/replay.md#定位差异所在的原始行)。

## 7　参与开发

在项目根目录操作。只使用模拟器可以跳过本节。Windows PowerShell 沿用安装源码时创建的虚拟环境。

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,terminal]"
.\.venv\Scripts\python.exe -m ruff check src tests .github/scripts
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m build
```

在 macOS 或 Linux 上，先激活项目虚拟环境。

```sh
python -m pip install -e ".[dev,terminal]"
python -m ruff check src tests .github/scripts
python -m pytest -q
python -m build
```

只安装核心后也可运行标准库测试。Windows 使用 `.\.venv\Scripts\python.exe -m unittest discover -s tests`，其他平台在已激活的环境中使用 `python -m unittest discover -s tests`。默认不连接网络设备。请阅读[贡献指南](CONTRIBUTING.md)。未支持的路由协议、ACL、AAA、NETCONF、Console 和代理部署列在[路线图](docs/roadmap.md)中。
