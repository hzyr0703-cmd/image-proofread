#!/usr/bin/env python3
"""双通道转录合并与差异定位。

背景：单通道转录漏掉的字，后续任何规则都查不到——因为规则只看文本。
唯一能压低这类漏检的办法是**同一段用两种方式再读一遍，然后比差异**。

本脚本只做可机械化的部分：
  1. 对齐两个通道的行，算出差异点（diff.json）
  2. 以通道 A 为底稿，在差异位置插入 `<!-- DIFF n -->` 注释，生成合并稿
  3. 记录两个通道文件的 sha256 —— 供 gate 校验"这两份文件确实是本次比的"

真正的差异判定仍由模型看图完成：脚本负责"证据存在且没被替换"，不负责"看懂"。

用法:
    python merge_channels.py --a channels/a.md --b channels/b.md \
        --out-dir channels --transcript transcript.md

退出码:
    0  正常（有无差异都算正常）
    2  输入缺失
    3  两通道结构差异过大（>70% 行不同），疑似读了不同内容，应重跑
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SCHEMA = "image-proofread/channel-diff/1"
MAX_DIFF_RATIO = 0.70


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def norm_lines(text: str) -> list[str]:
    return ["".join(l.split()) for l in text.splitlines()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", type=Path, required=True, help="通道 A 转录（通常是不带偏移的原图）")
    ap.add_argument("--b", type=Path, required=True, help="通道 B 转录（±40px 偏移重裁）")
    ap.add_argument("--out-dir", type=Path, required=True, help="差异与证据输出目录")
    ap.add_argument("--transcript", type=Path, required=True, help="合并稿输出路径")
    args = ap.parse_args()

    for path, name in ((args.a, "通道 A"), (args.b, "通道 B")):
        if not path.is_file():
            print(f"错误：{name}文件不存在 {path}", file=sys.stderr)
            return 2

    text_a = args.a.read_text(encoding="utf-8")
    text_b = args.b.read_text(encoding="utf-8")
    la, lb = norm_lines(text_a), norm_lines(text_b)

    sm = difflib.SequenceMatcher(None, la, lb, autojunk=False)
    opcodes = sm.get_opcodes()
    diffs, equal = [], 0
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            equal += i2 - i1
            continue
        diffs.append({
            "n": len(diffs) + 1,
            "kind": tag,
            "a_range": [i1, i2],
            "b_range": [j1, j2],
            "a_text": "\n".join(text_a.splitlines()[i1:i2]),
            "b_text": "\n".join(text_b.splitlines()[j1:j2]),
        })

    total = max(len(la), len(lb), 1)
    diff_ratio = round(1 - equal / total, 4)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    doc = {
        "schema": SCHEMA,
        "a": {"path": str(args.a), "lines": len(la), "sha256": sha(args.a)},
        "b": {"path": str(args.b), "lines": len(lb), "sha256": sha(args.b)},
        "compared_lines": {"a": len(la), "b": len(lb)},
        "equal_lines": equal,
        "diff_ratio": diff_ratio,
        "diffs": diffs,
    }
    diff_path = args.out_dir / "diff.json"
    diff_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    # 合并稿：以 A 为底，差异处插入 HTML 注释（不干扰 [[Bxx]] / <!-- part --> 解析）
    raw_a, raw_b = text_a.splitlines(), text_b.splitlines()
    out_lines: list[str] = []
    cursor = 0
    for d in diffs:
        i1, i2 = d["a_range"]
        out_lines.extend(raw_a[cursor:i1])
        if d["kind"] == "insert":
            out_lines.append(f"<!-- DIFF {d['n']}: A 缺行，以下取自 B，需回图确认 -->")
            out_lines.extend(raw_b[d["b_range"][0]:d["b_range"][1]])
            out_lines.append(f"<!-- /DIFF {d['n']} -->")
            cursor = i1
        else:
            out_lines.extend(raw_a[i1:i2])
            out_lines.append(f"<!-- DIFF {d['n']}: A/B 不一致，需回图确认 -->")
            cursor = i2
    out_lines.extend(raw_a[cursor:])

    args.transcript.parent.mkdir(parents=True, exist_ok=True)
    args.transcript.write_text("\n".join(out_lines) + "\n", encoding="utf-8")

    print(f"通道 A {len(la)} 行 / 通道 B {len(lb)} 行，一致 {equal} 行，"
          f"差异 {len(diffs)} 处（差异率 {diff_ratio:.1%}）")
    print(f"  diff → {diff_path}")
    print(f"  合并稿 → {args.transcript}")
    for d in diffs[:8]:
        a_t = d["a_text"].replace("\n", " ")[:36]
        b_t = d["b_text"].replace("\n", " ")[:36]
        print(f"  #{d['n']} [{d['kind']}] A:{a_t!r} / B:{b_t!r}")

    if diff_ratio > MAX_DIFF_RATIO:
        print(f"错误：两通道差异率 {diff_ratio:.0%} 超过 {MAX_DIFF_RATIO:.0%}，"
              "疑似读了不同区域，请核对裁切范围后重跑", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
