#!/usr/bin/env python3
"""把 skill 目录打成可分发 .skill（zip），并在打包前做结构校验。

校验项与 Agent Skills 规范对齐：
  - name 与目录名一致，描述 ≤1024 字符，SKILL.md ≤500 行
  - SKILL.md 里引用的 references/ 路径都真实存在
  - 必需文件齐全（SKILL.md + 全部 scripts）

默认排除 tests/（agent 会扫描 skill 目录，测试是噪音）；需要时加 --with-tests。

用法:
    python scripts/package.py                  # 输出到上一级目录
    python scripts/package.py --out dist/      # 指定目录
    python scripts/package.py --with-tests
"""
from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"__pycache__", ".git", ".idea", ".vscode"}
SKIP_SUFFIX = {".pyc", ".pyo", ".skill", ".zip"}


def parse_frontmatter(text: str) -> tuple[dict, int]:
    if not text.startswith("---"):
        return {}, 0
    end = text.find("\n---", 3)
    if end < 0:
        return {}, 0
    fm = {}
    for line in text[3:end].splitlines():
        if ":" in line and not line.strip().startswith("#"):
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip().strip("\"'")
    return fm, end


def validate() -> list[str]:
    errors: list[str] = []
    skill_md = ROOT / "SKILL.md"
    if not skill_md.is_file():
        return ["缺少 SKILL.md"]

    text = skill_md.read_text(encoding="utf-8")
    fm, _ = parse_frontmatter(text)
    pkg = fm.get("name", "")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", pkg or ""):
        errors.append(f"name 不合规：{pkg!r}（小写字母/数字/连字符，且不与连字符首尾相接）")
    if pkg != ROOT.name:
        print(f"提示：源目录名 {ROOT.name!r} 与 skill name {pkg!r} 不同，"
              f"包内顶层目录将使用 {pkg!r}")
    desc = fm.get("description", "")
    if not (0 < len(desc) <= 1024):
        errors.append(f"description 长度 {len(desc)} 不在 1–1024")
    if text.count("\n") + 1 > 500:
        errors.append(f"SKILL.md {text.count(chr(10)) + 1} 行，超过 500 行上限")

    # 只校验"看起来是真实文件名"的引用，跳过 references/... 这类举例写法
    for ref in set(re.findall(r"references/[A-Za-z0-9_.\-]+\.(?:md|toml|tsv)", text)):
        if not (ROOT / ref).is_file():
            errors.append(f"SKILL.md 引用了不存在的文件：{ref}")

    for need in ("scripts/prep_image.py", "scripts/check_text.py",
                 "scripts/merge_findings.py", "scripts/render_report.py",
                 "scripts/verify_report.py"):
        if not (ROOT / need).is_file():
            errors.append(f"缺少脚本：{need}")
    return errors


def collect(with_tests: bool) -> list[Path]:
    files = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.suffix in SKIP_SUFFIX:
            continue
        if not with_tests and rel.parts and rel.parts[0] == "tests":
            continue
        files.append(path)
    return files


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT.parent)
    ap.add_argument("--with-tests", action="store_true")
    args = ap.parse_args()

    errors = validate()
    if errors:
        print("结构校验未通过：", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 2

    fm, _ = parse_frontmatter((ROOT / "SKILL.md").read_text(encoding="utf-8"))
    pkg = fm.get("name", ROOT.name)

    files = collect(args.with_tests)
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / f"{pkg}.skill"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, f"{pkg}/{f.relative_to(ROOT).as_posix()}")

    size_kb = target.stat().st_size / 1024
    print(f"已打包 {len(files)} 个文件 → {target}（{size_kb:.1f} KB）")
    for f in files:
        print(f"  {f.relative_to(ROOT).as_posix()}")

    with zipfile.ZipFile(target) as zf:
        names = zf.namelist()
        assert f"{pkg}/SKILL.md" in names, "包内缺 SKILL.md"
        if not args.with_tests:
            assert not any("/tests/" in n for n in names), "tests 未被排除"
    print("包内校验：SKILL.md 存在、tests 已排除 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
