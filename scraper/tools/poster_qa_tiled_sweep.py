#!/usr/bin/env python3
"""海报 QR 残留验收扫描（poster-background-redaction 产线验收标准）。

背景：render_posters.py 的内置 QR 校验只做全图单次 detectAndDecode，
HIREP 模板固定槽位 QR（如 [934,1317,1021,1404]）需放大+上下文 pad 才能解出，
单次全图检测会漏（2026-12-30 H14 批 4/14 漏网）。本脚本实现两级扫描：

  1. 几何检测：cv2.QRCodeDetector 三级 detect（multi→single→detect-only），
     命中框再做 3x 放大 + pad 上下文解码确认；
  2. 全图分块扫描：tile 480px / 步进 400px，2x INTER_CUBIC 放大后解码。

验收口径：两级均无可解码 payload 才算 PASS；仅几何命中但不可解码 = WARN
（装饰性纹理误报，需目检），有 payload = FAIL。

用法：
  python3 tools/poster_qa_tiled_sweep.py <图片|目录|清单.json>... [-o report.json]
  清单 JSON 支持：路径列表、{"images": [...]}（元素为路径字符串或含 source 键）。
退出码：0 = 全部 PASS/WARN；1 = 存在 FAIL；2 = 用法/输入错误。

解释器：cv2 依赖 mise python3.12 或 OCR venv（系统 3.15 无 cv2）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2

TILE = 480
STEP = 400
UPSCALE = 2
CONTEXT_PAD = 40


def detect_qr_rects(img) -> list[list[int]]:
    """几何检测：返回候选框 [x0,y0,x1,y1]（detect-only 命中含误报，需解码确认）。"""
    det = cv2.QRCodeDetector()
    rects: list[list[int]] = []
    try:
        ok, _, points, _ = det.detectAndDecodeMulti(img)
        if points is not None:
            for i, pt in enumerate(points):
                if ok[i] if hasattr(ok, "__len__") else ok:
                    xs, ys = pt[:, 0], pt[:, 1]
                    rects.append([int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())])
    except cv2.error:
        pass
    if not rects:
        try:
            found, points = det.detect(img)
            if found and points is not None:
                for pt in points:
                    xs, ys = pt[:, 0], pt[:, 1]
                    rects.append([int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())])
        except cv2.error:
            pass
    return rects


def decode_region(img, x0: int, y0: int, x1: int, y1: int, upscale: float) -> str:
    det = cv2.QRCodeDetector()
    h, w = img.shape[:2]
    crop = img[max(0, y0 - CONTEXT_PAD):min(h, y1 + CONTEXT_PAD),
               max(0, x0 - CONTEXT_PAD):min(w, x1 + CONTEXT_PAD)]
    if crop.shape[0] < 60 or crop.shape[1] < 60:
        return ""
    big = cv2.resize(crop, None, fx=upscale, fy=upscale, interpolation=cv2.INTER_CUBIC)
    try:
        data, _, _ = det.detectAndDecode(big)
        return data or ""
    except cv2.error:
        return ""


def tiled_decode(img) -> list[str]:
    """全图分块放大解码：返回全部可解码 payload（去重）。"""
    det = cv2.QRCodeDetector()
    h, w = img.shape[:2]
    payloads: list[str] = []
    for y in range(0, h, STEP):
        for x in range(0, w, STEP):
            crop = img[y:min(h, y + TILE), x:min(w, x + TILE)]
            if crop.shape[0] < 60 or crop.shape[1] < 60:
                continue
            big = cv2.resize(crop, None, fx=UPSCALE, fy=UPSCALE, interpolation=cv2.INTER_CUBIC)
            try:
                data, _, _ = det.detectAndDecode(big)
            except cv2.error:
                continue
            if data and data not in payloads:
                payloads.append(data)
    return payloads


def sweep_image(path: Path) -> dict:
    img = cv2.imread(str(path))
    if img is None:
        return {"path": str(path), "verdict": "ERROR", "error": "unreadable"}
    geo_rects = detect_qr_rects(img)
    geo_decoded = [p for r in geo_rects if (p := decode_region(img, *r, upscale=3.0))]
    tiled = tiled_decode(img)
    payloads = sorted(set(geo_decoded) | set(tiled))
    verdict = "FAIL" if payloads else ("WARN" if geo_rects else "PASS")
    return {"path": str(path), "verdict": verdict,
            "geometric_rects": geo_rects, "payloads": payloads}


def collect_inputs(args: list[str]) -> list[Path]:
    paths: list[Path] = []
    for raw in args:
        p = Path(raw)
        if p.is_dir():
            paths.extend(sorted(q for q in p.iterdir()
                                if q.suffix.lower() in {".jpg", ".jpeg", ".png"} and q.is_file()))
        elif p.suffix.lower() == ".json":
            data = json.loads(p.read_text(encoding="utf-8"))
            items = data.get("images") if isinstance(data, dict) else data
            if not isinstance(items, list):
                raise ValueError(f"{p}: 清单须为数组或含 images 数组")
            for it in items:
                s = it if isinstance(it, str) else it.get("source") or it.get("path")
                if not s:
                    raise ValueError(f"{p}: 清单元素缺路径字段")
                paths.append(Path(s))
        elif p.is_file():
            paths.append(p)
        else:
            raise FileNotFoundError(raw)
    seen, uniq = set(), []
    for p in paths:
        r = p.resolve()
        if r not in seen:
            seen.add(r)
            uniq.append(r)
    return uniq


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help="图片、目录或清单 JSON")
    ap.add_argument("-o", "--output", type=Path, help="JSON 报告输出路径")
    args = ap.parse_args()
    try:
        paths = collect_inputs(args.inputs)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"输入错误: {exc}", file=sys.stderr)
        return 2
    if not paths:
        print("无输入图片", file=sys.stderr)
        return 2
    results = []
    for i, p in enumerate(paths, 1):
        r = sweep_image(p)
        results.append(r)
        mark = {"PASS": "ok  ", "WARN": "warn", "FAIL": "FAIL", "ERROR": "err "}[r["verdict"]]
        extra = f" payloads={len(r.get('payloads', []))}" if r["verdict"] == "FAIL" else ""
        print(f"[{i}/{len(paths)}] {mark} {p.name}{extra}", flush=True)
    summary = {
        "scanned": len(results),
        "pass": sum(1 for r in results if r["verdict"] == "PASS"),
        "warn": sum(1 for r in results if r["verdict"] == "WARN"),
        "fail": sum(1 for r in results if r["verdict"] == "FAIL"),
        "error": sum(1 for r in results if r["verdict"] == "ERROR"),
        "results": results,
    }
    if args.output:
        args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"报告: {args.output}")
    print(f"合计: {summary['scanned']} 张 | PASS {summary['pass']} | WARN {summary['warn']}"
          f" | FAIL {summary['fail']} | ERROR {summary['error']}")
    return 1 if summary["fail"] or summary["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
