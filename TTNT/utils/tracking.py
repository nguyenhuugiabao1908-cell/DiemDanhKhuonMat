# utils/tracking.py
"""Bám vết khuôn mặt theo IoU và xác nhận danh tính bằng bỏ phiếu theo thời gian."""

from __future__ import annotations

from collections import Counter, deque

from utils import config

UNKNOWN = "Unknown"


def iou(a, b) -> float:
    """Tỷ lệ giao trên hợp của hai khung (top, right, bottom, left)."""
    top, right = max(a[0], b[0]), min(a[1], b[1])
    bottom, left = min(a[2], b[2]), max(a[3], b[3])
    inter = max(0, right - left) * max(0, bottom - top)
    area = lambda r: (r[1] - r[3]) * (r[2] - r[0])
    union = area(a) + area(b) - inter
    return inter / union if union > 0 else 0.0


class Track:
    def __init__(self, box, now: float) -> None:
        self.box = box
        self.last_seen = now
        self.last_encoded = -1e9
        self.votes: deque[str] = deque(maxlen=config.VOTE_WINDOW)
        self.distance = 1.0

    @property
    def identity(self) -> str:
        """MSSV đã được xác nhận, hoặc 'Unknown' nếu chưa đủ phiếu."""
        if self.votes:
            name, count = Counter(self.votes).most_common(1)[0]
            if name != UNKNOWN and count >= config.VOTE_REQUIRED:
                return name
        return UNKNOWN

    def needs_encoding(self, now: float) -> bool:
        """Chưa xác nhận thì mã hóa ngay; đã xác nhận thì chỉ kiểm tra lại định kỳ."""
        return self.identity == UNKNOWN or now - self.last_encoded >= config.REVERIFY_SECONDS

    def vote(self, name: str, distance: float, now: float) -> None:
        # Kết quả kiểm tra lại khác danh tính cũ: xóa phiếu cũ để xác nhận lại từ đầu
        if self.identity != UNKNOWN and name != self.identity:
            self.votes.clear()
        self.votes.append(name)
        self.distance = distance
        self.last_encoded = now


class FaceTracker:
    def __init__(self) -> None:
        self.tracks: list[Track] = []

    def update(self, boxes, now: float) -> list[Track]:
        """Ghép các khung mới với vết cũ (tham lam theo IoU lớn nhất)."""
        self.tracks = [t for t in self.tracks if now - t.last_seen <= config.TRACK_MAX_AGE]
        pairs = sorted(
            ((iou(t.box, box), i, j) for i, t in enumerate(self.tracks) for j, box in enumerate(boxes)),
            reverse=True,
        )
        matched: dict[int, Track] = {}
        used: set[int] = set()
        for score, i, j in pairs:
            if score < config.TRACK_IOU:
                break
            if i not in used and j not in matched:
                matched[j] = self.tracks[i]
                used.add(i)

        result = []
        for j, box in enumerate(boxes):
            track = matched.get(j)
            if track is None:
                track = Track(box, now)
                self.tracks.append(track)
            track.box = box
            track.last_seen = now
            result.append(track)
        return result

    def reset(self) -> None:
        self.tracks = []
