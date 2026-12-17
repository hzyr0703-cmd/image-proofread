#!/usr/bin/env python3
"""图片预处理：可读性预检 + EXIF 矫正 + 自适应分段 + manifest 落盘。

替代 v1 的 slice_image.py。差异：
  - 不依赖 sips（Windows/Linux 可用）
  - 强制 exif_transpose，手机竖拍图不再切错方向
  - 自适应段高：按实测行高估算，而非固定 1400px
  - 尾段过短（< 35% 段高）并入前一段，不再产出残片
  - 落 manifest.json，供 verify_report.py 校验覆盖
  - 默认输出到临时工作区，不污染原图目录

用法:
    python prep_image.py <图片路径> [选项]

    --out-dir DIR        输出目录（默认 <temp>/image-proofread/<stem>-<sha8>）
    --seg-h auto|N       段高，默认 auto
    --overlap N          重叠像素，默认 80
    --target-lines N     auto 模式下每段目标行数，默认 32
    --min-font-px N      等效字号下限，低于即判不可校对，默认 10
    --probe-only         只输出 manifest JSON 到 stdout，不写文件
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover
    print("错误：需要 Pillow（python -m pip install pillow）", file=sys.stderr)
    sys.exit(1)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SCHEMA = "image-proofread/manifest/1"
DEFAULT_SEG_H = 1400
TAIL_MERGE_RATIO = 0.35
MIN_SEG_H, MAX_SEG_H = 600, 2400


def estimate_geometry(img: Image.Image) -> dict:
    """行投影估算「行距(pitch)」与「字高(glyph)」。

    只压缩宽度、保留纵向分辨率——纵向像素即原图 y 像素，无需换算。
    """
    w, h = img.size
    target_w = 256
    scale = w / target_w if w > target_w else 1.0
    small = img.convert("L")
    if scale > 1:
        small = small.resize((target_w, h), Image.BOX)

    sw, sh = small.size
    px = small.load()
    ink_threshold = 200
    min_ink = max(2, int(sw * 0.008))

    rows = []
    for y in range(sh):
        c = 0
        for x in range(sw):
            if px[x, y] < ink_threshold:
                c += 1
        rows.append(c)

    runs, start = [], None
    for y, c in enumerate(rows):
        if c >= min_ink:
            if start is None:
                start = y
        else:
            if start is not None:
                runs.append((start, y))
                start = None
    if start is not None:
        runs.append((start, sh))

    glyphs = [y1 - y0 for y0, y1 in runs if 2 <= (y1 - y0) <= 160]
    pitches = [
        runs[i + 1][0] - runs[i][0]
        for i in range(len(runs) - 1)
        if 4 <= (runs[i + 1][0] - runs[i][0]) <= 400
    ]

    def median(vals: list[int]) -> float:
        if not vals:
            return 0.0
        vals = sorted(vals)
        return float(vals[len(vals) // 2])

    return {
        "line_count": len(runs),
        "pitch_est": round(median(pitches), 1),
        "glyph_est": round(median(glyphs), 1),
        "runs": runs,          # 原图 y 坐标（只压宽度，高度不变）
    }


def estimate_contrast(img: Image.Image) -> float:
    """WCAG 对比度：取亮度 5 分位为前景、95 分位为背景后计算。

    不用均值/聚类均值：抗锯齿像素会把前景均值往上拉，导致 4.5:1 的正文被误判成
    2.7:1。分位数对边缘像素不敏感，结果与设计工具的取色一致。
    """
    g = img.convert("L")
    hist = g.histogram()
    total = sum(hist)
    if total == 0:
        return 1.0

    def tone_from_dark(q: float) -> int:
        target = max(1.0, total * q)
        acc = 0
        for v, c in enumerate(hist):
            acc += c
            if acc >= target:
                return v
        return 0

    def tone_from_light(q: float) -> int:
        target = max(1.0, total * q)
        acc = 0
        for v in range(255, -1, -1):
            acc += hist[v]
            if acc >= target:
                return v
        return 255

    # 取「有实质像素量」的最暗/最亮两端，而不是固定分位：
    # 小字图墨迹可能只占 3%，固定 5 分位会直接落到背景色上。
    lo_v, hi_v = tone_from_dark(0.001), tone_from_light(0.001)
    if hi_v - lo_v < 20:
        return 1.0

    def lin(v: float) -> float:
        v = v / 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    hi, lo = lin(hi_v), lin(lo_v)
    return round((hi + 0.05) / (lo + 0.05), 2)


def plan_segments(height: int, seg_h: int, overlap: int) -> list[tuple[int, int]]:
    if seg_h <= overlap:
        raise ValueError("段高必须大于重叠")
    spans: list[tuple[int, int]] = []
    y = 0
    while y < height:
        y2 = min(y + seg_h, height)
        spans.append((y, y2))
        if y2 >= height:
            break
        y = y2 - overlap
    # 尾段过短则并入前一段
    if len(spans) > 1:
        last_y0, last_y1 = spans[-1]
        if (last_y1 - last_y0) < max(200, int(seg_h * TAIL_MERGE_RATIO)):
            spans[-2] = (spans[-2][0], last_y1)
            spans.pop()
    return spans


def build(image_path: Path, args) -> tuple[dict, Image.Image]:
    raw = Image.open(image_path)
    exif_orientation = raw.getexif().get(274)
    img = ImageOps.exif_transpose(raw)
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")

    w, h = img.size
    if w * h > 90_000_000:
        print(f"警告：图片 {w}x{h} 超过 9,000 万像素，可能很慢", file=sys.stderr)

    geo = estimate_geometry(img)
    contrast = estimate_contrast(img)
    pitch = geo["pitch_est"] or 0
    glyph = geo["glyph_est"] or 0

    font_px = glyph  # 纵向未缩放，gleyph 高度即原图像素

    min_font = args.min_font_px
    reasons = []
    if h < 300 or w < 200:
        verdict = "reject"
        reasons.append(f"尺寸异常 {w}x{h}，不像可校对的内容图")
    elif geo["line_count"] == 0:
        verdict = "reject"
        reasons.append("未检出任何文本行，可能是空白图/纯图片（非文字图）")
    elif font_px and font_px < min_font:
        verdict = "reject"
        reasons.append(f"字高约 {font_px}px < 下限 {min_font}px，识别不可靠")
    elif font_px and font_px < min_font * 1.6:
        verdict = "warn"
        reasons.append(f"字高约 {font_px}px 偏小，建议提供更高分辨率")
    elif contrast < 3.0:
        verdict = "warn"
        reasons.append(f"对比度约 {contrast}:1，文字与背景区分度不足")
    else:
        verdict = "ok"

    if args.seg_h == "auto":
        if pitch >= 6:
            seg_h = int(pitch * args.target_lines)
            seg_h = max(MIN_SEG_H, min(MAX_SEG_H, seg_h))
            mode = "adaptive"
            reason = f"实测行距≈{pitch}px × {args.target_lines} 行 = {seg_h}px"
        else:
            seg_h = DEFAULT_SEG_H
            mode = "fallback"
            reason = "未检出稳定行距，回退默认 1400px"
    else:
        seg_h = int(args.seg_h)
        mode = "manual"
        reason = f"手动指定 {seg_h}px"

    if seg_h <= args.overlap * 2:
        seg_h = args.overlap * 3
        reason += f"（段高过小，抬高至 {seg_h}px）"

    spans = plan_segments(h, seg_h, args.overlap)
    sha = hashlib.sha256(image_path.read_bytes()).hexdigest()

    stem = image_path.stem
    out_dir = Path(args.out_dir) if args.out_dir else (
        Path(tempfile.gettempdir()) / "image-proofread" / f"{stem}-{sha[:8]}"
    )

    manifest = {
        "schema": SCHEMA,
        "source": {
            "path": str(image_path.resolve()),
            "sha256": sha,
            "width": w,
            "height": h,
            "exif_orientation": exif_orientation,
            "orientation_applied": exif_orientation not in (None, 1),
        },
        "slicing": {
            "mode": mode,
            "seg_h": seg_h,
            "overlap": args.overlap,
            "reason": reason,
            "pitch_est": pitch,
            "glyph_est": glyph,
            "line_count_est": geo["line_count"],
        },
        "readability": {
            "est_font_px": font_px,
            "contrast_ratio": contrast,
            "verdict": verdict,
            "reasons": reasons,
        },
        "out_dir": str(out_dir.resolve()),
        "parts": [
            {
                "id": i + 1,
                "filename": f"{stem}_part{i + 1:02d}.png",
                "y0": y0,
                "y1": y1,
                "text_lines_est": sum(1 for r0, r1 in geo["runs"] if r0 >= y0 and r1 <= y1),
            }
            for i, (y0, y1) in enumerate(spans)
        ],
        "needs_review": verdict == "reject",
    }
    return manifest, img


def seg_h_arg(value: str):
    if str(value).strip().lower() == "auto":
        return "auto"
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"--seg-h 需为 auto 或正整数，收到 {value!r}")
    if not (200 <= n <= 20000):
        raise argparse.ArgumentTypeError("--seg-h 超出合理范围（200–20000）")
    return n


def main() -> int:
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("image", type=Path)
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--seg-h", type=seg_h_arg, default="auto")
    ap.add_argument("--overlap", type=int, default=80)
    ap.add_argument("--target-lines", type=int, default=32)
    ap.add_argument("--min-font-px", type=float, default=8.0)
    ap.add_argument("--probe-only", action="store_true")
    args = ap.parse_args()
    if not (0 <= args.overlap <= 1000):
        ap.error("--overlap 需在 0–1000 之间")
    if not (5 <= args.target_lines <= 200):
        ap.error("--target-lines 需在 5–200 之间")
    if args.min_font_px <= 0:
        ap.error("--min-font-px 需为正数")

    if not args.image.is_file():
        print(f"错误：文件不存在 {args.image}", file=sys.stderr)
        return 1

    try:
        manifest, img = build(args.image, args)
    except Exception as exc:  # noqa: BLE001
        print(f"错误：无法处理图片（{exc}）", file=sys.stderr)
        return 1

    if args.probe_only:
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0

    out_dir = Path(manifest["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    w = manifest["source"]["width"]

    # 复用目录时清掉上一轮的残留分段：段高变小会多出文件，段高变大则留下孤儿，
    # agent 按目录取图就会读到不属于本次的裁图。
    keep = {p["filename"] for p in manifest["parts"]}
    stale = [f for f in out_dir.glob(f"{args.image.stem}_part*.png")
             if f.name not in keep]
    for f in stale:
        f.unlink(missing_ok=True)
    if stale:
        print(f"已清理上一轮残留分段 {len(stale)} 个")
    for part in manifest["parts"]:
        path = out_dir / part["filename"]
        img.crop((0, part["y0"], w, part["y1"])).save(path, format="PNG")
        part["path"] = str(path)

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    rd = manifest["readability"]
    print(
        f"原图 {w}x{manifest['source']['height']}"
        f"（EXIF={manifest['source']['exif_orientation']}）"
        f" → {len(manifest['parts'])} 段，段高 {manifest['slicing']['seg_h']}px，"
        f"重叠 {manifest['slicing']['overlap']}px"
    )
    print(f"可读性：{rd['verdict']}  等效字号≈{rd['est_font_px']}px  对比度≈{rd['contrast_ratio']}:1")
    for r in rd["reasons"]:
        print(f"  ! {r}")
    for part in manifest["parts"]:
        print(f"  [{part['id']}] {part['filename']}  y {part['y0']}-{part['y1']}"
              f"  预估 {part['text_lines_est']} 行")
    print(f"manifest: {manifest_path}")
    if manifest["needs_review"]:
        print("结论：不建议直接校对，请先按要求提供更高分辨率/更清晰的原图。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
