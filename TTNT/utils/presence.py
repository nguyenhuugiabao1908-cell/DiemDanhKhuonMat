# utils/presence.py
"""
Theo dõi thời gian sinh viên có mặt trong buổi học.

Mỗi lần nhìn thấy, đoạn hiện diện đang mở được kéo dài nếu khoảng gián đoạn
không quá PRESENCE_MAX_GAP; ngược lại mở một đoạn mới.
"""

from __future__ import annotations

from datetime import datetime

from utils import config

TS = "%Y-%m-%d %H:%M:%S"


class PresenceTracker:
    def __init__(self, store, session_id: int, max_gap: float = config.PRESENCE_MAX_GAP) -> None:
        """store cần có open_interval(session_id, student_id, ts) và extend_interval(id, ts)."""
        self.store = store
        self.session_id = session_id
        self.max_gap = max_gap
        self.current: dict[str, dict] = {}

    def observe(self, student_id: str, now: datetime) -> None:
        item = self.current.get(student_id)
        if item is None or (now - item["last"]).total_seconds() > self.max_gap:
            self._save(item)
            interval_id = self.store.open_interval(self.session_id, student_id, now.strftime(TS))
            self.current[student_id] = {"id": interval_id, "last": now, "saved": now}
            return
        item["last"] = now
        if (now - item["saved"]).total_seconds() >= 1:   # hạn chế số lần ghi CSDL
            self._save(item)

    def _save(self, item: dict | None) -> None:
        if item and item["last"] != item["saved"]:
            self.store.extend_interval(item["id"], item["last"].strftime(TS))
            item["saved"] = item["last"]

    def close(self) -> None:
        """Ghi nốt dữ liệu khi dừng camera; lần chạy sau sẽ mở đoạn mới."""
        for item in self.current.values():
            self._save(item)
        self.current.clear()


def format_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def summarize(intervals, monitored_seconds: float, last_monitored: str | None) -> dict:
    """Tổng hợp các đoạn hiện diện [(start_ts, end_ts)] của một sinh viên."""
    if not intervals:
        return {"first_seen": "", "last_seen": "", "total_seconds": 0.0,
                "segments": 0, "ratio": 0.0, "verdict": "Không xuất hiện"}

    spans = sorted((datetime.strptime(a, TS), datetime.strptime(b, TS)) for a, b in intervals)
    total = sum((end - start).total_seconds() for start, end in spans)
    first, last = spans[0][0], max(end for _, end in spans)
    ratio = min(1.0, total / monitored_seconds) if monitored_seconds > 0 else 0.0

    left_early = bool(last_monitored) and (
        datetime.strptime(last_monitored, TS) - last
    ).total_seconds() > config.EARLY_LEAVE_MINUTES * 60

    if left_early:
        verdict = "Rời sớm"
    elif ratio >= config.PRESENCE_MIN_RATIO:
        verdict = "Đủ thời gian"
    else:
        verdict = "Thiếu thời gian"

    return {"first_seen": first.strftime("%H:%M:%S"), "last_seen": last.strftime("%H:%M:%S"),
            "total_seconds": total, "segments": len(spans), "ratio": ratio, "verdict": verdict}
