#!/usr/bin/env python3
"""把 findings.json 渲染成 report.md（人读），并写入机器可校验的 frontmatter。

模板单点：报告结构只在本文件定义，SKILL.md 只描述要求、不复制表格。

用法:
    python render_report.py --manifest m.json --transcript t.md \
        --findings findings.json [--profile p.toml] --out report.md
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from check_text import load_toml  # noqa: E402
from verify_report import blocks_per_part  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

LABEL = {
    "blocker": ("❌ 阻塞发布（必须改）", "改为"),
    "major": ("⚠️ 应改（可协商）", "建议"),
    "minor": ("💡 建议（可改可不改）", "建议"),
    "info": ("ℹ️ 待人工确认", "说明"),
}


def esc(s: str) -> str:
    return (s or "").replace("|", "\\|").replace("\n", " ")


def code(s: str) -> str:
    """行内代码：内容含反引号时用双反引号包裹，避免表格破版。"""
    text = esc(s)
    if "`" in text:
        return f"`` {text} ``"
    return f"`{text}`"


def table(items: list[dict], head_last: str) -> str:
    if not items:
        return "_无_\n"
    rows = ["| # | 段 | y≈ | 原文 | 问题 | " + head_last + " |",
            "|---|---|---|---|---|---|"]
    for f in items:
        rows.append(
            f"| {f['id']} | {f['part']} | {int(f['y_est'])} | {code(f['original'])} "
            f"| {esc(f['issue'])}"
            + (f"（另涉及 {'/'.join(f['also'])}）" if f.get("also") else "")
            + f" | {esc(f['suggest']) or '—'} |"
        )
    return "\n".join(rows)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--transcript", type=Path, required=True)
    ap.add_argument("--findings", type=Path, required=True)
    ap.add_argument("--profile", type=Path, default=None)
    ap.add_argument("--rounds", required=True,
                    help="实际执行的轮次，如 1,2,3,4；不填会伪造执行证据")
    ap.add_argument("--grounding", required=True, choices=["single", "dual"],
                    help="转录方式：single=单通道 / dual=双通道+diff")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    doc = json.loads(args.findings.read_text(encoding="utf-8"))
    transcript = args.transcript.read_text(encoding="utf-8")
    profile = load_toml(args.profile)

    counts = blocks_per_part(transcript)
    part_ids = sorted(int(p["id"]) for p in manifest.get("parts", []))
    checked = [p for p in part_ids if counts.get(p, 0) > 0]
    findings = doc.get("findings", [])
    by_sev = {k: [f for f in findings if f["severity"] == k] for k in LABEL}
    rounds = [int(x) for x in str(args.rounds).replace("，", ",").split(",") if x.strip().isdigit()]
    if not rounds:
        print("错误：--rounds 至少给一个轮次，例如 1,2,3,4", file=sys.stderr)
        return 2

    verdict = doc.get("verdict", "conditional")
    verdict_cn = {"pass": "放行", "conditional": "有条件放行", "reject": "打回"}.get(verdict, verdict)

    fm = [
        "---",
        "schema: image-proofread/report/1",
        f"method: {'dual-grounded' if args.grounding == 'dual' else 'image-grounded'}"
        "+rule-checked",
        f"profile: {doc.get('profile', 'default')}",
        f"grounding: {args.grounding}",
        f"image: {Path(manifest['source']['path']).name}",
        f"image_sha256: {manifest['source']['sha256'][:16]}",
        f"parts_total: {len(part_ids)}",
        f"parts_checked: [{', '.join(str(p) for p in checked)}]",
        f"rounds_run: [{', '.join(str(r) for r in rounds)}]",
        f"blocks_read: {sum(counts.values())}",
        f"chars_transcribed: {doc.get('coverage', {}).get('chars', 0)}",
        f"rule_hits: {len(findings)}",
        f"findings: {{blocker: {len(by_sev['blocker'])}, major: {len(by_sev['major'])}, "
        f"minor: {len(by_sev['minor'])}, info: {len(by_sev['info'])}}}",
        f"verdict: {verdict}",
        "---",
        "",
    ]

    body = [f"# 图片校对报告 · {Path(manifest['source']['path']).name}", ""]
    rd = manifest.get("readability", {})
    body.append(
        f"> 口径 `{doc.get('profile', 'default')}` ｜ 图片 "
        f"{manifest['source']['width']}×{manifest['source']['height']} ｜ "
        f"{len(part_ids)} 段 / 已读 {len(checked)} 段 ｜ "
        f"字高≈{rd.get('est_font_px', '?')}px ｜ 可读性 {rd.get('verdict', '?')}"
    )
    body.append("")

    if verdict == "pass":
        body.append("**结论：放行。** 本次未发现阻塞级与应改级问题（❌ 0 条 / ⚠️ 0 条）。")
    elif verdict == "conditional":
        body.append(
            f"**结论：有条件放行。** 无阻塞项，但有 {len(by_sev['major'])} 条应改项，"
            "建议本轮改完再发；不改需记录理由。"
        )
    else:
        items = "；".join(f"{f['id']}（{esc(f['original'])}）" for f in by_sev["blocker"][:5])
        body.append(f"**结论：打回。** 存在 {len(by_sev['blocker'])} 条阻塞项：{items}。")
    body.append("")

    for sev in ("blocker", "major", "minor", "info"):
        title, last = LABEL[sev]
        body.append(f"## {title}")
        body.append("")
        body.append(table(by_sev[sev], last))
        body.append("")

    body.append("## 分段汇总")
    body.append("")
    body.append("| 段 | y 区间 | 文本块 | blocker | major | minor | info |")
    body.append("|---|---|---|---|---|---|---|")
    parts = {p["id"]: p for p in manifest.get("parts", [])}
    for pid in part_ids:
        p = parts[pid]
        sub = [f for f in findings if f["part"] == pid]
        body.append(
            f"| {pid} | {p['y0']}-{p['y1']} | {counts.get(pid, 0)} | "
            + " | ".join(str(sum(1 for f in sub if f['severity'] == s)) for s in LABEL)
            + " |"
        )
    body.append("")
    body.append(
        "> y≈ 为估算坐标（段起点 + 块序号/块总数 × 段高），用于在设计稿中快速定位，"
        "非精确像素。规则命中为确定性结果（recheck=rule-deterministic），"
        "模型判定需回图确认（recheck=confirmed），未确认项已降级为 ℹ️。"
    )
    body.append("")
    if profile.get("note"):
        body.append(f"> 口径说明：{profile['note']}")
        body.append("")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(fm + body), encoding="utf-8")
    print(f"报告已生成 {args.out}（verdict={verdict}，已读 {len(checked)}/{len(part_ids)} 段）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
