# tools/evaluate.py
"""
Đánh giá nhận diện trên bộ ảnh riêng (điền các bảng ở Chương 4 của báo cáo).

Cấu trúc thư mục:
    eval/gallery/<MSSV>/*.jpg     ảnh đăng ký
    eval/probe/<MSSV>/*.jpg       ảnh kiểm thử của người đã đăng ký (chụp buổi khác)
    eval/probe/unknown/*.jpg      ảnh người không đăng ký

Chạy tại thư mục TTNT:  python tools/evaluate.py eval
Thêm thư mục con cho từng kịch bản bằng cách tạo nhiều bộ eval (eval_toi, eval_xa, ...).
"""

from __future__ import annotations

import csv
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402

from utils import config  # noqa: E402
from utils.face_encoder import extract_samples  # noqa: E402
from utils.preprocessing import detect_faces, encode_face, read_image  # noqa: E402
from utils.recognizer import Recognizer  # noqa: E402
from utils.tracking import UNKNOWN  # noqa: E402
from utils.trainer import load_model, train  # noqa: E402

THRESHOLDS = (0.35, 0.40, 0.45, 0.50, 0.55, 0.60)


def build_gallery(folder: Path) -> list[dict]:
    rows = []
    for path in sorted(folder.glob("*/*.jpg")):
        samples, message = extract_samples(path)
        if not samples:
            print(f"  Bỏ ảnh đăng ký {path}: {message}")
        rows += [{"student_id": path.parent.name, "encoding": e, "image_path": str(path),
                  "augmentation": kind} for kind, e in samples]
    return rows


def main(root: Path) -> None:
    rows = build_gallery(root / "gallery")
    if not rows:
        sys.exit("Không có ảnh đăng ký hợp lệ trong gallery/")
    encodings = [r["encoding"] for r in rows]
    ids = [r["student_id"] for r in rows]

    model = None
    if len(set(ids)) >= 2:
        with tempfile.TemporaryDirectory() as temp:
            report = train(rows, Path(temp))
            model = load_model(Path(temp))
        print(f"Mô hình: {report['selected']}, kiểm định chéo: {report['scores']}")
    recognizer = Recognizer(encodings, ids, model)

    results, missed, times = [], 0, []       # (nhãn thật, nhãn dự đoán, khoảng cách)
    for path in sorted((root / "probe").glob("*/*.jpg")):
        image = read_image(path)
        if image is None:
            continue
        started = time.perf_counter()
        boxes = detect_faces(image, config.DETECT_SCALE)
        if not boxes:
            missed += 1
            continue
        box = max(boxes, key=lambda b: (b[2] - b[0]) * (b[1] - b[3]))
        encoding = encode_face(image, box)
        recognizer.tolerance = float("inf")     # lấy nhãn gần nhất, ngưỡng xét sau
        label, distance = recognizer.identify(encoding)
        times.append((time.perf_counter() - started) * 1000)
        results.append((path.parent.name, label if label != UNKNOWN else "", distance))

    total = len(results) + missed
    if not total:
        sys.exit("Không có ảnh kiểm thử trong probe/")
    known = [r for r in results if r[0] != "unknown"]
    strangers = [r for r in results if r[0] == "unknown"]
    print(f"\nẢnh kiểm thử: {total} | DR = {len(results) / total:.2%} | "
          f"Thời gian trung bình: {np.mean(times) if times else 0:.0f} ms/ảnh")
    print(f"Người đã đăng ký: {len(known)} ảnh | Người lạ: {len(strangers)} ảnh\n")

    table = []
    rate = lambda flags: f"{np.mean(flags):.2%}" if flags else "-"
    for tau in THRESHOLDS:
        row = {
            "tau": tau,
            "TPIR": rate([d <= tau and y == z for y, z, d in known]),
            "FRR": rate([d > tau for _, _, d in known]),
            "MIR": rate([d <= tau and y != z for y, z, d in known]),
            "FAR": rate([d <= tau for _, _, d in strangers]),
        }
        table.append(row)
        print("  ".join(f"{k}={v}" for k, v in row.items()))

    out = root / "ket_qua.csv"
    with open(out, "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=list(table[0]))
        writer.writeheader()
        writer.writerows(table)
    print(f"\nĐã ghi {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "eval"))
