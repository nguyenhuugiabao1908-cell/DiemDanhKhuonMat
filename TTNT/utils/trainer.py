# utils/trainer.py
"""
Huấn luyện bộ phân loại trên véc-tơ đặc trưng 128 chiều (học chuyển giao).

Mạng ResNet của dlib giữ nguyên; phần được huấn luyện là bộ phân loại và
ngưỡng từ chối người lạ, đánh giá bằng kiểm định chéo theo ảnh gốc.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import KNeighborsClassifier
from sklearn.svm import SVC

from utils import config

MODEL_FILE = "face_model.joblib"
REPORT_FILE = "training_report.json"


def candidates() -> dict:
    # Thứ tự cũng là thứ tự ưu tiên khi độ chính xác bằng nhau (đơn giản trước)
    return {
        "1-NN": KNeighborsClassifier(n_neighbors=1),
        "3-NN": KNeighborsClassifier(n_neighbors=3, weights="distance"),
        "SVM tuyến tính": SVC(kernel="linear", C=1.0),
        "Hồi quy logistic": LogisticRegression(C=10.0, max_iter=2000),
    }


def make_folds(labels, groups, max_folds: int = 5) -> list[np.ndarray]:
    """
    Chia theo ảnh gốc: mọi biến thể của một ảnh luôn nằm cùng một phần.
    Trả danh sách mặt nạ tập kiểm thử; rỗng nếu có người chỉ có một ảnh gốc.
    """
    per_label = {y: sorted({g for g, z in zip(groups, labels) if z == y}) for y in sorted(set(labels))}
    fewest = min((len(v) for v in per_label.values()), default=0)
    if fewest < 2:
        return []
    k = min(max_folds, fewest)
    masks = []
    for fold in range(k):
        held = {g for v in per_label.values() for g in v[fold::k]}
        masks.append(np.array([g in held for g in groups]))
    return masks


def cross_validate(X, y, groups, kinds) -> dict[str, float]:
    """Độ chính xác định danh của từng mô hình, chỉ chấm trên ảnh gốc."""
    folds = make_folds(y, groups)
    if not folds:
        return {}
    scores = {}
    for name, model in candidates().items():
        correct = total = 0
        for test in folds:
            train = ~test
            evaluate = test & (kinds == "original")
            if not evaluate.any():
                continue
            model.fit(X[train], y[train])
            correct += int((model.predict(X[evaluate]) == y[evaluate]).sum())
            total += int(evaluate.sum())
        if total:
            scores[name] = correct / total
    return scores


def calibrate_threshold(X, y, groups, kinds) -> dict:
    """
    Chọn ngưỡng khoảng cách làm FAR + FRR nhỏ nhất trên các cặp ảnh gốc.
    Chỉ là giá trị chỉ dẫn vì tính trên chính dữ liệu đăng ký.
    """
    keep = np.flatnonzero(kinds == "original")
    genuine, impostor = [], []
    for a, i in enumerate(keep):
        for j in keep[a + 1:]:
            if groups[i] == groups[j]:
                continue
            distance = float(np.linalg.norm(X[i] - X[j]))
            (genuine if y[i] == y[j] else impostor).append(distance)

    info = {"threshold": config.DEFAULT_TOLERANCE, "genuine_pairs": len(genuine),
            "impostor_pairs": len(impostor), "far": None, "frr": None}
    if not genuine or not impostor:
        return info

    genuine, impostor = np.array(genuine), np.array(impostor)
    low, high = config.TOLERANCE_RANGE
    grid = np.round(np.arange(low, high + 1e-9, 0.005), 3)
    cost = [((impostor <= t).mean() + (genuine > t).mean(),
             abs(t - config.DEFAULT_TOLERANCE), t) for t in grid]
    best = float(min(cost)[2])
    info.update(threshold=best, far=float((impostor <= best).mean()), frr=float((genuine > best).mean()))
    return info


def train(rows: list[dict], model_dir: Path) -> dict:
    """
    rows: [{student_id, encoding, image_path, augmentation}] lấy từ CSDL.
    Lưu mô hình tốt nhất và báo cáo huấn luyện; trả báo cáo.
    """
    if not rows:
        raise ValueError("Chưa có dữ liệu khuôn mặt để huấn luyện.")
    X = np.array([r["encoding"] for r in rows])
    y = np.array([r["student_id"] for r in rows], dtype=str)
    groups = np.array([f"{r['student_id']}|{r['image_path']}" for r in rows], dtype=str)
    kinds = np.array([r["augmentation"] for r in rows], dtype=str)
    classes = sorted(set(y.tolist()))
    if len(classes) < 2:
        raise ValueError("Cần dữ liệu của ít nhất 2 sinh viên để huấn luyện bộ phân loại.")

    scores = cross_validate(X, y, groups, kinds)
    best = max(scores, key=scores.get) if scores else "1-NN"  # max giữ mô hình đứng trước khi hòa
    classifier = candidates()[best].fit(X, y)
    calibration = calibrate_threshold(X, y, groups, kinds)

    report = {
        "trained_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "students": len(classes),
        "samples": int(len(y)),
        "original_images": int(len(set(groups.tolist()))),
        "folds": len(make_folds(y, groups)),
        "scores": scores,
        "selected": best,
        "calibration": calibration,
    }
    model_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump({"classifier": classifier, "name": best, "classes": classes,
                 "threshold": calibration["threshold"]}, model_dir / MODEL_FILE)
    (model_dir / REPORT_FILE).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def load_model(model_dir: Path) -> dict | None:
    # joblib dùng pickle: chỉ nạp tệp do chính ứng dụng này tạo ra
    path = model_dir / MODEL_FILE
    if not path.exists():
        return None
    try:
        return joblib.load(path)
    except Exception:
        return None


def load_report(model_dir: Path) -> dict | None:
    path = model_dir / REPORT_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def delete_model(model_dir: Path) -> None:
    for name in (MODEL_FILE, REPORT_FILE):
        (model_dir / name).unlink(missing_ok=True)
