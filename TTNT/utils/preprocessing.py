# utils/preprocessing.py
"""Tiền xử lý ảnh: cân bằng sáng, đánh giá chất lượng, tăng cường dữ liệu."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import face_recognition
import numpy as np

from utils import config

Box = tuple[int, int, int, int]  # (top, right, bottom, left)


@dataclass
class Quality:
    ok: bool
    message: str
    box: Box | None = None
    blur: float = 0.0
    brightness: float = 0.0


def read_image(path) -> np.ndarray | None:
    """Đọc ảnh, hỗ trợ cả đường dẫn có dấu tiếng Việt."""
    try:
        return cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
    except OSError:
        return None


def write_image(path, image: np.ndarray) -> bool:
    ok, buffer = cv2.imencode(".jpg", image)
    if ok:
        buffer.tofile(str(path))
    return ok


def detect_faces(image: np.ndarray, scale: float = 1.0) -> list[Box]:
    """Phát hiện khuôn mặt (HOG) trên ảnh thu nhỏ, trả tọa độ theo ảnh gốc."""
    small = image if scale == 1.0 else cv2.resize(image, (0, 0), fx=scale, fy=scale)
    rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
    height, width = image.shape[:2]
    boxes = []
    for top, right, bottom, left in face_recognition.face_locations(rgb):
        boxes.append((
            max(0, int(top / scale)), min(width, int(right / scale)),
            min(height, int(bottom / scale)), max(0, int(left / scale)),
        ))
    return boxes


def crop(image: np.ndarray, box: Box) -> np.ndarray:
    top, right, bottom, left = box
    return image[top:bottom, left:right]


def enhance_lighting(image: np.ndarray, box: Box | None = None) -> np.ndarray:
    """CLAHE trên kênh L của không gian LAB, chỉ áp dụng khi vùng mặt bị tối."""
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    lightness, a, b = cv2.split(lab)
    region = lightness if box is None else crop(lightness, box)
    if region.size == 0 or region.mean() >= config.DARK_THRESHOLD:
        return image
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return cv2.cvtColor(cv2.merge((clahe.apply(lightness), a, b)), cv2.COLOR_LAB2BGR)


def blur_score(face: np.ndarray) -> float:
    """Phương sai Laplacian; chuẩn hóa vùng mặt về 150x150 để so sánh được."""
    gray = cv2.cvtColor(face, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, (150, 150))
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def assess_quality(image: np.ndarray, scale: float = 1.0) -> Quality:
    """Kiểm tra một ảnh có đủ tốt để làm mẫu đăng ký hay không."""
    boxes = detect_faces(image, scale)
    if not boxes:
        return Quality(False, "Không tìm thấy khuôn mặt")
    if len(boxes) > 1:
        return Quality(False, f"Có {len(boxes)} khuôn mặt trong ảnh")

    box = boxes[0]
    top, right, bottom, left = box
    face = crop(image, box)
    brightness = float(cv2.cvtColor(face, cv2.COLOR_BGR2GRAY).mean())
    blur = blur_score(face)

    if min(right - left, bottom - top) < config.MIN_FACE_SIZE:
        return Quality(False, "Khuôn mặt quá nhỏ, hãy lại gần camera", box, blur, brightness)
    low, high = config.BRIGHTNESS_RANGE
    if not low <= brightness <= high:
        return Quality(False, "Ảnh quá tối hoặc quá sáng", box, blur, brightness)
    if blur < config.BLUR_THRESHOLD:
        return Quality(False, f"Ảnh bị mờ (độ nét {blur:.0f})", box, blur, brightness)
    return Quality(True, "Đạt", box, blur, brightness)


def encode_face(image: np.ndarray, box: Box) -> np.ndarray | None:
    """Trích xuất véc-tơ 128 chiều; dùng chung cho đăng ký và nhận diện."""
    enhanced = enhance_lighting(image, box)
    rgb = cv2.cvtColor(enhanced, cv2.COLOR_BGR2RGB)
    encodings = face_recognition.face_encodings(rgb, [box])
    return encodings[0] if encodings else None


def augment(image: np.ndarray) -> list[tuple[str, np.ndarray]]:
    """Sinh biến thể của ảnh đăng ký: lật ngang, đổi sáng, xoay nhẹ."""
    height, width = image.shape[:2]

    def rotate(angle: float) -> np.ndarray:
        matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
        return cv2.warpAffine(image, matrix, (width, height), borderMode=cv2.BORDER_REPLICATE)

    return [
        ("original", image),
        ("flip", cv2.flip(image, 1)),
        ("bright", cv2.convertScaleAbs(image, alpha=1.0, beta=30)),
        ("dark", cv2.convertScaleAbs(image, alpha=0.7, beta=0)),
        ("rotate", rotate(8)),
    ]
