# 对读台贡献指南（CONTRIBUTING）

## 开发环境

Python 3.10+。可选依赖：`pymupdf`（PDF）、`httpx`（LLM 增强层）；纯规则模式零依赖。

## 代码结构

```
ingest.py     入库层：URL/HTML/PDF/TXT → Doc（blocks 带 char span）
claims.py     规则基线 Claim 抽取（正则，无 key）
align.py      跨文对齐 + 冲突判定（度量类别 blocking）
attribute.py  归因线索（限定词/口径桥/来源时点/方法词）
duidutai.py   统一入口（三种模式）
report.py     报告页生成
pipeline/llm_augment.py   LLM 增强（可选）
eval/         金标评测集 + 三组对比
```

## 提交 PR 的要求

1. **新功能须过编译**：`python -m py_compile <改动的文件>`。
2. **改动对齐/判定逻辑须跑评测**：`python eval/eval.py`，并在 PR 里贴出前后对比数字（精确率/漏报率/归因一致率）。
3. **扩充金标评测集**（最受欢迎的贡献）：每对新材料必须附原文快照（`cases/snapshots/`）、URL、抓取日期、sha256，以及**逐条人工核对过原文**的 ground_truth（metric + type + note），登记在 `eval/golden.json`。
4. **不合成数据**：金标只收真实公开材料，quote 必须逐字回链快照。
5. 保持「AI 只搬运不裁判」：任何自动输出都是候选/建议，不得写死为结论。

## 判断规则的修改

`align.py` 的度量类别表、`attribute.py` 的口径词表/方法词表改动，需在 `docs/decision-rules.md` 同步说明，并给出对评测数字的影响。
