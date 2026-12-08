# utils/vision.py
"""Chuỗi xử lý một khung hình: phát hiện -> bám vết -> định danh -> kiểm tra chớp mắt."""

from __future__ import annotations

import time
from dataclasses import dataclass

from utils import config
from utils.liveness import BlinkDetector, measure_ear
from utils.preprocessing import detect_faces, encode_face
from utils.tracking import UNKNOWN, FaceTracker


@dataclass
class Face:
    box: tuple
    identity: str       # MSSV đã xác nhận hoặc 'Unknown'
    candidate: str      # kết quả của lần mã hóa gần nhất
    distance: float
    live: bool          # đã qua kiểm tra chớp mắt (luôn True nếu không yêu cầu)


class VisionPipeline:
    def __init__(self, recognizer, require_liveness: bool = False) -> None:
        self.recognizer = recognizer
        self.require_liveness = require_liveness
        self.tracker = FaceTracker()

    def process(self, frame, clock=time.monotonic) -> list[Face]:
        now = clock()
        tracks = self.tracker.update(detect_faces(frame, config.DETECT_SCALE), now)

        # Mã hóa là bước tốn nhất: giới hạn số mặt mỗi chu kỳ, ưu tiên mặt chờ lâu nhất
        pending = sorted((t for t in tracks if t.needs_encoding(now)), key=lambda t: t.last_encoded)
        for track in pending[:config.MAX_ENCODE_PER_CYCLE]:
            encoding = encode_face(frame, track.box)
            if encoding is not None:
                track.vote(*self.recognizer.identify(encoding), now)

        faces = []
        for track in tracks:
            identity = track.identity
            live = True
            if self.require_liveness:
                # Đổi danh tính thì phải chớp mắt lại
                if getattr(track, "blink_owner", None) != identity:
                    track.blink, track.blink_owner = BlinkDetector(), identity
                if identity != UNKNOWN and not track.blink.passed:
                    ear = measure_ear(frame, track.box)
                    if ear is not None:
                        track.blink.update(ear)
                live = track.blink.passed
            candidate = track.votes[-1] if track.votes else UNKNOWN
            faces.append(Face(track.box, identity, candidate, track.distance, live))

        # Tính tuổi vết từ lúc xử lý xong, để chu kỳ chậm không làm mất vết
        done = clock()
        for track in tracks:
            track.last_seen = done
        return faces
