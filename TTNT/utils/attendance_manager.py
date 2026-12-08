# utils/attendance_manager.py
"""Nghiệp vụ một buổi học: điểm danh, thời gian giám sát và thời gian hiện diện."""

from __future__ import annotations

from datetime import datetime, timedelta

from utils import config
from utils.database import DatabaseManager
from utils.helpers import logger
from utils.presence import TS, PresenceTracker

MAX_TICK = 5.0  # khoảng cách giữa hai lần xử lý lớn hơn mức này không tính là đang giám sát


def attendance_status(start: datetime, now: datetime) -> str:
    """Present / Late / Closed theo thời điểm bắt đầu buổi học."""
    if start <= now <= start + timedelta(minutes=config.ON_TIME_MINUTES):
        return "Present"
    if start < now <= start + timedelta(minutes=config.LATE_MINUTES):
        return "Late"
    return "Closed"


class AttendanceManager:
    def __init__(self, db: DatabaseManager | None = None) -> None:
        self.db = db or DatabaseManager()
        self.session: dict | None = None
        self.tracker: PresenceTracker | None = None
        self._last_tick: datetime | None = None
        self._students: dict[str, dict | None] = {}

    # ------------------------------------------------------------------ buổi học
    def open_session(self, class_name: str, subject_id: str, start_time: str, end_time: str,
                     now: datetime | None = None) -> dict:
        """Mở (hoặc tiếp tục) buổi học của lớp - môn trong ngày."""
        now = now or datetime.now()
        self.session = self.db.get_or_create_session(
            class_name, subject_id, now.strftime("%Y-%m-%d"), start_time, end_time)
        self.tracker = PresenceTracker(self.db, self.session["id"])
        self._last_tick = None
        self._students = {}
        return self.session

    def _bounds(self) -> tuple[datetime, datetime]:
        day = self.session["session_date"]
        start = datetime.strptime(f"{day} {self.session['start_time']}", "%Y-%m-%d %H:%M")
        end = datetime.strptime(f"{day} {self.session['end_time']}", "%Y-%m-%d %H:%M")
        return start, end

    def is_over(self, now: datetime | None = None) -> bool:
        return self.session is not None and (now or datetime.now()) > self._bounds()[1] + timedelta(seconds=59)

    def tick(self, now: datetime) -> None:
        """Cộng dồn thời gian camera thực sự giám sát trong khung giờ buổi học."""
        if self.session is None:
            return
        start, end = self._bounds()
        if not start <= now <= end:
            self._last_tick = None
            return
        if self._last_tick is None:
            self._last_tick = now
            self.db.add_monitored(self.session["id"], 0, now.strftime(TS))
            return
        delta = (now - self._last_tick).total_seconds()
        if delta >= 1:
            self.db.add_monitored(self.session["id"], delta if delta <= MAX_TICK else 0, now.strftime(TS))
            self._last_tick = now

    def observe(self, student_id: str, now: datetime) -> tuple[str, str]:
        """
        Xử lý một sinh viên đã được xác nhận danh tính.
        Trả (trạng_thái, thông_báo); trạng_thái dùng để chọn màu khung.
        """
        if self.session is None:
            return "error", "Chưa mở buổi học"
        if student_id not in self._students:
            row = self.db.get_student(student_id)
            self._students[student_id] = dict(row) if row else None
        student = self._students[student_id]
        if student is None:
            return "error", "Không tìm thấy hồ sơ sinh viên"
        if student["class_name"].strip() != self.session["class_name"].strip():
            return "other", f"Thuộc lớp {student['class_name']}, không thuộc buổi này"

        start, end = self._bounds()
        if now < start:
            return "wait", "Chưa đến giờ học"
        if now > end + timedelta(seconds=59):
            return "wait", "Buổi học đã kết thúc"

        self.tracker.observe(student_id, now)

        day, subject = self.session["session_date"], self.session["subject_id"]
        if self.db.attendance_exists(student_id, day, subject):
            return "present", "Đã điểm danh"
        status = attendance_status(start, now)
        if status == "Closed":
            return "closed", "Quá giờ điểm danh, vẫn tính thời gian có mặt"
        if not self.db.mark_attendance(student_id, subject, day, now.strftime("%H:%M:%S"), status):
            return "error", "Lỗi lưu điểm danh"
        logger.info("Check-in %s (%s)", student_id, status)
        return "present", "Điểm danh đúng giờ" if status == "Present" else "Điểm danh đi muộn"

    def close(self) -> None:
        if self.tracker:
            self.tracker.close()
        self._last_tick = None

    # ------------------------------------------------------------------ tiện ích
    def get_history(self) -> list:
        return self.db.attendance_history()
