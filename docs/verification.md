# JuiceNetCLI 0.1.0 本地验收

2026-12-26 · Windows · Python 3.12.16 · 未发布

## 运行结果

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
.\.venv\Scripts\python.exe -I -m unittest discover -s tests -v
.\.venv\Scripts\jncli.exe simulate --vendor huawei --syntax cisco --file examples/cisco-to-huawei.jncli --ephemeral
.\.venv\Scripts\juicenetcli.exe simulate --vendor cisco --syntax huawei --file examples/huawei-to-cisco.jncli --ephemeral
```

测试按解析、模拟设备、规划、会话、SSH、恢复、终端、兼容矩阵和打包拆分。终端脚本遇错返回非零退出码。使用 UTF-8 读取重定向输出，避免旧版 Windows 控制台按本地代码页误读。

## 保留项

- 复查修复后，本机已安装 pytest 与 prompt_toolkit，并用 unittest / pytest 重跑。Ruff 与多平台 CI 以当时网络和远端运行结果为准。
- 没有真实授权设备、回显样本或受控维护窗口。接口权限、硬件平台、许可证、链路连通、真实命令接受度、真实写入和回滚均未验证。
- 开源许可证、公开发布、真实型号支持承诺和后续优先级由 DDjuice 确认。原始 0.1.0 树保留在标签 `v0.1.0`。
