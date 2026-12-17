#!/usr/bin/env python3
"""确定性规则引擎：把「词表/标点/空格/重复/占位符/合规/形近」编译成代码。

输入转录文本（可含 `<!-- part N -->` 分段标记与 `[[B01]]` 块标记），
输出 hits.json —— 命中列表，**不是结论**，供模型确认或直接采纳。

用法:
    python check_text.py --transcript t.md --rules references/core.toml \
        [--confusables references/confusables.tsv] \
        [--profile references/profile-fund-longimage.toml] \
        [--glossary glossary.tsv] --out hits.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SCHEMA = "image-proofread/hits/1"
RANK = {"blocker": 3, "major": 2, "minor": 1, "info": 0}
CJK = r"\u4e00-\u9fa5"
PART_RE = re.compile(r"<!--\s*part\s+(\d+)\s*-->", re.I)
BLOCK_RE = re.compile(r"^\s*\[\[(B[0-9A-Za-z_-]+)\]\]", re.M)


# ---------------------------------------------------------------- 基础工具

def load_toml(path: Path | None) -> dict:
    if not path:
        return {}
    if tomllib is None:
        raise RuntimeError("需要 Python 3.11+（tomllib）")
    with path.open("rb") as fh:
        return tomllib.load(fh)


def load_tsv(path: Path) -> list[dict]:
    rows = []
    if not path or not path.is_file():
        return rows
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) < 2:
            continue
        rows.append({"col": cols})
    return rows


def context_maps(text: str) -> tuple[list[tuple[int, int]], list[tuple[int, str]]]:
    parts = [(m.start(), int(m.group(1))) for m in PART_RE.finditer(text)]
    blocks = [(m.start(), m.group(1)) for m in BLOCK_RE.finditer(text)]
    return parts, blocks


def locate(pos: int, marks: list[tuple[int, int | str]]):
    cur = None
    for start, val in marks:
        if start <= pos:
            cur = val
        else:
            break
    return cur


def mk(rule: dict, start: int, end: int, text: str, suggest: str, message: str,
       *, severity: str | None = None, kind: str | None = None) -> dict:
    return {
        "rule_id": rule.get("id", "?"),
        "type": kind or rule.get("type", "?"),
        "span": [start, end],
        "text": text,
        "suggest": suggest,
        "message": message,
        "severity": severity or rule.get("severity", "minor"),
        "source": rule.get("source", ""),
    }


# ---------------------------------------------------------------- 规则实现

def build_lexicon_trie(rules: list[dict]) -> dict:
    root: dict = {}
    for rule in rules:
        if rule.get("type") != "lexeme":
            continue
        correct = rule.get("correct", "")
        for wrong in rule.get("wrong", []):
            node = root
            for ch in wrong:
                node = node.setdefault(ch, {})
            node["__end__"] = {"correct": correct, "rule": rule, "wrong": wrong}
    return root


def scan_lexicon(text: str, trie: dict) -> list[dict]:
    hits = []
    i, n = 0, len(text)
    while i < n:
        node = trie
        j = i
        best = None
        while j < n and text[j] in node:
            node = node[text[j]]
            j += 1
            if "__end__" in node:
                best = (j, node["__end__"])
        if best:
            end, payload = best
            wrong, correct = text[i:end], payload["correct"]
            # 正确写法以「错误写法」为前缀时（二永 ⊂ 二永债、光互 ⊂ 光互联），
            # 后面紧跟正确写法的剩余部分就说明这是正确用法，不能报。
            if (correct.startswith(wrong) and end < n
                    and text[end] == correct[len(wrong)]):
                i += 1
                continue
            rule = payload["rule"]
            hits.append(mk(rule, i, end, wrong, correct,
                           rule.get("message", f"易错词，应为「{correct}」")))
            i = end
        else:
            i += 1
    return hits


def scan_bracket(text: str, rule: dict, _ctx) -> list[dict]:
    pairs = [(p[0], p[1]) for p in rule.get("pairs", [])]
    open_map = {o: c for o, c in pairs}
    close_map = {c: o for o, c in pairs}
    stack: list[tuple[str, int]] = []
    paired: set[int] = set()
    for i, ch in enumerate(text):
        if ch in open_map:
            stack.append((ch, i))
        elif ch in close_map:
            want = close_map[ch]
            for k in range(len(stack) - 1, -1, -1):
                if stack[k][0] == want:
                    paired.add(stack[k][1])
                    paired.add(i)
                    del stack[k:]
                    break
    hits = []
    for i, ch in enumerate(text):
        if (ch in open_map or ch in close_map) and i not in paired:
            kind = "缺少配对" if ch in open_map else "多余闭合"
            hits.append(mk(rule, i, i + 1, ch, "",
                           f"括号/引号未配对（{kind}）"))
    return hits


HALF2FULL = {",": "，", ".": "。", ";": "；", ":": "：",
             "?": "？", "!": "！", "(": "（", ")": "）"}


def scan_width(text: str, rule: dict, _ctx) -> list[dict]:
    allowed = set(rule.get("half_to_full", list(HALF2FULL)))
    hits = []
    for i, ch in enumerate(text):
        if ch not in allowed:
            continue
        prev = text[i - 1] if i > 0 else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        prev_cjk = bool(re.match(f"[{CJK}]", prev)) if prev else False
        next_cjk = bool(re.match(f"[{CJK}]", nxt)) if nxt else False
        digit_ctx = prev.isdigit() and nxt.isdigit()
        if digit_ctx:
            continue  # 3.14 / 1,000
        if ch == "." and prev.isdigit():
            continue  # 版本号/小数
        if prev_cjk or next_cjk:
            hits.append(mk(rule, i, i + 1, ch, HALF2FULL.get(ch, ""),
                           f"中文语境应使用全角「{HALF2FULL.get(ch, '')}」"))
    return hits


TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+\-/]*")


def scan_cjk_latin_space(text: str, rule: dict, _ctx) -> list[dict]:
    """按「中英混排 token」整体报一次，而不是逐字符报。

    沪深300指数 → 1 条（300 两侧），而非「深3」「0指」两条。
    """
    allow = [re.compile(p) for p in rule.get("allow_patterns", [])]
    hits = []
    for m in TOKEN_RE.finditer(text):
        s, e = m.span()
        tok = m.group(0)
        before = text[s - 1] if s > 0 else ""
        after = text[e] if e < len(text) else ""
        left = bool(before and re.match(f"[{CJK}]", before))
        right = bool(after and re.match(f"[{CJK}]", after))
        if not (left or right):
            continue
        window = text[max(0, s - 8): e + 8]
        if any(p.search(window) for p in allow):
            continue
        mark = ("\u2423" if left else "") + tok + ("\u2423" if right else "")
        side = "两侧" if left and right else ("左侧" if left else "右侧")
        hits.append(mk(rule, s, e, tok, mark,
                       f"中英文/数字之间建议加空格（{side}）"))
    return hits


DATE_RE = re.compile(r"(?<!\d)(\d{4})\s*([.\-/年])\s*(\d{1,2})(?:\s*([.\-/月])\s*(\d{1,2}))?")


def scan_date(text: str, rule: dict, _ctx) -> list[dict]:
    found = list(DATE_RE.finditer(text))
    seps = {}
    for m in found:
        for g in (m.group(2), m.group(4)):
            if g:
                seps.setdefault(g, m.start())
    if len(seps) < 2:
        return []
    target = min(found, key=lambda m: m.start())
    return [mk(rule, target.start(), target.end(), target.group(0), "",
               "同图内日期分隔符混用（" + " / ".join(sorted(seps)) + "），需统一")]


def scan_repeat(text: str, rule: dict, _ctx) -> list[dict]:
    white = set(rule.get("whitelist", []))
    hits = []
    for pat in (r"([\u4e00-\u9fa5])\1", r"([\u4e00-\u9fa5]{2})\1"):
        for m in re.finditer(pat, text):
            if m.group(0) in white:
                continue
            hits.append(mk(rule, m.start(), m.end(), m.group(0), m.group(1),
                           "连续重复字/词，疑似多打字"))
    return hits


def scan_residue(text: str, rule: dict, _ctx) -> list[dict]:
    hits = []
    for pat in rule.get("patterns", []):
        for m in re.finditer(pat, text, re.M):
            hits.append(mk(rule, m.start(), m.end(), m.group(0).strip(), "",
                           "模板残留/占位符，建议删除"))
    return hits


def flexible(term: str) -> str:
    """允许词内插入空格/间隔号/破折号等干扰字符。"""
    sep = r"[\s\u00b7\u30fb\u2022\u2014\u2013\-\uff0d]*"
    return sep.join(re.escape(c) for c in term)


def scan_comply(text: str, rule: dict, _ctx) -> list[dict]:
    hits = []
    exceptions = [re.compile(p) for p in rule.get("exceptions", [])]
    for term in rule.get("terms", []):
        for m in re.finditer(flexible(term), text):
            window = text[max(0, m.start() - 25): m.end() + 25]
            if any(p.search(window) for p in exceptions):
                continue
            hits.append(mk(rule, m.start(), m.end(), m.group(0), "",
                           f"合规禁用表述「{term}」"))
    return hits


def scan_regex(text: str, rule: dict, _ctx) -> list[dict]:
    hits = []
    for m in re.finditer(rule["pattern"], text, re.M):
        hits.append(mk(rule, m.start(), m.end(), m.group(0),
                       rule.get("suggest", ""), rule.get("message", "")))
    return hits


def scan_fullwidth_digit(text: str, rule: dict, _ctx) -> list[dict]:
    hits = []
    for m in re.finditer(r"[０-９]+", text):
        fixed = m.group(0).translate({0xFF10 + i: 0x30 + i for i in range(10)})
        hits.append(mk(rule, m.start(), m.end(), m.group(0), fixed,
                       "全角数字，应使用半角"))
    return hits


OCR_BUILTIN = [
    (r"(?:[12]O[0-9]{2}|[12][0-9]O[0-9]|[12][0-9]{2}O)\s*年?", "年份中出现字母 O，疑似 0"),
    (r"\d+[Oo]\d+", "数字串中出现字母 O，疑似 0"),
    (r"\d+[lI]\d+", "数字串中出现 l/I，疑似 1"),
    (r"\d+[.,]\d{3}(?!\d)", "千分位与小数点歧义，需人工确认"),
]


def scan_ocr_neighbor(text: str, rule: dict, _ctx) -> list[dict]:
    pats = rule.get("patterns") or OCR_BUILTIN
    hits = []
    for pat in pats:
        p, msg = (pat, "疑似 OCR 混淆字符") if isinstance(pat, str) else pat
        for m in re.finditer(p, text):
            hits.append(mk(rule, m.start(), m.end(), m.group(0), "",
                           msg, severity=rule.get("severity", "info")))
    return hits


def scan_glossary(text: str, rule: dict, ctx) -> list[dict]:
    hits = []
    for item in ctx.get("glossary", []):
        for alias in item["aliases"]:
            for m in re.finditer(re.escape(alias), text):
                hits.append(mk(rule, m.start(), m.end(), alias, item["correct"],
                               "术语不统一（本项目统一用语）"))
    return hits


HANDLERS = {
    "bracket": scan_bracket,
    "width_mix": scan_width,
    "cjk_latin_space": scan_cjk_latin_space,
    "date_sep": scan_date,
    "repeat_char": scan_repeat,
    "residue": scan_residue,
    "comply": scan_comply,
    "regex": scan_regex,
    "fullwidth_digit": scan_fullwidth_digit,
    "ocr_neighbor": scan_ocr_neighbor,
    "glossary_alias": scan_glossary,
}


# ---------------------------------------------------------------- 后处理

def apply_profile(hits: list[dict], profile: dict) -> list[dict]:
    sev = profile.get("severity", {})
    for h in hits:
        if h["rule_id"] in sev:
            h["severity"] = sev[h["rule_id"]]
    return hits


def filter_whitelist(hits: list[dict], text: str, profile: dict) -> list[dict]:
    """只丢弃「落在白名单短语内部」的命中。

    早期实现把白名单匹配到命中前后 ±30 字的窗口上，只要窗口里出现过 Wind/沪深300
    就把命中丢掉——合规条目和错别字只要挨着"数据来源"就会被静默吞掉。
    现在要求白名单短语与命中区间**有重叠**才算豁免。
    """
    pats = [re.compile(p) for p in profile.get("whitelist", [])]
    if not pats:
        return hits
    pad = int(profile.get("whitelist_window", 8))
    kept = []
    for h in hits:
        s, e = h["span"]
        start = max(0, s - pad)
        window = text[start: e + pad]
        exempt = False
        for pat in pats:
            for m in pat.finditer(window):
                ws, we = start + m.start(), start + m.end()
                if ws < e and s < we:  # 与命中区间重叠
                    exempt = True
                    break
            if exempt:
                break
        if not exempt:
            kept.append(h)
    return kept


def finalize(hits: list[dict]) -> list[dict]:
    """同一位置的多个命中合并为一条，保留级别最高者。

    v2.0.0 的旧实现按「起点先到先得」，会把起点更靠后的 blocker 降级塞进
    major 的 also 里——报告上看不到阻塞项，这是最危险的一类丢失。
    """
    if not hits:
        return []
    ordered = sorted(hits, key=lambda x: (x["span"][0], x["span"][1]))
    groups: list[list[dict]] = []
    for h in ordered:
        if groups and h["span"][0] < max(x["span"][1] for x in groups[-1]):
            groups[-1].append(h)
        else:
            groups.append([h])

    out: list[dict] = []
    for group in groups:
        group.sort(key=lambda x: (-RANK.get(x["severity"], 0),
                                  -(x["span"][1] - x["span"][0])))
        win = group[0]
        others = sorted({x["rule_id"] for x in group[1:]})
        if others:
            win["also"] = sorted(set(win.get("also", [])) | set(others))
            win["merged_count"] = len(group)
        out.append(win)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--transcript", type=Path, required=True)
    ap.add_argument("--rules", type=Path, required=True)
    ap.add_argument("--confusables", type=Path, default=None)
    ap.add_argument("--profile", type=Path, default=None)
    ap.add_argument("--glossary", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    if not args.transcript.is_file():
        print(f"错误：转录文件不存在 {args.transcript}", file=sys.stderr)
        return 1

    text = args.transcript.read_text(encoding="utf-8")
    try:
        rules_doc = load_toml(args.rules)
    except Exception as exc:  # noqa: BLE001
        print(f"错误：规则文件无法解析 {args.rules}：{exc}", file=sys.stderr)
        return 2
    rules = rules_doc.get("rule", [])
    try:
        profile = load_toml(args.profile)
    except Exception as exc:  # noqa: BLE001
        print(f"错误：口径文件无法解析 {args.profile}：{exc}", file=sys.stderr)
        return 2

    glossary = []
    for row in load_tsv(args.glossary):
        cols = row["col"]
        if len(cols) >= 2:
            glossary.append({"correct": cols[0].strip(),
                             "aliases": [a.strip() for a in cols[1].split(",") if a.strip()]})
    ctx = {"glossary": glossary}

    parts, blocks = context_maps(text)
    hits: list[dict] = []

    trie = build_lexicon_trie(rules)
    if trie:
        hits += scan_lexicon(text, trie)

    for rule in rules:
        handler = HANDLERS.get(rule.get("type", ""))
        if not handler:
            continue
        try:
            hits += handler(text, rule, ctx)
        except Exception as exc:  # noqa: BLE001
            print(f"错误：规则 {rule.get('id', '?')}（type={rule.get('type')}）"
                  f"配置有误：{type(exc).__name__}: {exc}", file=sys.stderr)
            return 2

    for row in load_tsv(args.confusables):
        cols = row["col"]
        if len(cols) < 2:
            continue
        pattern, suggest = cols[0].strip(), cols[1].strip()
        note = cols[2].strip() if len(cols) > 2 else "形近/OCR 混淆"
        severity = cols[3].strip() if len(cols) > 3 else "major"
        digest = hashlib.md5(pattern.encode("utf-8")).hexdigest()[:4].upper()
        fake_rule = {"id": f"CONF-{digest}",
                     "type": "confusable", "severity": severity,
                     "source": "confusables.tsv"}
        try:
            regex = re.compile(pattern)
        except re.error as exc:
            print(f"错误：confusables 规则 {pattern!r} 不是合法正则：{exc}", file=sys.stderr)
            return 2
        for m in regex.finditer(text):
            hits.append(mk(fake_rule, m.start(), m.end(), m.group(0), suggest, note))

    hits = apply_profile(hits, profile)
    hits = filter_whitelist(hits, text, profile)
    hits = finalize(hits)

    for h in hits:
        s = h["span"][0]
        h["part"] = locate(s, parts) or 1
        h["block"] = locate(s, blocks)
        h["line"] = text.count("\n", 0, s) + 1

    hits.sort(key=lambda h: h["span"][0])
    for i, h in enumerate(hits, 1):
        h["hit_id"] = f"H{i:03d}"

    result = {
        "schema": SCHEMA,
        "profile": args.profile.stem.replace("profile-", "") if args.profile else "default",
        "coverage": {
            "chars": len(text),
            "cjk_chars": len(re.findall(f"[{CJK}]", text)),
            "parts": sorted({p[1] for p in parts}) or [1],
            "blocks": len(blocks),
        },
        "counts": {k: sum(1 for h in hits if h["severity"] == k) for k in RANK},
        "hits": hits,
    }

    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
        c = result["counts"]
        print(f"命中 {len(hits)} 条（blocker {c['blocker']} / major {c['major']} "
              f"/ minor {c['minor']} / info {c['info']}）→ {args.out}")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
