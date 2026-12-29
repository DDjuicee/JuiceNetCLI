# 参与 JuiceNetCLI 开发

作者 DDjuice 尚未确定开源许可证。发布贡献前请先与作者确认授权和接收方式。请勿提交设备镜像、厂商专有代码、真实配置、访问令牌、密钥或用户数据。

## 每个功能独立发布

1. 每次只交付一个可独立使用和撤回的功能。更新 `pyproject.toml`、`src/juicenetcli/__init__.py`、README 和兼容矩阵，新增功能递增次版本，单独修复递增补丁版本。
2. 在 CHANGELOG 顶部新增 `## X.Y.Z · 功能名称`，写明用户能看到的变化。为这个功能单独运行测试并提交到 `review-fixes`。
3. GitHub Actions 在 Windows 和 Ubuntu 的 8 个测试组合通过后执行发布任务。只有该分支的版本号相对上个已发布版本递增，才会新建对应的 `vX.Y.Z` 标签和 GitHub 预览版。候选版本若在打标签前未通过检查，可在同一未发布版本上继续提交修复。标签指向最终通过检查的提交。拉取请求不发布。
4. 核对标签指向本次提交，确认单版 ZIP、全版本合集、Git 备份和校验文件均可用。确认当前版和前一版的下载恢复以及全版本合集的逐版验证通过后再继续下一版。若发布中断，重新运行原提交的失败任务。不得强推、移动旧标签或用新的文件覆盖旧版。需要撤回时参考[版本恢复说明](docs/versions.md)。

## 本地验证

使用 Python 3.11 以上版本，在项目根目录执行。

```sh
python -m pip install -e ".[dev,terminal]"
python -m pytest -q
python -m unittest discover -s tests
python -m ruff check src tests .github/scripts
python -m build
```

完全离线时可使用 wheel。直接从源码运行标准库测试时，把 PYTHONPATH 指向 src，PowerShell 可使用 `$env:PYTHONPATH = (Resolve-Path .\src).Path`。

## 修改规则

1. 说明输入语法、设备类型、视图、前置状态、预期语义和风险。附公开厂商文档或经授权脱敏的回放。
2. 先增加测试。对双向命令分别检查解析结果、目标命令及最终规范化配置。至少增加一个失败案例，验证未越权、未错误宣告成功。
3. 未知功能默认拒绝。新增差量操作要测试重复执行、部分失败、并发变化和回滚。禁止把模拟器期望值直接作为实际配置。
4. 更新兼容矩阵和变更记录。区分已实现、模拟验证、人工回放和真实硬件验证。
5. 后续硬件测试放在独立目录并标记 pytest.mark.hardware。未获得目标与变更授权之前不得执行。默认测试和 CI 不得访问真实设备。
