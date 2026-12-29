# 找回以前的 JuiceNetCLI

## 没有网络时切换版本

从 v0.12.0 开始，每次发布都会同时提供全版本合集。需要 Python 3.11 或更高版本，不需要 Git。建议把合集与同一发布页的 `SHA256SUMS.txt` 保存在一起。

1. 在[版本列表](https://github.com/DDjuicee/JuiceNetCLI/releases)打开最新的预览版，下载以 `-history.zip` 结尾的文件。
2. 解压到一个新的短路径目录。打开最外层的 `README.txt`，按版本号或功能找到要用的文件夹。
3. 在对应文件夹中双击 `JuiceNetCLI.cmd`。例如，回到第一版可打开 `v0.1.0`，第一版使用英文菜单。打开其他版本前先退出当前程序。

合集包含截至打包时的所有编号版本。各版本保留原始代码及当时的使用说明，旧问题也会随之保留。请只在隔离环境使用。下载校验可以在 Windows PowerShell 中用 `Get-FileHash -Algorithm SHA256` 后接文件路径，将得到的值和校验文件中同名条目逐字符核对。若不一致，请勿运行。

发布前会逐一核对版本变更、标签和文件内容。发布后会重新下载校验文件、ZIP 和 Git 备份，在独立目录核对并启动各版本，验证双向模拟查询。此检查不包含真实设备，也不模拟 Windows 用户双击操作。

从 v0.18.0 开始，发布页还单独提供经过测试的通用 wheel。想回到先前安装版时，从所需版本页面下载对应的 `.whl` 和 `SHA256SUMS.txt`，核对文件后装入新的虚拟环境。Windows 任务还会在含中文和空格的临时路径解压单版 ZIP 及合集，分别通过命令行启动本版菜单并核对演示恢复结果。合集仍提供各版本的源码及说明。更早的版本可以直接从 ZIP 运行。

## Windows 上使用旧版

1. 打开 [GitHub 版本列表](https://github.com/DDjuicee/JuiceNetCLI/releases)，按功能名称选择版本。预览版标有 Pre-release。
2. 在该版本的 Assets 下下载文件名以 `JuiceNetCLI-v` 开头的 ZIP，解压到一个新文件夹。保留当前版本的文件夹。
3. 双击新文件夹中的 `JuiceNetCLI.cmd`，核对菜单第一行的版本号。需要 Python 3.11 或更高版本。以后要换回来，打开原文件夹即可。
4. 从 v0.8.0 起，在菜单选 6 做离线自检，确认显示 `6/6 项通过`。更早的版本可用菜单 1 和 2 检查两个方向的模拟演示。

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
