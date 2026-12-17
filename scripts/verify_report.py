#!/usr/bin/env python3
"""交付 gate：校验「真的做完了」，不评价「做得好不好」。

退出码:
  0  通过
  2  缺文件（manifest / transcript / findings / report 任一）
  3  报告 frontmatter 缺必填字段
  4  parts_checked 与 manifest 的段不一致（有段没读）
  5  某段在转录中没有任何文本块（疑似整段漏读）
  6  结论自相矛盾（verdict=pass 却有 blocker；或 blocker 未回图确认）
  7  数值与实算不符（blocks_read/chars_transcribed/段号）
  8  声称双通道但证据缺失或被改动

用法:
    python verify_report.py --workspace <目录>
    python verify_report.py --manifest m.json --transcript t.md \
        --findings findings.json --report report.md
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from check_text import BLOCK_RE, PART_RE  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REQUIRED = ["schema", "method", "grounding", "parts_checked", "rounds_run", "verdict"]
ALLOWED_METHOD = {"image-grounded+rule-checked", "dual-grounded+rule-checked"}
FM_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)


def parse_frontmatter(text: str) -> dict:
    m = FM_RE.match(text)
    if not m:
        return {}
    data: dict[str, object] = {}
    for line in m.group(1).splitlines():
        if ":" not in line or line.strip().startswith("#"):
            continue
        key, val = line.split(":", 1)
        key, val = key.strip(), val.strip()
        if val.startswith("[") and val.endswith("]"):
            data[key] = [int(n) for n in re.findall(r"-?\d+", val)]
        elif val.lower() in ("true", "false"):
            data[key] = val.lower() == "true"
        else:
            data[key] = val.strip("\"'")
    return data


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_dual_evidence(ws: Path | None, report_dir: Path) -> tuple[bool, str]:
    """双通道必须留下可核验的证据：两份原始转录 + 一份真实算过的 diff。

    只要求"存在 diff.json"不够——文件可以手写。这里比对 diff.json 里记录的
    sha256 与两份转录的实际哈希，确保"比的是这两份"。
    """
    base = (ws / "channels") if ws else (report_dir / "channels")
    a, b, d = base / "a.md", base / "b.md", base / "diff.json"
    for path, name in ((a, "channels/a.md"), (b, "channels/b.md"), (d, "channels/diff.json")):
        if not path.is_file():
            return False, f"缺少 {name}"
    try:
        doc = json.loads(d.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return False, f"diff.json 解析失败：{exc}"
    if doc.get("schema") != "image-proofread/channel-diff/1":
        return False, f"diff.json schema 非法：{doc.get('schema')!r}"
    cl = doc.get("compared_lines") or {}
    if not (int(cl.get("a", 0)) > 0 and int(cl.get("b", 0)) > 0):
        return False, "diff.json 未记录实际比对行数"
    for key, path in (("a", a), ("b", b)):
        recorded = (doc.get(key) or {}).get("sha256")
        if not recorded:
            return False, f"diff.json 缺 {key}.sha256"
        if recorded != _sha(path):
            return False, (f"{key}.md 在比对后被改动（sha 不符），请重跑 merge_channels")
    return True, ""


def blocks_per_part(text: str) -> dict[int, int]:
    parts = [(m.start(), int(m.group(1))) for m in PART_RE.finditer(text)]
    counts: dict[int, int] = {}
    for m in BLOCK_RE.finditer(text):
        cur = 1
        for pstart, pno in parts:
            if pstart <= m.start():
                cur = pno
            else:
                break
        counts[cur] = counts.get(cur, 0) + 1
    return counts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", type=Path, default=None)
    ap.add_argument("--manifest", type=Path, default=None)
    ap.add_argument("--transcript", type=Path, default=None)
    ap.add_argument("--findings", type=Path, default=None)
    ap.add_argument("--report", type=Path, default=None)
    ap.add_argument("--min-cjk-per-line", type=float, default=2.0,
                    help="转录密度下界（汉字/预估行）。海报等稀疏版式可调低到 1.0；0 表示不检查")
    args = ap.parse_args()

    ws = args.workspace
    mf = args.manifest or (ws / "manifest.json" if ws else None)
    tr = args.transcript or (ws / "transcript.md" if ws else None)
    fd = args.findings or (ws / "findings.json" if ws else None)
    rp = args.report or (ws / "report.md" if ws else None)

    for path, name in ((mf, "manifest"), (tr, "transcript"), (fd, "findings"), (rp, "report")):
        if not path or not path.is_file():
            print(f"[2] 缺少 {name}: {path}", file=sys.stderr)
            return 2

    manifest = json.loads(mf.read_text(encoding="utf-8"))
    findings_doc = json.loads(fd.read_text(encoding="utf-8"))
    transcript = tr.read_text(encoding="utf-8")
    report = rp.read_text(encoding="utf-8")

    fm = parse_frontmatter(report)
    missing = [k for k in REQUIRED if k not in fm]
    if missing:
        print(f"[3] 报告 frontmatter 缺字段: {', '.join(missing)}", file=sys.stderr)
        return 3

    if not fm.get("rounds_run"):
        print("[3] rounds_run 为空：没有声明实际执行的轮次", file=sys.stderr)
        return 3
    if str(fm.get("method", "")) not in ALLOWED_METHOD:
        print(f"[3] method 非法：{fm.get('method')!r}"
              "（应为 image-grounded+rule-checked 或 dual-grounded+rule-checked）",
              file=sys.stderr)
        return 3

    part_ids = sorted(int(p["id"]) for p in manifest.get("parts", []))
    checked = fm.get("parts_checked")
    if not isinstance(checked, list):
        print("[3] parts_checked 不是列表", file=sys.stderr)
        return 3
    checked_set, part_set = set(checked), set(part_ids)
    if checked_set != part_set:
        print(
            f"[4] 段覆盖不符：manifest={part_ids} checked={sorted(checked_set)} "
            f"（missing={sorted(part_set - checked_set)}）",
            file=sys.stderr,
        )
        return 4

    # 双通道：证据必须能对上
    if str(fm.get("method", "")).startswith("dual"):
        ok, why = check_dual_evidence(ws, rp.parent)
        if not ok:
            print(f"[8] 声称双通道转录，但{why}", file=sys.stderr)
            return 8

    counts = blocks_per_part(transcript)
    empty = [p for p in part_ids if counts.get(p, 0) == 0]
    if empty:
        print(f"[5] 这些段在转录中没有任何文本块，疑似整段漏读: {empty}", file=sys.stderr)
        return 5

    # 转录密度：用 prep_image 的图像侧行数预估做下界，抓"只读了几行就交差"
    lines_est = sum(int(p.get("text_lines_est", 0)) for p in manifest.get("parts", []))
    body = re.sub(r"<!--.*?-->", "", transcript, flags=re.S)
    cjk = len(re.findall(r"[\u4e00-\u9fa5]", body))
    floor = args.min_cjk_per_line
    if floor > 0 and lines_est >= 10 and cjk / lines_est < floor:
        print(f"[5] 转录密度异常：{cjk} 个汉字 / 预估 {lines_est} 行 "
              f"= {cjk / lines_est:.1f} 字/行（下界 {floor}），疑似大量漏读", file=sys.stderr)
        return 5

    fs = findings_doc.get("findings", [])
    blockers = [f for f in fs if f.get("severity") == "blocker"]
    verdict = str(fm.get("verdict", "")).strip()
    if verdict == "pass" and blockers:
        print(f"[6] verdict=pass 但存在 {len(blockers)} 条 blocker（结论矛盾）", file=sys.stderr)
        return 6
    unconfirmed = [f for f in blockers if f.get("recheck") not in ("confirmed", "rule-deterministic")]
    if unconfirmed:
        print(f"[6] 有 {len(unconfirmed)} 条 blocker 未回图确认: "
              f"{[f.get('id') for f in unconfirmed]}", file=sys.stderr)
        return 6
    if verdict == "reject" and not blockers:
        print("[6] verdict=reject 但无 blocker（结论矛盾）", file=sys.stderr)
        return 6

    # ── 数值一致性：声明的统计量必须与实算一致，否则 frontmatter 只是装饰 ──
    declared_blocks = fm.get("blocks_read")
    if declared_blocks is not None and int(declared_blocks) != sum(counts.values()):
        print(f"[7] blocks_read 声明 {declared_blocks} 与实算 {sum(counts.values())} 不符",
              file=sys.stderr)
        return 7

    declared_chars = fm.get("chars_transcribed")
    actual_chars = len(transcript)
    if declared_chars is not None:
        declared_chars = int(declared_chars)
        if actual_chars and abs(declared_chars - actual_chars) / actual_chars > 0.25:
            print(f"[7] chars_transcribed 声明 {declared_chars} 与转录实际 {actual_chars} "
                  f"相差超过 25%", file=sys.stderr)
            return 7

    bad_part = [f.get("id") for f in fs
                if int(f.get("part", 0)) not in part_set or f.get("part_invalid")]
    if bad_part:
        print(f"[7] 以下条目的段号不在 manifest 中：{bad_part}", file=sys.stderr)
        return 7

    print(
        f"[0] ok  parts={part_ids}  blocks={counts}  "
        f"findings={len(fs)}  verdict={verdict}  method={fm.get('method')}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
