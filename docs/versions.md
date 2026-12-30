# 找回以前的 JuiceNetCLI

## 没有网络时切换版本

从 v0.12.0 开始，每次发布都会同时提供全版本合集。需要 Python 3.11 或更高版本，不需要 Git。建议把合集与同一发布页的 `SHA256SUMS.txt` 保存在一起。

1. 在[版本列表](https://github.com/DDjuicee/JuiceNetCLI/releases)打开最新的预览版，下载以 `-history.zip` 结尾的文件。
2. 完整解压到一个新的短路径目录。自 v0.23.0 合集起，双击最外层的 `Versions.cmd`，按功能输入编号，或输入版本号，例如 `v0.18.3`。编号会随新版本增加而变化，长期记录请用版本号。也可运行 `python -I -B -S -X utf8 versions.py`。
3. 看到“已核对版本和源码”后，使用所选版本的离线菜单。选 `v0.1.0` 会直接进入模拟会话，输入 `show vlan` 查询，输入 `:exit` 退出。想切换时，退出后重新打开选择器。更早发布的合集可参考最外层 `README.txt`，在目标文件夹中双击 `JuiceNetCLI.cmd`。

选择器按合集内的清单核对所选版本的 Python 源文件，把通过检查的模块复制到临时目录，再核对程序返回的版本号。检查失败会停止，不会调用本机已安装的 JuiceNetCLI。临时目录在正常退出时清理。清单可以发现解压不完整和目录混用，不能证明压缩包来源。下载后应先核对整个 ZIP 的校验值。选择器只启动模拟练习，保留历史代码原貌。

合集包含截至打包时的所有编号版本。各版本保留原始代码及当时的使用说明，旧问题也会随之保留。请只在隔离环境使用。下载校验可以在 Windows PowerShell 中用 `Get-FileHash -Algorithm SHA256` 后接文件路径，将得到的值和校验文件中同名条目逐字符核对。若不一致，请勿运行。

发布前会逐一核对版本变更、标签和文件内容。发布后会重新下载校验文件、ZIP 和 Git 备份，在独立目录核对并启动各版本，验证双向模拟查询。从 v0.23.2 的合集开始，Windows 任务还会逐版用 `Versions.cmd` 选择历史版本。首版运行 VLAN 查询，早期版本核对菜单，从 v0.8.0 起核对 `6/6` 自检结果。此检查通过命令行启动，不模拟鼠标双击，也不包含真实设备。

从 v0.18.0 开始，发布页还单独提供经过测试的通用 wheel。想回到先前安装版时，从所需版本页面下载对应的 `.whl` 和 `SHA256SUMS.txt`，核对文件后装入新的虚拟环境。Windows 任务还会在含中文和空格的临时路径解压单版 ZIP 及合集，分别通过命令行启动本版菜单并核对演示恢复结果。合集仍提供各版本的源码及说明。更早的版本可以直接从 ZIP 运行。

## Windows 上使用旧版

**恢复首版 v0.1.0** 时，请按上节说明用最新合集里的 `Versions.cmd` 输入 `v0.1.0`。首版只有 Git 标签，未单独发布下载包。合集选择器会打开临时模拟会话，结束后不会写入审计文件。首版原始启动菜单与后续版本不同。

**从 v0.2.0 开始**，也可以单独下载所需版本。

1. 打开 [GitHub 版本列表](https://github.com/DDjuicee/JuiceNetCLI/releases)，按功能名称选择版本。预览版标有 Pre-release。
2. 在 Assets 下选择 `JuiceNetCLI-vX.Y.Z.zip`，将 X.Y.Z 换为要使用的版本号。解压到新文件夹并保留当前版本。名称以 `-history.zip` 结尾的是多版本合集，启动入口见上节。
3. 双击新文件夹中的 `JuiceNetCLI.cmd`，核对菜单第一行的版本号。需要 Python 3.11 或更高版本。以后要换回来，打开原文件夹即可。
4. 从 v0.8.0 起，在菜单选 6 做离线自检，确认显示 `6/6`。v0.2.0 到 v0.7.0 可用菜单 1 和 2 检查两个方向的模拟演示。

从 v0.24.0 起，选 9 还能核对当前 Python 中可见的安装记录。用 ZIP 打开历史版本时，程序可能提示已安装的版本不同。先看菜单首行，确认正在运行的版本。要避免多个版本互相影响，可在新的虚拟环境中安装指定版本的 wheel，再运行 `jncli doctor --require-metadata`。

从 v0.24.1 起，Windows 启动器发现程序模块缺失或大小为零时会提示重新解压。请保留原来的文件夹，完整解压到另一个目录。若仍提示有缺失，请核对 ZIP 的 SHA-256 后再试。

从 v0.25.6 开始，合集里的 `Versions.cmd` 会检查 `versions.py` 和 `versions.json` 是否存在且非空。出现 `Missing history files` 时，请重新核对下载并完整解压，避免把不同版本的文件拼在一起。

想在不同版本里找回熟悉的功能时，优先记住版本号。以下菜单编号仅在对应版本及已保留该项的后续版本中可用。

| 想做的事 | 最早提供该菜单的版本 | 菜单编号 |
| --- | --- | --- |
| 看一次操作中途失败后怎样恢复 | `v0.25.0` | 10 |
| 对照两套命令在不同目标上的结果 | `v0.26.2` | 11 |
| 逐步练习用思科命令预演华为 Trunk | `v0.32.0` | 12 |
| 逐步练习用华为命令预演思科 Trunk | `v0.32.0` | 13 |
| 看一份脚本为什么只通过一边，再预演修正 | `v0.33.2` | 14 |
| 核对华为 eNSP 的两份脱敏回显与独立清单 | `v0.39.0` | 15 |

选择菜单 15 时，请准备本机实验文件夹的完整路径。用历史合集试跑合成样本时，指定所选版本下的 `examples\vrp-console` 目录。参阅[菜单操作步骤](replay.md#从菜单选择文件夹)。

如果某个会话还有计划等待确认，从 `v0.32.1` 起可用 `:sessions` 查找标记为 `[待确认]` 的编号，再用 `:use 编号` 切回去。退出模拟器会丢失当前练习进度。

如果使用 wheel，建议把每版安装到各自的 `.venv-X.Y.Z` 目录。Windows 在下载目录中运行 `.\.venv-X.Y.Z\Scripts\jncli.exe --version` 核对版本号，再将 `--version` 换成 `start`。切换版本只需改用另一个目录的程序，无需卸载。wheel 不含 ZIP 中的 Windows 启动器或示例目录。

切换的是程序代码，不会撤销设备上的配置或还原本地审计数据。模拟练习退出后不会保存进度。

## 按提交找回未单独编号的历史版本

原始版本的标签仍是 [v0.1.0](https://github.com/DDjuicee/JuiceNetCLI/tree/v0.1.0)。在开始逐功能编号前，下面这些工作也保留在提交历史里。早期版本的菜单和命令可能不同，程序显示的版本号都为 0.1.0。

| 历史功能 | 对应代码 |
| --- | --- |
| 首轮故障恢复修复 | [8a8a410](https://github.com/DDjuicee/JuiceNetCLI/tree/8a8a410dfa295c33104a0fb4c193fd5eae031206) |
| 回滚预览与只读查询改进 | [1422963](https://github.com/DDjuicee/JuiceNetCLI/tree/1422963f25af96fd866cfa42e2a6e30bbd7e3fd7) |
| 模拟会话隔离 | [c58dee1](https://github.com/DDjuicee/JuiceNetCLI/tree/c58dee107f14bd97475ef362a6fc50f4c03c0c0b) |
| 离线回放 | [475b9be](https://github.com/DDjuicee/JuiceNetCLI/tree/475b9be79b867d56f1d94fc74d4895fc3bdfaa22) |
| 独立清单比对 | [95f5f90](https://github.com/DDjuicee/JuiceNetCLI/tree/95f5f9064edeecd6719244acffb2653457dc3e0c) |

## 开发时恢复

下列示例会创建一个独立工作目录。把 `v0.2.0` 换成目标标签，也可以把 `refs/tags/v0.2.0` 整段换成目标提交的完整编号。

```sh
git fetch origin --tags
git worktree add --detach ../JuiceNetCLI-v0.2.0 refs/tags/v0.2.0
```

未联网时，可用该版下载页的 `.bundle` 文件在空目录旁恢复。先按同页的 `SHA256SUMS.txt` 核对下载文件，再执行以下命令。

```sh
git clone --branch v0.2.0 JuiceNetCLI-v0.2.0.bundle restored-v0.2.0
git -C restored-v0.2.0 fsck --full
```

从 v0.12.0 开始，单个 Git 备份包含截至该版本的全部发布标签。例如，即使没有网络，也能从 v0.12.0 的备份取出 v0.9.1。确认目标目录还不存在后再运行下面的命令。

```sh
git clone --branch v0.9.1 JuiceNetCLI-v0.12.0.bundle restored-v0.9.1
git -C restored-v0.9.1 fsck --full
```

在独立目录中运行 `python -m pip install .` 时请使用独立的虚拟环境，避免替换当前版本。如果需要把某个旧功能恢复到开发分支，在最新代码上创建还原提交，使用新的版本号并重新验证。保留所有已发布标签与旧提交。
