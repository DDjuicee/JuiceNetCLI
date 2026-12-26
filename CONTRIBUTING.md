# 参与 JuiceNetCLI 开发

作者 DDjuice 尚未确定开源许可证。发布贡献前请先与作者确认授权和接收方式。请勿提交设备镜像、厂商专有代码、真实配置、访问令牌、密钥或用户数据。

## 本地验证

使用 Python 3.11 以上版本，在项目根目录执行。

```sh
python -m pip install -e ".[dev,terminal]"
python -m pytest -q
python -m unittest discover -s tests
python -m ruff check src tests
python -m build
```

完全离线时可使用 wheel。直接从源码运行标准库测试时，把 PYTHONPATH 指向 src，PowerShell 可使用 `$env:PYTHONPATH = (Resolve-Path .\src).Path`。

## 修改规则

1. 说明输入语法、设备类型、视图、前置状态、预期语义和风险。附公开厂商文档或经授权脱敏的回放。
2. 先增加测试。对双向命令分别检查解析结果、目标命令及最终规范化配置。至少增加一个失败案例，验证未越权、未错误宣告成功。
3. 未知功能默认拒绝。新增差量操作要测试重复执行、部分失败、并发变化和回滚。禁止把模拟器期望值直接作为实际配置。
4. 更新兼容矩阵和变更记录。区分已实现、模拟验证、人工回放和真实硬件验证。
5. 后续硬件测试放在独立目录并标记 pytest.mark.hardware。未获得目标与变更授权之前不得执行。默认测试和 CI 不得访问真实设备。
