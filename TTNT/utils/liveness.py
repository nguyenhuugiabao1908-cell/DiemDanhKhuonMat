# utils/liveness.py
"""Kiểm tra người thật bằng động tác nhắm - mở mắt (Eye Aspect Ratio)."""

from __future__ import annotations

from collections import deque

import cv2
import face_recognition
import numpy as np

from utils import config


def eye_aspect_ratio(points) -> float:
    """EAR = (|p2-p6| + |p3-p5|) / (2|p1-p4|) với 6 điểm mốc quanh một mắt."""
    p = np.asarray(points, dtype=float)
    width = np.linalg.norm(p[0] - p[3])
    if width == 0:
        return 0.0
    return float((np.linalg.norm(p[1] - p[5]) + np.linalg.norm(p[2] - p[4])) / (2 * width))


def measure_ear(frame: np.ndarray, box) -> float | None:
    """EAR trung bình hai mắt của khuôn mặt trong khung `box` (mô hình 68 điểm)."""
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    marks = face_recognition.face_landmarks(rgb, [box])
    if not marks:
        return None
    return (eye_aspect_ratio(marks[0]["left_eye"]) + eye_aspect_ratio(marks[0]["right_eye"])) / 2


class BlinkDetector:
    """Đạt khi quan sát được chuỗi: mắt mở -> nhắm -> mở lại."""

    def __init__(self) -> None:
        self.history: deque[float] = deque(maxlen=30)
        self.closed = False
        self.passed = False

    def update(self, ear: float) -> bool:
        if self.passed:
            return True
        self.history.append(ear)
        if len(self.history) < 3:
            return False
        open_level = max(self.history)          # mức mở mắt của riêng người này
        if ear < config.BLINK_CLOSED_RATIO * open_level:
            self.closed = True
        elif self.closed:
            self.passed = True
        return self.passed
