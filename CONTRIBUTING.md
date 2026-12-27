# 提交新案例

`cases/cases.json` 是对读台的公开案例数据。欢迎 PR 扩充，但新案例必须满足：

## 硬性要求

1. **真实材料**：两篇公开可访问的原文（URL 可核），不接受合成或改写数据。
2. **快照**：把两篇原文的纯文本存入 `cases/snapshots/<source_id>.txt`，并在 `cases/snapshots/manifest.json` 登记 `url + fetched_at + sha256`。
3. **quote 逐字**：每条 `a_quote / b_quote / export_quote / stock_quote` 必须是快照中的逐字子串。`python verify.py` 必须全部通过（脚本会输出 n/n）。
4. **schema**：字段固定为 `metric, a_value, a_change, a_quote, a_scope, b_value, b_change, b_quote, b_scope`；归一化规则见 `verify.py`（NFKC、去空白、去千分位逗号）。
5. **type 标注**：案例类型只能是 口径分歧 / 数据分歧 / 方法分歧 / 假分歧 / 引用失真 中的一种，并在 `verdict_hint` 里写清判断依据。

## PR 检查清单

- [ ] `python verify.py` 输出全部通过
- [ ] manifest.json 已更新 sha256
- [ ] 案例类型标注正确
- [ ] 引用声明：原文标题、URL、抓取日期已写入 sources
