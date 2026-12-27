# 对读台 · Duidutai

> **A human-in-the-loop workbench for tracing conflicting claims back to source text.**
> 两篇材料 → 找出结论分歧 → 每一格点回原文 → 由研究者自己判断：分歧来自**数据**还是**口径**。

![screenshot](docs/screenshot.png)

## 它解决什么问题

研究者对读两份材料（两篇研报、两篇论文、一份发布会通稿和一篇媒体报道）时，最常见的困境不是"找不到矛盾"，而是**把口径分歧当成数据分歧**：同一个指标名，一边批发口径、一边零售口径，数字一正一负，看起来像"谁对谁错"，其实是两边量的不是同一个东西。

市面上的工具停在"检测并给结论"：Scite / Consensus / Elicit 给跨文献的整体支持率，[StudyDiff](https://github.com/nickjlamb/studydiff) 给未排序的差异清单——**没有人把"分歧来自数据还是口径"与"用户怎么判断"当成核心交互**。这是本项目的空间。

## 怎么用（30 秒）

1. 双击 `index.html`，页面即开，**零依赖、无 key、无后端**。
2. 顶部两个徽标：**证据回链 n/n（机器复算，跑 `verify.py` 可得）** 与 **归因复核 n/n（离线人工金标）**——两枚分开，前者只证明引文存在，不证明归因正确。
3. 左右两栏是两篇材料的原文引用卡（含口径限定词），中间是差异表：每一行三个判定按钮（一致 / 不同 / 未报告），**由你点击完成**。
4. 点"不同"时弹出**反证卡**：工具不顺着你说，而是指出唯一不同的那一行、追问口径限定词是否在原文出现。
5. 点"生成《分歧核对卡》"导出 Markdown：逐项判定 + 口径桥 + 一句话结论 + **还差什么没核实**。

## 判断框架：五道核对关

顺序是刻意的——**先确认是否在量同一个东西，再比较数字**：

1. 同一命题？否 → 假分歧（各说各的）
2. 同一口径？否 → **口径分歧**（定义、范围、单位、名义或实际）
3. 同一数据？否 → 数据分歧（来源、样本、时点、测量）
4. 同一方法？否 → 方法分歧（模型、假设、估计）
5. 引用忠实？否 → 引用失真（转引、摘要与正文不一致）

全一致仍相反 → 实质冲突，工具不硬判谁对。

## 案例与诚实声明

`cases/cases.json` 内置 2 个**真实公开材料**案例（均逐句核实，含快照）：

| 案例 | 类型 | 材料 |
|---|---|---|
| 新能源销量：批发 +10.1% vs 零售 −5.8% | 口径分歧 | 乘联分会 11 月月报 × 央广网报道 |
| 渗透率 72.6% vs 70.0% | 假分歧 | 同一篇月报的两个指标名 |

**Demo 模式披露**：候选分歧卡片来自**离线人工标注（gold labels）**，不是模型在线输出——这是有意为之：演示环境下没有可用的模型 key，而且"AI 只搬运、不裁判"本身就是产品主张。仓库内 `pipeline/` 提供真实抽取脚本，填入你自己的 key 即可对任意新材料复现。

**评测的诚实口径**：本页只证明流程闭环（n=2，不构成统计结论）。可复算的部分只有一件事：**每一句引文都能在原文快照中逐字定位**——运行 `python verify.py` 即得 6/6。

## 可复算性设计（borrowed & credited）

- **快照先行**：`cases/snapshots/*.txt` 保存原文文本，`manifest.json` 记录 `url + fetched_at + sha256`。`verify.py` **只对快照跑**，不依赖线上页面（网页会改版或被删，对线上跑"可复算"就是假的）。
- **归一化规则固定**：NFKC 全半角统一、去空白、去千分位逗号。规则写在 `verify.py` 里，任何人可复算。
- **grounding 先行**：对不上原文的引文一律报告 FAIL，绝不静默跳过。思路来自 [StudyDiff](https://github.com/nickjlamb/studydiff)（MIT）。

## pipeline/（可选，需自备 key）

```bash
cp pipeline/.env.example pipeline/.env   # 填入你的模型 key
python pipeline/extract.py path/to/a.pdf path/to/b.pdf
```

`extract.py` 用 PyMuPDF 抽取 PDF 文本，按 prompt 调用 OpenAI 兼容接口产出候选分歧 JSON（字段固定：`metric, value, yoy, scope_qualifier, quote, paragraph_idx`），产出后**必须过 `verify.py`**——LLM 只提议，回链校验裁决；任何 quote 对不上原文就降级为"未报告"。

## 相关工作（数字均带出处，截至 2026-12-26 查阅）

- [StudyDiff](https://github.com/nickjlamb/studydiff)：最接近的工作。其 README 自报：归因排序在 dev / held-out 双盲评测中 top-1 均为 **13.3%**（2/15），与"永远猜 assay"基线无法区分，因此移除自动归因。本项目把"人怎么判断"做成核心交互，而不是复刻它的归因。
- [dissonance](https://github.com/ashutosh-rath02/dissonance)：引用只存字符偏移与 SHA-256，每次打开回原文重切；其 README 自报 LLM-judge 精度 **62% → 78%**（schema 字段顺序修复），并诚实发布"0 个真实矛盾"的退出测试结果。
- [ornaml](https://github.com/dnngw/ornaml)：点引用跳 PDF 高亮行；本项目在静态页场景下做了段落级等价物。
- 商业产品（Scite / Consensus / Elicit）做跨文献整体支持率，不从两篇材料逐项对读、不归因到数据或口径。

详细论证见 [docs/why-not-ai-judge.md](docs/why-not-ai-judge.md)。

## Roadmap（有意保持很小）

1. 综述体检（反向用法）：贴一段综述，检查并列引用的两篇是否打架。
2. 限定词雷达：把"有望 / 预计"混进"确定"的表述标出来。
3. 第三类案例（数据分歧）：只在拿到可核实原文时扩充，绝不合成数据。
4. cases/*.json 作为可 PR 的公开数据格式（见 CONTRIBUTING）。
5. 本地 PDF pipeline 增强（表格单元格级证据）。

**明确不做**：在线上传 + 后端、用户系统、"归因准确率"指标、大而全 AI 研究员。

## License

MIT。快照中的第三方文本版权归原作者所有，仅用于研究与核对演示。
