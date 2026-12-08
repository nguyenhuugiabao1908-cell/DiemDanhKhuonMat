# utils/face_encoder.py
"""Từ ảnh đăng ký đến các véc-tơ đặc trưng (kèm tăng cường dữ liệu)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from utils import config
from utils.database import DatabaseManager
from utils.preprocessing import assess_quality, augment, detect_faces, encode_face, read_image


def extract_samples(image_path: Path) -> tuple[list[tuple[str, np.ndarray]], str]:
    """
    Kiểm tra chất lượng một ảnh rồi trích đặc trưng cho ảnh gốc và các biến thể.
    Trả ([(kiểu_biến_thể, véc-tơ)], thông_báo). Danh sách rỗng nếu ảnh bị loại.
    Hàm không đụng tới CSDL nên có thể chạy trên luồng nền.
    """
    image = read_image(image_path)
    if image is None:
        return [], "Không đọc được ảnh"
    quality = assess_quality(image)
    if not quality.ok:
        return [], quality.message

    samples = []
    for kind, variant in augment(image):
        boxes = [quality.box] if kind == "original" else detect_faces(variant)
        if len(boxes) != 1:
            continue
        encoding = encode_face(variant, boxes[0])
        if encoding is not None:
            samples.append((kind, encoding))
    return samples, "Đạt"


def find_duplicate(samples, known_encodings, known_ids, student_id: str,
                   tolerance: float = config.DEFAULT_TOLERANCE) -> str | None:
    """MSSV khác đã đăng ký cùng khuôn mặt này, nếu có (chống đăng ký hộ)."""
    others = [e for e, sid in zip(known_encodings, known_ids) if sid != student_id]
    other_ids = [sid for sid in known_ids if sid != student_id]
    if not others or not samples:
        return None
    for kind, encoding in samples:
        if kind != "original":
            continue
        distances = np.linalg.norm(np.array(others) - encoding, axis=1)
        if distances.min() < tolerance:
            return other_ids[int(distances.argmin())]
    return None


class FaceEncoder:
    def __init__(self) -> None:
        self.db = DatabaseManager()

    def load_all_encodings(self) -> tuple[list[np.ndarray], list[str]]:
        rows = self.db.load_samples()
        return [r["encoding"] for r in rows], [r["student_id"] for r in rows]
