# 用独立清单核对只读回显

只检查文本能否解析时，一份少了最后一行的接口摘要也可能通过。`jncli replay --expect-file` 会把每个解析结果和实验人员独立确认的记录比对。以下示例全部使用合成数据。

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

参考 [IOS 样本](../examples/replay/cisco-expect.json) 和 [VRP 样本](../examples/replay/huawei-expect.json)。从实验人员确认的设备资料和接口记录编制清单，避免用同一个解析器从待测回显自动生成期望值。先划定本次 IP 摘要应覆盖的接口。另行记录不在该命令范围内的二层端口。回显与清单采用相同的脱敏映射，保留名称区分、掩码和状态标记。

| JSON 字段 | 填写规则 |
| --- | --- |
| `schema_version` | 整数 1。拒绝其他版本、重复键及未定义的字段 |
| `vendor` | `cisco` 或 `huawei`，与命令行一致 |
| `model`、`os_version` | 精确匹配。示例有 `C9200L`、`IOS XE 17.9.1` 和 `VRP Version 5.0`。VRP 软件行有明确产品版本号时优先采用 `VRP V200R019C10SPC500` 这类形式 |
| `interfaces` | 非空数组。每项必须包含 `name`、`address`、`physical`、`protocol`、`vpn`。名称不区分大小写且不得重复，接口顺序不影响匹配。其余字段按解析后的文本逐一核对，不展开别名、不补推掩码 |
| `vpn` | 回显没有该列时填 JSON 的 `null`。有列时按原值填写，`"--"` 与 `null` 有区别。Cisco 样本填 `null` |
| `config` | 仅在同时提供 `--config-file` 时必填，其他情况下省略。写成去掉行首尾空白的字符串数组，按白名单投影中的顺序排列。须含唯一的 `hostname` 或 `sysname` |

配置投影仅保留设备名、接口、部分 VLAN、端口模式、Trunk、启停和地址等字段。横幅、描述和凭据不在比较范围内。即使投影逐行相同，也不能证明完整配置相同。不要提供完整生产配置。

## 读取结果

1. `expect` 阶段的 E1003 表示清单结构、内容或比较范围无效。E1005 表示文件不可读、编码错误或超过 2 MiB。清单无效时不会自动退回仅解析模式。
2. `version`、`brief`、`config` 阶段检查回显。`rejected_lines` 记录从 1 开始的原始摘要行号，包含表头和空行的偏移。若回显不可靠，停止检查，不会把解析失败当成接口丢失。
3. `compare` 阶段的 E6001 表示解析已完成，但与清单有差异。`device_fields` 列出不同的设备字段名。`differences` 最多列出 20 个接口，分别用 `expected_index` 和 `observed_index` 指向清单数组和已解析接口序列中的位置，均从 1 开始。总计数不截断。
4. `config_matches` 为 `null` 时未比较配置。`first_config_difference` 指向第一条不同、缺失或多出的投影行，行号从 1 开始。投影行号不等于原始配置行号。

JSON 报告不含设备名、型号值、版本值、接口名、地址、VPN 名、文件路径或原始回显。保存报告时仍应按组织要求管理拓扑计数与差异信息。硬件验收还需完成[授权实验室清单](verification.md)中的独立检查。
