---
name: image-proofread
description: "发一张图片即逐字校对：错别字、漏字缺字、标点（全半角/引号/括号/空格）、残留文字、数据一致性、版式缺陷（裁切/遮挡/对比度）与财经合规表述，并给出能否发布的结论。适用于基金投教长图、公众号配图、海报、周报截图、收益日历等发布前自查。触发：检查错别字、审图、图片校对、长图核对、这图有没有错、能不能发。"
---

# 图片文字校对

## 0. 这套流程为什么这么设计

校对是「规则固定但执行繁琐」的活。但**看图说话的模型有两个天生缺陷**，流程必须绕开：

1. **它会自动纠错。** 看到模糊的「摩底」，会顺手写成「磨底」——因为它知道正确写法。于是错误在转录阶段就被抹掉了，后面怎么查都查不出来。**所以本文最大的敌人不是错字，是"看起来没问题"。**
2. **它只知道自己写了什么。** 一旦转录漏了一行，后续所有检查都建立在不完整底稿上，还会自信地报告"无问题"。

对应两条硬约束：
- **转录与判定必须分离**（第 2 步只抄不判，第 4 步只经机检、不看图）
- **任何硬伤必须回图确认**（第 6 步），回不了的降级为 ℹ️，不许当 ❌ 报

## 1. 责任边界

**做**：发布前自查——找错、定位、给改法、给能否发布的结论。

**不做**：
- 不替代法务/合规审核。`compliance.toml` 的结论一律是"疑似"，终审在人。
- 不做事实核查（净值真假、数据是否来自 Wind），只做"图内是否自洽"。
- 不改图、不改稿。只输出报告；用户明确要求时才动手改。

**直接判"不可校对"并退回**（不要硬猜）：
手写体 / 艺术字 / 竖排且旋转 90°/ 等效字高 < 8px / 强遮挡 / 二维码内文字 / 纯英文 / 图表内嵌小字小于 8px。
退回时说明原因并给出所需条件（原图、更高分辨率、去遮挡版本）。

**数据边界**：客户未发布素材、内部估值表默认按"需脱敏"处理——只裁切必要区域送模型，不上传整图；用户明确禁止外传时，改用本地 OCR（RapidOCR / Umi-OCR）只做识别，不做判定。

## 2. 输入判断（开工前 30 秒）

| 维度 | 判断 | 影响 |
|---|---|---|
| 任务模式 | **校对**（只报问题）／**改稿**（报问题并给成品）／**复审**（对着上一轮清单复核） | 决定是否改写原文；默认只做校对 |
| 有无对照稿 | 无 → 只做图内自洽；有 → 加数据逐项比对 | 决定第 5 轮第 4 项是否执行 |
| 图数 | 单图 / 多图 / 组图 | 多图需跨图一致性（术语、数字、标题、风险提示） |
| 口径 profile | `fund-longimage`（基金投教长图，默认）／`wechat-article`（公众号）／`poster`（海报） | 决定规则严重度；不确定时按默认并在报告里声明 |

口径可从图片内容推断（出现"业绩比较基准""风险提示"→ 基金长图；纯大字+logo → 海报）。推断后**在报告里写明**，不要默默假设。

## 3. 流程

> 下面命令里的 `scripts/...` 与 `references/...` 都是**相对本 skill 根目录**。如果当前工作目录不是 skill 目录，把前缀换成 skill 的绝对路径（例：`python "<skill_dir>/scripts/prep_image.py"`）。

### 第 1 步：预处理（必须跑脚本，不要手工切图）

```bash
python scripts/prep_image.py <图片路径> --out-dir <工作目录>
```

脚本做四件事，全部是为了后面能验收：
- EXIF 矫正（手机竖拍图不再切错方向）
- 按实测行距自适应分段（不是固定 1400px），消除尾段残片
- 可读性预检（字高、对比度）——**返回 `reject` 就别往下走了**
- 落 `manifest.json`，记录每段的 y 区间与像素范围

`reject` 时直接告诉用户原因和需要什么，不要开始校对。
`warn` 时照常校对，但要在报告里注明"图像质量偏弱，[…]_[?] 标记可能偏多"。

长图分段后**逐段读**（ViewImage / Read），每段 query 固定为：
> 逐字转录图中全部文字，按视觉行顺序输出，每行以 `[[B序号]]` 开头。不要总结、不要合并、不要纠正错字——图上写错什么就原样输出什么。看不清的字输出 `[?]`。

**关键**：必须显式要求"不要纠正错字"。这不是客套，是防第 0 节那个缺陷。

转录文件结构（后续脚本靠它定位）：

```markdown
<!-- part 1 -->
[[B01]] 市场周报：结构性机会仍在
[[B02]] 本周市场持续摩底…
<!-- part 2 -->
[[B05]] 数据来源：Wind，2026.08.03
```

`<!-- part N -->` 与 `[[Bxx]]` 是契约的一部分：缺了它，报告里就没有 y 坐标，gate 也判不了覆盖。

### 第 2 步：双通道转录（长图必做）

单通道转录漏掉的字，后面任何规则都查不到——规则只看文本，漏掉的行不在文本里。
唯一能压低这类漏检的办法是**同一段用两种方式再读一遍，然后比差异**。

触发条件：图高 > 3000px、或含数字表格、或上一轮漏检过。短图可跳过，但要在
`--grounding` 里如实写 `single`。

```bash
# 通道 A：原裁切
python scripts/prep_image.py <图片> --out-dir <工作目录>/channels --seg-h ...   # 或者直接用原分段
# 通道 B：把每段上下各偏移 40px 重裁，避免切在同一处行边界
python scripts/prep_image.py <图片> --out-dir <工作目录>/channels_b --overlap 120

# 两边各自读图转录：channels/a.md、channels/b.md（格式同第 3 步）
# 然后交给脚本对齐
python scripts/merge_channels.py --a <工作目录>/channels/a.md --b <工作目录>/channels/b.md \
  --out-dir <工作目录>/channels --transcript <工作目录>/transcript.md
```

`merge_channels.py` 产出：
- `channels/diff.json`：逐处差异（A 文本 / B 文本 / 位置），并记录两份转录的 sha256
- `transcript.md`：以 A 为底稿，差异处插入 `<!-- DIFF n -->` 注释；A 漏掉的行会从 B 补回并标记

**每一处 DIFF 都必须回图确认**（第 5 步），确认结果写进 findings。DIFF 处是漏字与形近误识的高发区，跳过等于白做双通道。

`diff_ratio > 70%` 时脚本以退出码 3 中止——那说明两次读的不是同一块内容，先修裁切再谈比对。

### 第 3 步：机检（不消耗模型判断，先跑完）

```bash
python scripts/check_text.py --transcript <工作目录>/transcript.md \
  --rules references/core.toml \
  --confusables references/confusables.tsv \
  --profile references/profile-fund-longimage.toml \
  --out <工作目录>/hits.json
```

规则引擎覆盖：易错词、形近/OCR 混淆、括号配对、全半角、中英空格、日期格式混用、重复字、模板残留、全角数字、倍数表述、合规禁用词、术语别名。

**这一步的命中不是结论**，是"待确认候选"。规则只保证不漏，不保证都对——语义边界仍由你判断（例：`二永` 在已定义简称的表里是对的）。

### 第 4 步：分维判定（每轮只盯一个维度）

不要一遍扫全部。分轮是为了防止注意力摊薄。

| 轮次 | 只查什么 | 依据 |
|---|---|---|
| 1 | 错别字 / 漏字 / 缺字 / 重复字（机检未覆盖的） | `hits.json` + `rules/core.toml` |
| 2 | 标点（全半角、引号、括号、顿号、斜杠加号、日期格式） | `hits.json` |
| 3 | 空格、空行、残留文字 | `hits.json` |
| 4 | 数据一致性（有对照稿时）+ 合规 L1–L4 | `compliance.toml` |
| 5 | **版式缺陷**：裁切/遮挡/对比度/字号层级/对齐/重复/图表内文字 | `references/layout-defects.md` |

第 5 轮**必须回图看**——转录文本里没有位置信息，版式问题只能看图判。

### 第 5 步：图像回证（硬伤的唯一合法来源）

凡想标 ❌ 或 ⚠️ 的条目，都要回答："我能不能指出它在图上的位置，并再看一眼确认？"

- 能 → 回看该段裁图，确认后标 `recheck: confirmed`
- 不能 → **降级为 ℹ️**，写"未能回图确认，请人工核对"

定位方式（不要向模型要像素坐标，它给不准）：
1. 找到该字符串在转录中的位置
2. 取它所在的 `[[Bxx]]` 块
3. `y ≈ 段起点 + (块序号 / 该段块数) × 段高`（`merge_findings.py` 自动算）
4. 按此 y 裁该段上下各留 1.5 行高，复核

### 第 6 步：合并与分级

```bash
python scripts/merge_findings.py --manifest <工作目录>/manifest.json \
  --hits <工作目录>/hits.json --transcript <工作目录>/transcript.md \
  --profile references/profile-fund-longimage.toml \
  [--model <工作目录>/model_findings.json] \
  --out <工作目录>/findings.json
```

模型自己发现的、机检没覆盖的问题，写成 `model_findings.json` 再传进来：

```json
[{"severity": "blocker", "part": 2, "block": "B07", "original": "……",
  "issue": "第 4 段风险提示被二维码遮挡", "suggest": "二维码右移 32px",
  "recheck": "confirmed", "certainty": "confirmed"}]
```

`recheck` 只能填 `confirmed`（已回图）或 `unverified`。**填 unverified 的硬伤会被自动降级为 ℹ️**——这是硬性约束，不是建议。

分级语义：

| 级别 | 含义 | 对发布的影响 |
|---|---|---|
| `blocker` ❌ | 信息错误/合规风险/信息丢失 | 阻塞，必须改 |
| `major` ⚠️ | 应改，但可与编辑协商 | 不阻塞，需记录理由 |
| `minor` 💡 | 排版建议、口径类 | 可忽略 |
| `info` ℹ️ | 需人工确认 | 不阻塞 |

### 第 7 步：出报告 + 过 gate

```bash
python scripts/render_report.py --manifest <工作目录>/manifest.json \
  --transcript <工作目录>/transcript.md --findings <工作目录>/findings.json \
  --profile references/profile-fund-longimage.toml --out <工作目录>/report.md

python scripts/verify_report.py --workspace <工作目录>
```

`verify_report.py` 的退出码：

| 码 | 含义 | 怎么办 |
|---|---|---|
| 0 | 通过 | 交付 |
| 2 | 缺文件 | 补跑对应步骤 |
| 3 | frontmatter 缺字段 | 重新 render（不要手写 frontmatter） |
| 4 | 段覆盖不全 | 有段没读，回去读 |
| 5 | 某段无任何文本块 | 该段漏读或全是图，回图确认 |
| 6 | 结论矛盾 | pass 却有 blocker / blocker 未回证 |
| 7 | 数值与实算不符 | `blocks_read`/`chars_transcribed` 与转录实算不一致，或有条目段号越界 |
| 8 | 双通道证据缺失 | 声明 `dual` 但缺 `channels/a.md`、`b.md`、`diff.json`，或转录在比对后被改动（sha 不符） |

密度检查用的是 `prep_image.py` 在图侧数出来的行数：一张图有 40 行、转录只有 3 行，就是漏读。
海报这类稀疏版式可加 `--min-cjk-per-line 1.0`（或 `0` 关闭）——但降低门槛要写明理由。

**非 0 就不是"做完了"。** 不许跳过 gate 直接交付，也不许手工改 frontmatter 绕过——frontmatter 由脚本算，gate 会把声明值和实算值对一遍，对不上就是 7。

报告是给人看的，`findings.json` 是给流程看的。不要手写报告表格，模板在 `render_report.py` 里单点维护。

### 第 8 步：改稿回环（复审时执行）

用户改完再拿回来时，维护一份 `ledger.toml`：每条问题一个 `id`，记 `status`（open / fixed / reopened / wontfix / not_found）。

台账绑定单张图（frontmatter 记 `image_sha`）。**换图必须加 `--reset`**，否则上一张的待修项会被当成这一张的，结论全错。

```bash
python scripts/ledger.py --ledger <工作目录>/ledger.toml \
  --findings <工作目录>/findings.json --round 2 [--confirm-fixed] [--reset]
```

复审时：
1. 逐条复验 `open` 项 → 改为 `fixed`，或标 `reopened`（复发）并说明
2. 新发现的问题追加，标 `introduced_by_fix: true`
3. 报告开头单独列"复发项"——**改稿常引入新错，这是实战里最容易漏的一类**

## 4. 实战教训（会真的踩到）

- **音近字**是重灾区：磨底≠摩底、触底≠触低、微盘≠微磐、再平衡≠在平衡
- **漏字比错字隐蔽**：杠铃策略→杠铃略、含权仓位→含权位、光互联→光互。这类只有靠机检词表 + 双通道比对
- **括号配对**：`偏股混合型基金(FOF` 缺右括号，是实测出现过的硬伤
- **重复字**：改稿后必查（"处于于""的的"），改稿过程中最容易多打
- **上一轮修过的问题会复发**，跨轮核对必须带历史清单，不能靠记忆
- **风险提示段落与数据来源**是合规必备，图里没有 = blocker，不是"建议补"
- **涨红跌绿**：A 股规范，颜色与正负号必须一致，反过来是硬伤
- **图内数字与标注日期要对得上**：净值日期 ≠ 截至日期是常见低级错
- **同一句话在两张图里不一致**：多图时逐字比对标题、数字、术语，不要因为"看着一样"就跳过

## 5. 参考文件怎么用

| 文件 | 什么时候读 |
|---|---|
| `references/core.toml` | 要看某条规则判什么、为什么这么判时 |
| `references/confusables.tsv` | 遇到形近字/OCR 混淆争议时 |
| `references/compliance.toml` | 第 4 轮合规判定，逐条对照 |
| `references/layout-defects.md` | 第 5 轮版式扫描 |
| `references/standards.md` | 用户质疑规则依据时（引标准而非引经验） |
| `references/profile-fund-longimage.toml`（另有 `-wechat-article` / `-poster`） | 换客户/载体口径 |

规则文件是**知识**，不是流程。不要通过改规则文件来改变流程行为——流程在本文件里。

## 6. 打包与分发

```bash
python scripts/package.py                 # 产出 ../image-proofread.skill
python scripts/package.py --with-tests    # 连测试一起打（自用留档）
```

打包前会校验：`name` 与包内目录一致、描述 ≤1024 字符、`SKILL.md` ≤500 行、
引用的 `references/*` 都真实存在、五个核心脚本齐全。校验不过直接拒绝打包，
不会产出半成品。

默认排除 `tests/`——agent 会扫描 skill 目录，测试文件是噪音。

## 7. 一句话

**抄的时候不许聪明，判的时候必须回图，交付之前必须过 gate。**
