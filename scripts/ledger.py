#!/usr/bin/env python3
"""问题台账：跨轮跟踪，抓「改稿引入新错」和「上轮已修又复发」。

实战里最常见的两类漏检：
  1. 上一轮改过的地方，这一轮又错了（改稿引入新错）
  2. 上一轮明明修好了，这一轮又变回去（复发）
这两个都靠记忆记不住，必须有台账。

台账与「一张图」绑定（记 image_sha）。换图必须显式 --reset，
否则上一张图的待修项会被当成这一张的，结论全错。

用法:
    python ledger.py --ledger ledger.toml --findings findings.json --round 2
    python ledger.py --ledger ledger.toml --findings findings.json --round 2 --confirm-fixed
    python ledger.py --ledger ledger.toml --findings findings.json --round 1 --reset
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

FIELDS = ("id", "rule_id", "severity", "part", "y_est", "original", "issue",
          "suggest", "status", "first_seen_round", "last_seen_round",
          "introduced_by_fix", "note")


def norm(s: str) -> str:
    return "".join(ch for ch in (s or "") if not ch.isspace())


def load(path: Path) -> tuple[list[dict], dict]:
    if not path.is_file() or tomllib is None:
        return [], {}
    with path.open("rb") as fh:
        doc = tomllib.load(fh)
    meta = {k: doc[k] for k in ("image_sha", "source_name") if k in doc}
    return doc.get("item", []), meta


def dump(path: Path, items: list[dict], meta: dict) -> None:
    lines = [
        "# 问题台账（由 scripts/ledger.py 维护，手改请保持字段名）",
        "# status: open 未处理 / fixed 已修 / reopened 复发 / not_found 本轮未复现 / wontfix 不修",
        "# 台账绑定单张图：换图请加 --reset，否则跨图混算。",
        "",
    ]
    for key in ("image_sha", "source_name"):
        if key in meta:
            safe = str(meta[key]).replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'{key} = "{safe}"')
    lines.append("")
    for it in items:
        lines.append("[[item]]")
        for key in FIELDS:
            if key not in it:
                continue
            val = it[key]
            if isinstance(val, bool):
                lines.append(f"{key} = {'true' if val else 'false'}")
            elif isinstance(val, (int, float)):
                lines.append(f"{key} = {val}")
            else:
                safe = str(val).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
                lines.append(f'{key} = "{safe}"')
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def match(item: dict, finding: dict) -> bool:
    """同一段 + 同规则 + 原文相同 → 同一问题。

    只按原文匹配，不按 y 邻近匹配：同一块里有 3 处中英空格是 3 个待修项，
    按 y 合并会把 2 处没改的吞掉，台账就失真了。
    强制要求同段：同一处错字出现在两段是两个待修项。
    """
    if item.get("rule_id") != finding.get("rule_id"):
        return False
    if int(item.get("part", -1)) != int(finding.get("part", -2)):
        return False
    return norm(item.get("original", "")) == norm(finding.get("original", ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", type=Path, required=True)
    ap.add_argument("--findings", type=Path, required=True)
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument("--confirm-fixed", action="store_true",
                    help="把本轮未复现的 open 项标记为 fixed（需人工确认改稿已完成）")
    ap.add_argument("--reset", action="store_true",
                    help="换图时重置台账（丢弃旧条目）")
    args = ap.parse_args()

    items, meta = load(args.ledger)
    doc = json.loads(args.findings.read_text(encoding="utf-8"))
    findings = doc.get("findings", [])
    src = doc.get("source", {})
    cur_sha = src.get("sha256", "")
    cur_name = Path(src.get("image", "")).name

    if args.reset:
        items, meta = [], {}

    if meta.get("image_sha") and cur_sha and meta["image_sha"] != cur_sha:
        print(
            f"错误：台账绑定的是另一张图（{meta.get('source_name', '?')} "
            f"sha={meta['image_sha']}），当前是 {cur_name} sha={cur_sha}。\n"
            f"      换图请加 --reset；同一张图改稿请沿用原台账。",
            file=sys.stderr,
        )
        return 3

    meta = {"image_sha": cur_sha or meta.get("image_sha", ""), "source_name": cur_name}

    for f in findings:
        f.setdefault("y_est", 0)

    reopened, new_items, seen = [], [], set()

    for f in findings:
        hit = None
        for idx, it in enumerate(items):
            if idx in seen:
                continue
            if match(it, f):
                hit = idx
                break
        if hit is None:
            rec = {
                "id": f"L{len(items) + 1:03d}",
                "rule_id": f.get("rule_id", "MODEL"),
                "severity": f.get("severity", "minor"),
                "part": int(f.get("part", 1)),
                "y_est": float(f.get("y_est", 0)),
                "original": f.get("original", ""),
                "issue": f.get("issue", ""),
                "suggest": f.get("suggest", ""),
                "status": "open",
                "first_seen_round": args.round,
                "last_seen_round": args.round,
                "introduced_by_fix": args.round > 1,
            }
            items.append(rec)
            new_items.append(rec)
        else:
            seen.add(hit)
            it = items[hit]
            prev = it.get("status", "open")
            it["last_seen_round"] = args.round
            it["severity"] = f.get("severity", it.get("severity", "minor"))
            if prev == "fixed":
                it["status"] = "reopened"
                reopened.append(it)
            elif prev in ("open", "reopened", "not_found"):
                it["status"] = "open"

    not_found = []
    for idx, it in enumerate(items):
        if idx in seen:
            continue
        if it.get("status") == "open" and int(it.get("last_seen_round", 0)) < args.round:
            it["status"] = "fixed" if args.confirm_fixed else "not_found"
            not_found.append(it)

    dump(args.ledger, items, meta)

    counts: dict[str, int] = {}
    for it in items:
        counts[it.get("status", "open")] = counts.get(it.get("status", "open"), 0) + 1

    print(f"第 {args.round} 轮台账已更新 → {args.ledger}（{cur_name or '?'}）")
    print("  状态：" + ("  ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "空"))
    if reopened:
        print(f"  ⚠ 复发 {len(reopened)} 条（上轮已修又出现）：")
        for it in reopened:
            print(f"    - {it['id']} {it['rule_id']} `{it['original']}` @段{it['part']}")
    if new_items:
        new_by_fix = [x for x in new_items if x["introduced_by_fix"]]
        print(f"  新增 {len(new_items)} 条（其中改稿引入 {len(new_by_fix)} 条）")
        for it in new_by_fix:
            print(f"    - {it['id']} {it['rule_id']} `{it['original']}` @段{it['part']}")
    if not_found:
        label = "已标记 fixed" if args.confirm_fixed else "本轮未复现（not_found，待确认）"
        print(f"  {len(not_found)} 条{label}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
