#!/usr/bin/env python3
"""合并：规则命中 + 模型判定 → findings.json（带 y 估算、去重、分级、结论）。

规则命中是「候选」，模型判定是「结论」。合并时：
  - 规则命中若与模型条目位置重合（同 part、y 接近、文本相近）→ 合并
  - blocker/major 必须 recheck=confirmed，否则降级为 info（治"凭印象判硬伤"）
  - 同一 rule_id 的 minor 超过阈值 → 折叠为一条（治"报告被噪声淹没"）
  - verdict 由 severity 分布推导，不允许模型自填

用法:
    python merge_findings.py --manifest m.json --hits hits.json \
        --transcript t.md [--model model.json] [--profile p.toml] --out findings.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from check_text import BLOCK_RE, PART_RE, load_toml  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SCHEMA = "image-proofread/findings/1"
RANK = {"blocker": 3, "major": 2, "minor": 1, "info": 0}
DEFAULT_SUPPRESS = 6


def block_layout(text: str) -> dict[int, list[str]]:
    """part -> 该 part 内 block 顺序表。"""
    parts = [(m.start(), int(m.group(1))) for m in PART_RE.finditer(text)]
    blocks = [(m.start(), m.group(1)) for m in BLOCK_RE.finditer(text)]
    out: dict[int, list[str]] = {}
    for start, bid in blocks:
        cur = 1
        for pstart, pno in parts:
            if pstart <= start:
                cur = pno
            else:
                break
        out.setdefault(cur, []).append(bid)
    for pno in {p for _, p in parts}:
        out.setdefault(pno, [])
    return out


def y_for(part_no: int, block: str | None, manifest: dict, layout: dict) -> tuple[float, bool]:
    """返回 (y 估算, 是否发生段号纠正)。

    旧实现用 `parts.get(part_no) or 第一个段` 静默兜底，导致 part=9 的条目
    被贴上第一段的坐标，报告里指向一个不存在的段。
    """
    parts = {p["id"]: p for p in manifest.get("parts", [])}
    invalid = part_no not in parts
    if invalid:
        part_no = min(parts) if parts else 1
    part = parts[part_no]
    y0, y1 = part["y0"], part["y1"]
    blocks = layout.get(part_no, [])
    if block and block in blocks:
        idx = blocks.index(block)
        total = max(1, len(blocks))
        return round(y0 + (idx + 0.5) / total * (y1 - y0), 1), invalid
    return round((y0 + y1) / 2, 1), invalid


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def load_model(path: Path | None) -> list[dict]:
    if not path or not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("findings", [])
    return data


def to_finding(item: dict, idx: int) -> dict:
    return {
        "id": f"F{idx:03d}",
        "severity": item.get("severity", "minor"),
        "certainty": item.get("certainty", "confirmed"),
        "rule_id": item.get("rule_id", "MODEL"),
        "part": int(item.get("part", 1)),
        "block": item.get("block"),
        "y_est": item.get("y_est"),
        "original": item.get("original") or item.get("text", ""),
        "issue": item.get("message") or item.get("issue", ""),
        "suggest": item.get("suggest", ""),
        "recheck": item.get("recheck", "unverified"),
        "source": item.get("source", "model"),
        "also": item.get("also", []),
    }


def rule_hit_to_finding(hit: dict, manifest: dict, layout: dict) -> dict:
    return {
        "severity": hit["severity"],
        "certainty": "rule",
        "rule_id": hit["rule_id"],
        "part": hit.get("part", 1),
        "block": hit.get("block"),
        "y_est": y_for(hit.get("part", 1), hit.get("block"), manifest, layout)[0],
        "original": hit["text"],
        "issue": hit["message"],
        "suggest": hit.get("suggest", ""),
        "recheck": "rule-deterministic",
        "source": hit.get("source", ""),
        "also": hit.get("also", []),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--hits", type=Path, required=True)
    ap.add_argument("--transcript", type=Path, required=True)
    ap.add_argument("--model", type=Path, default=None)
    ap.add_argument("--profile", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    hits_doc = json.loads(args.hits.read_text(encoding="utf-8"))
    text = args.transcript.read_text(encoding="utf-8")
    profile = load_toml(args.profile)
    layout = block_layout(text)

    raw = [rule_hit_to_finding(h, manifest, layout) for h in hits_doc.get("hits", [])]
    raw += load_model(args.model)

    findings = []
    for item in raw:
        rec = to_finding(item, len(findings) + 1)
        if rec["y_est"] is None:
            rec["y_est"], invalid = y_for(rec["part"], rec["block"], manifest, layout)
            if invalid:
                print(f"警告：条目「{rec['original']}」的段号 {rec['part']} 不在 manifest 中，"
                      f"已归入第 {min(p['id'] for p in manifest['parts'])} 段", file=sys.stderr)
                rec["part"] = min(p["id"] for p in manifest["parts"])
                rec["part_invalid"] = True
        # 硬伤必须有图像回证；否则降级
        if rec["severity"] in ("blocker", "major") and rec["recheck"] not in (
            "confirmed", "rule-deterministic"
        ):
            rec["downgraded_from"] = rec["severity"]
            rec["severity"] = "info"
            rec["issue"] += "（未回图确认，降级待人工核对）"
        findings.append(rec)

    # 去重：同 part、y 差 < 30px、原文相同 → 合并
    merged: list[dict] = []
    for f in sorted(findings, key=lambda x: (x["part"], x["y_est"], -RANK.get(x["severity"], 0))):
        dup = None
        for m in merged:
            if (m["part"] == f["part"]
                    and abs(m["y_est"] - f["y_est"]) < 30
                    and norm(m["original"]) == norm(f["original"])):
                dup = m
                break
        if dup:
            if RANK.get(f["severity"], 0) > RANK.get(dup["severity"], 0):
                f["also"] = sorted(set(dup.get("also", []) + [dup["rule_id"]] + f.get("also", [])))
                f["id"] = dup["id"]
                merged[merged.index(dup)] = f
            else:
                dup["also"] = sorted(set(dup.get("also", []) + [f["rule_id"]] + f.get("also", [])))
        else:
            merged.append(f)

    # 抑制：同类 minor 过多则折叠
    threshold = int(profile.get("suppress", {}).get("minor_group_threshold", DEFAULT_SUPPRESS))
    counts: dict[str, int] = {}
    for f in merged:
        counts[f["rule_id"]] = counts.get(f["rule_id"], 0) + 1
    collapsed, kept = [], []
    for f in merged:
        if f["severity"] == "minor" and counts.get(f["rule_id"], 0) > threshold:
            collapsed.append(f)
        else:
            kept.append(f)
    if collapsed:
        groups: dict[str, list[dict]] = {}
        for f in collapsed:
            groups.setdefault(f["rule_id"], []).append(f)
        for rule_id, items in groups.items():
            positions = "、".join(str(int(i["y_est"])) for i in items[:8])
            kept.append({
                "id": "F000",
                "severity": "minor",
                "certainty": "rule",
                "rule_id": rule_id,
                "part": items[0]["part"],
                "block": items[0]["block"],
                "y_est": items[0]["y_est"],
                "original": f"共 {len(items)} 处",
                "issue": f"同类建议 {len(items)} 处，统一处理即可（y≈{positions}…）",
                "suggest": "全文统一",
                "recheck": "rule-deterministic",
                "source": items[0]["source"],
                "also": [],
                "collapsed_count": len(items),
            })

    kept.sort(key=lambda x: (RANK.get(x["severity"], 0) * -1, x["part"], x["y_est"]))
    for i, f in enumerate(kept, 1):
        f["id"] = f"F{i:03d}"

    counts_by_sev = {k: sum(1 for f in kept if f["severity"] == k) for k in RANK}
    verdict = "reject" if counts_by_sev["blocker"] else (
        "conditional" if counts_by_sev["major"] else "pass"
    )

    result = {
        "schema": SCHEMA,
        "profile": args.profile.stem.replace("profile-", "") if args.profile else "default",
        "method": "image-grounded+rule-checked" if raw else "empty",
        "source": {
            "image": manifest["source"]["path"],
            "sha256": manifest["source"]["sha256"][:16],
            "parts_total": len(manifest.get("parts", [])),
        },
        "coverage": hits_doc.get("coverage", {}),
        "counts": counts_by_sev,
        "verdict": verdict,
        "findings": kept,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"findings {len(kept)} 条（blocker {counts_by_sev['blocker']} / major "
        f"{counts_by_sev['major']} / minor {counts_by_sev['minor']} / info "
        f"{counts_by_sev['info']}） verdict={verdict} → {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
