# image-proofread

> 发一张图片即逐字校对：错别字、漏字缺字、标点（全半角/引号/括号/空格）、残留文字、数据一致性、版式缺陷（裁切/遮挡/对比度）与财经合规表述，并给出能否发布的结论。

## 触发场景

基金投教长图、公众号配图、海报、周报截图、收益日历等发布前自查。
触发词：检查错别字、审图、图片校对、长图核对、这图有没有错、能不能发。

## 目录

| 路径 | 内容 |
|---|---|
| `SKILL.md` | 步骤：预处理 → 双通道转录 → 机检 → 分维判定 → 图像回证 → 合并分级 → 报告 + gate → 改稿回环 |
| `references/` | `core.toml` / `compliance.toml` / `confusables.tsv` / `layout-defects.md` / `standards.md`，以及 `profile-fund-longimage.toml`、`profile-poster.toml`、`profile-wechat-article.toml` 三套场景画像 |
| `scripts/` | `prep_image.py` 切图预处理、`merge_channels.py` 双通道对齐、`check_text.py` 机检、`merge_findings.py` 合并分级、`render_report.py` 出报告、`verify_report.py` gate 校验、`package.py` 打包、`ledger.py` 台账 |
| `CHANGELOG.md` | 版本记录（截至 v2.0.3，89 条用例，三次全量运行产物逐字节一致） |

## 两条硬约束

1. **转录与判定分离**：第 2 步只抄不判，第 4 步只经机检、不看图。
2. **硬伤必须回图确认**：回不到原图的降级为提示，不许当错误上报。

## 安装

把本目录放进 agent 的 skills 目录（如 `~/.dsh/skills/image-proofread`），或让模型直接读 `SKILL.md`。
