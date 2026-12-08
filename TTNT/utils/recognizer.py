# utils/recognizer.py
"""Định danh khuôn mặt: mô hình đã huấn luyện (nếu có) + ngưỡng khoảng cách."""

from __future__ import annotations

import numpy as np

from utils import config
from utils.helpers import logger
from utils.preprocessing import detect_faces, encode_face
from utils.tracking import UNKNOWN


class Recognizer:
    def __init__(
        self,
        known_encodings: list[np.ndarray],
        known_student_ids: list[str],
        model: dict | None = None,
    ) -> None:
        self.model_note = ""
        self.update_database(known_encodings, known_student_ids, model)

    def update_database(self, known_encodings, known_student_ids, model: dict | None = None) -> None:
        """Nạp lại dữ liệu mà không cần khởi động lại chương trình."""
        self.known_encodings = np.array(known_encodings) if len(known_encodings) else np.empty((0, 128))
        self.known_student_ids = np.array(known_student_ids, dtype=str)
        self.classifier = None
        self.tolerance = config.DEFAULT_TOLERANCE
        self.model_note = "1-NN (chưa huấn luyện)"

        if model:
            if set(model["classes"]) == set(known_student_ids):
                self.classifier = model["classifier"]
                self.tolerance = model["threshold"]
                self.model_note = f"{model['name']}, ngưỡng {self.tolerance:.3f}"
            else:
                # Danh sách sinh viên đã thay đổi sau lần huấn luyện cuối
                self.model_note = "Mô hình cũ, cần huấn luyện lại (đang dùng 1-NN)"

        logger.info("Recognizer: %d samples, %s", len(self.known_encodings), self.model_note)

    def identify(self, encoding: np.ndarray) -> tuple[str, float]:
        """Trả (MSSV | 'Unknown', khoảng cách tới mẫu gần nhất của lớp được chọn)."""
        if not len(self.known_encodings):
            return UNKNOWN, 1.0
        distances = np.linalg.norm(self.known_encodings - encoding, axis=1)
        if self.classifier is not None:
            label = str(self.classifier.predict(encoding.reshape(1, -1))[0])
        else:
            label = str(self.known_student_ids[int(np.argmin(distances))])
        distance = float(distances[self.known_student_ids == label].min())
        # Từ chối người lạ: bộ phân loại luôn trả một lớp nên phải chặn bằng ngưỡng
        return (label if distance <= self.tolerance else UNKNOWN), distance

    def recognize(self, frame: np.ndarray) -> list[tuple[str, float, tuple]]:
        """Nhận diện một ảnh đơn lẻ (dùng cho công cụ đánh giá)."""
        results = []
        for box in detect_faces(frame, config.DETECT_SCALE):
            encoding = encode_face(frame, box)
            if encoding is not None:
                name, distance = self.identify(encoding)
                results.append((name, distance, box))
        return results

    def total_faces(self) -> int:
        return len(set(self.known_student_ids.tolist()))
