# JuiceNetCLI 0.1.0 本地验收

2026-12-27 · Windows · Python 3.12.16 · 本地工作区

## 2026-12-27　补充验证 `token-lab`

在会话隔离修复的基础上，新增一项双向模拟测试和两个命令行子用例。Ruff 通过，unittest 和 pytest 均通过 83 项测试，pytest 另列 6 个子用例。

- 两种输入语法下均能写入 `description token-lab`，在计划、差异、接口与配置查询中查看，并回滚到空描述。
- `token=…`、`token-lab=…`、附带值的 `token-lab` 和其他 `token-` 前缀不享受例外。拒绝后保持原配置，命令行回显、历史和调试信息中未出现测试值。
- SSH 合成回放中，普通接口行里的 `token-lab` 仍触发脱敏。未接触真实设备。

## 2026-12-27　会话隔离与描述标签

本轮以 `1422963` 为基线。Ruff 检查通过，unittest 和 pytest 均通过同一组 82 项测试，pytest 另列 4 个敏感描述子用例。以下四项是本轮新增的回归测试。

| 场景 | 实测结果 |
| --- | --- |
| SSH 会话新建实验 | 合成回放中分别用 `:new cisco` 和 `:new huawei` 创建独立的可写模拟器。两边都能创建 VLAN 10 并回读。切回原 SSH 会话后仍拒绝配置，整个实验未向传输层发送新命令 |
| 模拟器新建实验 | 预演会话仅修改候选状态，手动会话保留待确认计划。原有只读继承测试继续通过 |
| 描述标签 | `description snmp-server-lab` 可写入和回读，在计划、差异和接口查询中可见。带团体字或令牌的输入被拦截，历史和诊断不含测试值 |
| SSH 原生输出 | 模拟器的标签显示规则不用于任意 SSH 回显。合成接口行和 `:raw` 均保持脱敏 |

## 2026-12-26　第二轮复验

复查修复后的基线有 59 项测试。下表记录本轮改动后的结果。仅使用内存模拟器和合成 SSH 回放。

| 检查 | 结果 |
| --- | --- |
| unittest 与 pytest | 两个运行器均通过同一组 78 项测试。pytest 另列出 4 个敏感描述子用例 |
| Ruff 与依赖 | `ruff check src tests` 通过。开发环境和全新 wheel 环境的 `pip check` 均通过 |
| 回滚 | 覆盖审计持续不可用、逆序预览、权限撤回、证据变为 UNKNOWN、快照变化、失败和中断后禁写 |
| 终端 | 用 prompt_toolkit 管道输入检查补全、历史脱敏和 Ctrl+Z。覆盖只读会话切换和 Cisco 配置视图查询 |
| SSH | 合成测试覆盖识别前后超时、VPN 列、状态标记、残缺行、分页拒绝、旧清单失效、配置横幅过滤和设备名冲突 |
| 构建 | 使用本地构建依赖离线构建 sdist，再从 sdist 构建 wheel。包内 16 个 Python 模块与源码逐字节一致，简介与新文案一致 |
| 隔离安装 | 在新虚拟环境离线安装 wheel，移除 PYTHONPATH 后在项目外运行两个入口和两个方向的内置演示。未创建持久审计文件 |
| 示例 | 使用隔离环境运行全部 6 个源码脚本。5 个成功退出，诊断脚本按预期报 E1003 并返回 1 |

远端 [GitHub Actions 第 5 次运行](https://github.com/DDjuicee/JuiceNetCLI/actions/runs/52035804173) 验证了提交 [`1422963`](https://github.com/DDjuicee/JuiceNetCLI/commit/1422963f25af96fd866cfa42e2a6e30bbd7e3fd7)。Windows、Ubuntu 与 Python 3.11–3.14 的 8 种组合全部通过，包含 Ruff、重装 wheel 和项目目录外演示。该运行的范围截至 `1422963`，不包含上面的 4 项新测试。

## 上一轮记录

| 检查 | 结果 |
| --- | --- |
| 源码标准库测试 | 59 项通过 |
| 本地 wheel 离线安装 | 通过，虚拟环境 pip check 未报告依赖问题 |
| 已安装环境标准库测试 | 59 项通过，CLI 子进程回归测试显式使用项目源码 |
| 项目目录外启动两个入口 | 均打印 JuiceNetCLI 0.1.0，导入位置为虚拟环境 site-packages |
| Cisco IOS → 华为模拟器 | VLAN 10，端口 GigabitEthernet0/0/1，已回读 |
| Huawei VRP → Cisco 模拟器 | VLAN 20，端口 GigabitEthernet0/1，已回读 |
| Trunk 替换预演 | 10、20、30 → 10、40，预演后实际集合仍为 10、20、30 |
| 故障回归 | 覆盖拒绝第二步、逆操作失败、回执丢失、读回不符、授权撤回及并发变更 |
| Windows 控制台 | 实测 Tab 补全、缩写、VLAN 配置、查询、:verify 与退出 |
| SSH | 合成传输回放和进程参数检查通过。真实设备未连接 |

## 如何重跑

先按 README 安装。Windows 可直接在根目录使用以下命令。

```powershell
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -I -m unittest discover -s tests -v
.\.venv\Scripts\jncli.exe demo
.\.venv\Scripts\juicenetcli.exe demo --vendor cisco
.\.venv\Scripts\jncli.exe simulate --vendor huawei --syntax cisco --file examples/cisco-to-huawei.jncli --ephemeral
.\.venv\Scripts\juicenetcli.exe simulate --vendor cisco --syntax huawei --file examples/huawei-to-cisco.jncli --ephemeral
```

测试按解析、模拟设备、规划、会话、SSH、恢复、终端、兼容矩阵和打包拆分。终端脚本遇错返回非零退出码。使用 UTF-8 读取重定向输出，避免旧版 Windows 控制台按本地代码页误读。

## 保留项

- 没有真实授权设备、回显样本或受控维护窗口。接口权限、硬件平台、许可证、链路连通、真实命令接受度、真实写入和回滚均未验证。
- 开源许可证、软件包发布、真实型号支持承诺和后续优先级由 DDjuice 确认。原始 0.1.0 树保留在标签 `v0.1.0`。

### 首次授权实验室只读验收清单（待执行）

| 项目 | 需要保留的脱敏证据 |
| --- | --- |
| 实验范围 | 授权记录编号、日期、隔离环境、平台型号与版本、只读权限、指纹核验结果。不要记录密钥或登录凭据 |
| 传输 | 是否支持 SSH exec、超时和分页情况。若需交互应答或提权，记录限制并终止该项 |
| 识别与摘要 | 对照实验人员确认的设备信息，逐行核对端口名、掩码、Physical、Protocol 和 VPN 列。记录未解析行数和缺失接口 |
| 配置投影 | 核对唯一设备名、Trunk 和地址字段。确认横幅、凭据、自由文本没有出现在投影中 |
| 结论 | 每项单列通过、失败或未测。保留去标识化最小样本用于回归。只读结果不得作为写入、回滚或转发认证 |
