# CHANGELOG

## v2.0.3 — 2026-11-03（可复现性固化为回归）

连续三次全量运行同一套用例与同一输入流水线，产物逐字节一致。把这次验证写成测试，防止后续"顺手加个时间戳/随机 id"破坏。

新增 `tests/test_determinism.py`（4 条）：

| 用例 | 守什么 |
|---|---|
| `pipeline_is_byte_reproducible` | 同一工作区跑两次，`hits.json` / `findings.json` / `report.md` 字节相同 |
| `findings_stable_across_runs` | findings 的条数、id、顺序、统计不漂移 |
| `manifest_has_no_timestamp` | manifest 不含 `checked_at`/`timestamp` 等易变字段 |
| `report_has_no_timestamp` | 报告 frontmatter 不含时间戳 |

用例数 85 → 89。

### 三次运行的实测

| 轮次 | 结果 | 耗时 | 日志哈希（归一化路径后） |
|---|---|---|---|
| 1 | 89/89 | 71s | `087c34fe68bac0c1` |
| 2 | 89/89 | 70s | `087c34fe68bac0c1` |
| 3 | 89/89 | 71s | `087c34fe68bac0c1` |

流水线产物（`hits` / `findings` / `report` / `ledger`）三次 sha256 相同；`manifest.json` 仅 `out_dir` 与 `parts[].path` 随目录变化，其余字段一致。

## v2.0.2 — 2026-11-03（架构级能力：把自声明变成可核验）

v2.0.1 遗留 4 项"架构性风险"，本次处置 3 项、收敛 1 项。用例 72 → 85。

| 原风险 | 处置 | 落地 |
|---|---|---|
| 双通道转录是自声明，脚本验不了 | ✅ 已修 | 新增 `merge_channels.py`；gate 在 `method` 以 `dual` 开头时校验 `channels/a.md`、`b.md`、`diff.json` 三件证据 + **sha256 比对**，不符退 **8** |
| `chars_transcribed` 校验同义反复 | ✅ 已改造 | `prep_image` 新增每段 `text_lines_est`（图像侧投影行数）；gate 算「汉字/预估行」密度，低于下界退 **5**（可用 `--min-cjk-per-line` 调整） |
| 转录漏字是盲区 | ◐ 部分修 | `merge_channels` 把 A 漏掉、B 读到的行**补回合并稿**并标 `<!-- DIFF n: A 缺行 -->`；差异逐处定位。同源系统性偏差仍不可消除 |
| 无 `.skill` 打包脚本 | ✅ 已修 | 新增 `package.py`：打包前 6 项结构校验（name/描述/行数/引用/核心脚本），默认排除 `tests/` |

### 新增 `scripts/merge_channels.py`

- 用 `difflib` 对齐两个通道，输出逐处差异（A 文本 / B 文本 / 位置 / 差异率）
- `diff.json` 记录两份转录的 sha256 —— 比对后再改稿会被 gate 发现
- 以 A 为底生成合并稿，A 缺的行从 B 补回并标注
- 差异率 > 70% 退 3：多半是两次读的不是同一块内容

### gate 新增

- 退出码 **8**：声称 `dual` 但证据缺失 / schema 不符 / 无比对行数 / sha 不符
- 退出码 **5** 扩展：转录密度低于下界（`lines_est >= 10` 时才检查，稀疏版式可关）

### 新增 `scripts/package.py`

`python scripts/package.py` → `image-proofread.skill`（实测 18 文件 / 54 KB）。
校验不通过直接退 2，不产出半成品。

### 测试

新增 `tests/test_architecture.py`（13 条）。

## v2.0.1 — 2026-11-03（代码审计修复）

对 v2.0.0 做全量审查，修掉 12 个缺陷（其中 5 个会直接产出错误结论或绕过验收）。用例 54 → 72 条。

### 高（会产生错误结论 / 绕过验收）

| # | 缺陷 | 修复 |
|---|---|---|
| 1 | `confusables.tsv` 首条把**正确写法「已经」**判为 blocker（`已经→已经` 空建议） | 删除该行，己经/已经统一由 `core.toml LEX-015` 负责 |
| 2 | 词表前缀误报：`二永` 命中「二永**债**」、`光互` 命中「光互**联**」 | Trie 命中后检查"正确写法是否以错误写法为前缀且后接剩余字"，是则跳过 |
| 3 | `finalize()` 重叠去重按起点先到先得，**blocker 被降级塞进 major 的 also** | 改为按重叠分组、取级别最高者，其余记入 `also` |
| 4 | 报告 frontmatter 默认写死 `rounds_run: [1,2,3,4]`、`method` 与实际脱钩 → 空跑也能 `verdict=pass` 且 gate=0 | `--rounds` 与 `--grounding` 改为必填；method 由 grounding 推导 |
| 5 | gate 不校验声明值，改 `blocks_read: 9999` 照样通过 | 新增退出码 7：`blocks_read`/`chars_transcribed` 必须与实算一致 |

### 中（功能错误 / 可用性受损）

| # | 缺陷 | 修复 |
|---|---|---|
| 6 | 对比度算法用固定亮度 30/235，**任何"有黑有白"的图都返回 ≈13.98** | 改为「有实质像素量的最暗/最亮两端」计算 WCAG 比值（黑字白底 19.2、#999/#EEE 2.3） |
| 7 | 规则文件缺字段 → 裸 `KeyError` 堆栈 | 逐规则 try/except，输出规则 id + 字段名，退出码 2 |
| 8 | 复用 `--out-dir` 残留上次分段，agent 会读到不属于本次的裁图 | 落盘前清理同名 `*_part*.png` 孤儿文件 |
| 9 | `merge_findings` 对越界段号静默兜底（part=9 → 贴第一段坐标） | 纠正并标 `part_invalid`，gate 以 7 拒绝 |
| 10 | 台账不绑定图片，**换图后被判成"改稿引入"** | frontmatter 记 `image_sha`；换图须 `--reset`，否则退出码 3 |
| 11 | 日期命中 span 起点取分隔符位置而非匹配起点 | 用最早匹配的 `span()` |
| 12 | 白名单按 ±30 字窗口匹配，会吞掉邻近真问题 | 改为区间重叠判定：仅当白名单短语覆盖命中区间才豁免 |

### 低（规范与可维护性）

- `render_report` 写 `checked_at` 时间戳 → 两次渲染字节不同，妨碍回归；已移除
- 报告表格未转义反引号 → 原文含 `` ` `` 时破版；改为按需双反引号包裹
- `CONF-*` 规则 id 用行号生成，插一行全变；改为正则内容 MD5 前 4 位
- `prep_image` 缺参数校验（`--seg-h Auto2`、`--overlap -5` 直接抛异常）；已加范围校验
- 规则重复：`拔付` 同时出现在 `core.toml LEX-013` 与 `confusables.tsv`；收敛到 core.toml

### 回归用例

新增 `tests/test_regressions.py`（18 条），每个缺陷一条，全部锁定。

## v2.0.0 — 2026-11-03

从"模型自由判断"改为"确定性机检 + 图像回证 + 交付 gate"。
核心目标是让「漏检」和「假阳性」都变得可测量、可拦截。

### 结构性变更

| 变更 | 原因 |
|---|---|
| 新增 `scripts/prep_image.py`，替代 `slice_image.py` | 原脚本依赖 macOS `sips`，在 Windows/Linux 直接失败；丢失 EXIF 方向导致竖拍图切错；固定 1400px 段高与字号无关；尾段切出 240px 残片；无 manifest 无法校验覆盖 |
| 新增 `scripts/check_text.py` + `references/core.toml` + `confusables.tsv` | 原词库是散文表格，靠模型注意力扫描，召回不可测且不可扩展；改为确定性规则引擎（Trie/正则/括号栈），命中 100% 可复现 |
| 新增 `scripts/merge_findings.py` | 合并机检与模型判定，强制「硬伤必须回图确认」，否则自动降级 |
| 新增 `scripts/render_report.py` + `scripts/verify_report.py` | 报告模板单点维护；frontmatter 由脚本算，gate 有 6 个退出码，非 0 即未完成 |
| 新增 `scripts/ledger.py` | 跨轮跟踪；抓「改稿引入新错」与「上轮已修又复发」 |
| 新增 `references/profile-*.toml` | 原规则对所有客户/载体同一套严重度 → 报告被 ⚠️ 淹没 → 用户弃读 |
| 新增 `references/compliance.toml` | 合规则从"一张禁用词表"扩展为 L1 词面 / L2 结构 / L3 语境 / L4 程序四层断言 |
| 新增 `references/layout-defects.md` | 图片特有缺陷（裁切/遮挡/对比度/字号层级/对齐/重复/图表文字）原来完全未覆盖 |
| 新增 `references/standards.md` | 规则来源分「标准层（可引用）」与「客户层（私有经验）」，争议时可裁决 |
| 新增 `tests/` 54 条用例、`eval/` 评估集 | 原 skill 无法回归、无法证伪 |

### 行为变更（会改变输出）

1. **转录阶段新增反先验指令**：明确要求"不要纠正错字、原样输出"。此前模型看到模糊的「摩底」会自动写成「磨底」，错误在转录阶段被抹掉。
2. **新增第 5 轮「版式缺陷」扫描**，必须回图判断。
3. **硬伤必须带 `recheck: confirmed`**，否则降级为 ℹ️。这是硬约束，`merge_findings.py` 强制执行。
4. **报告带绝对 y 估算与去重**：同一问题在段重叠区不再重复报。
5. **新增三态结论**：放行 / 有条件放行 / 打回。原报告只有问题清单，没有"能不能发"的判断。
6. **规则文件格式为 TOML**（非 YAML）：Python 3.11+ 标准库 `tomllib` 直接解析，零额外依赖。正则一律用单引号字面量，避免反斜杠转义。

### 实测修复的 bug

| bug | 现象 |
|---|---|
| `sips` 跨平台 | Windows 上 `which sips` 为空，第 1 步即失败 |
| EXIF 方向丢失 | 输入 `orientation=6` → 输出 `None`，按原始坐标裁切，竖拍图文字横躺 |
| 尾段残片 | 1080×4200 → `part4` 仅 240px（y 3960-4200），多一次视觉调用换零信息 |
| 日期分隔符漏检 | `\b` 在 CJK 与数字之间不成立，`2026.08.03` 与 `2026-08-03` 混用时只识别到一处 |
| OCR 年份误报 | 年份模式写成 `[12][0O][0-9O]{2}`，导致纯数字 `2026` 被当成含字母 O |
| 空格逐字报 | `沪深300` 被拆成「深3」「0指」两条；改为按 token 整体报一条 |
| 模板残留漏检 | 模式带 `^` 行首锚点，转录含 `[[B07]]` 前缀时失效 |
| 倍数表述漏检 | 只匹配阿拉伯数字，漏掉「降低了两倍」 |
| 点位表述漏检 | 只匹配「建仓 2.18%」，漏掉「2.18%建仓」 |
| 混淆规则 ID 不稳定 | 用 `hash()` 生成 ID，跨进程结果不同，无法回归对比 |

### 已知限制

- `y_est` 是估算值（段起点 + 块序号/块总数 × 段高），不是像素级坐标。用于定位提示，不用于自动化裁剪。
- `eval/` 的样例集是自建的小样本（21 条标注），用于**回归保护**，不等于外部有效性证明。真实图集需自行补充（见 `eval/golden/README.md`）。
- 合规断言只产「疑似」，不产法律结论；条款映射 `locked = true`，需法务确认后启用。
- 双通道转录（偏移重裁二次识别）在脚本层只提供约定，实际执行依赖 agent 按 SKILL.md 第 2 步操作。
