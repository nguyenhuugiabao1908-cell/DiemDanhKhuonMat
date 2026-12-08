# utils/database.py

from __future__ import annotations

import pickle
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import bcrypt
import numpy as np

from database.database import Database
from database.schema import SCHEMA
from models.student import Student
from utils.helpers import logger


class DatabaseManager:
    """
    Database helper class.
    """

    def __init__(self) -> None:
        self.db = Database()
        self.conn = self.db.connect()
        self._ensure_schema()

    def _table_exists(self, name: str) -> bool:
        return self.fetchone("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)) is not None

    def _ensure_schema(self) -> None:
        """Tạo bảng còn thiếu; sao lưu CSDL cũ trước khi nâng cấp."""
        upgrading = self._table_exists("students") and not self._table_exists("face_samples")
        if upgrading:
            self._backup()
        migrate = not self._table_exists("face_samples")

        self.conn.executescript(SCHEMA)
        columns = [r["name"] for r in self.fetchall("PRAGMA table_info(class_schedules)")]
        if "end_date" not in columns:
            self.execute("ALTER TABLE class_schedules ADD COLUMN end_date TEXT")

        if migrate:
            self._migrate_old_encodings()
        if self.fetchone("SELECT 1 FROM admins LIMIT 1") is None:
            self.execute("INSERT INTO admins(username, password) VALUES(?, ?)",
                         ("admin", self._hash("admin123")))

    def _backup(self) -> None:
        folder = Path(__file__).resolve().parent.parent / "backup"
        folder.mkdir(exist_ok=True)
        target = folder / f"attendance_{datetime.now():%Y%m%d_%H%M%S}.db"
        copy = sqlite3.connect(target)
        with copy:
            self.conn.backup(copy)
        copy.close()
        logger.info("Backed up database to %s", target)

    def _migrate_old_encodings(self) -> None:
        """Chuyển véc-tơ (pickle) của bảng cũ sang bảng face_samples."""
        rows = self.fetchall(
            "SELECT f.* FROM face_encodings f JOIN students s ON s.student_id = f.student_id")
        for row in rows:
            self.add_face_sample(row["student_id"], pickle.loads(row["encoding"]),
                                 row["image_path"] or "", "original")

    # ==========================================================
    # Generic
    # ==========================================================

    def execute(
        self,
        query: str,
        params: tuple = (),
    ) -> None:
        cursor = self.conn.cursor()
        cursor.execute(query, params)
        self.conn.commit()

    def fetchone(
        self,
        query: str,
        params: tuple = (),
    ) -> Optional[Any]:
        cursor = self.conn.cursor()
        cursor.execute(query, params)
        return cursor.fetchone()

    def fetchall(
        self,
        query: str,
        params: tuple = (),
    ) -> list[Any]:
        cursor = self.conn.cursor()
        cursor.execute(query, params)
        return cursor.fetchall()

    # ==========================================================
    # Admin
    # ==========================================================

    def get_admin(
        self,
        username: str,
    ):
        return self.fetchone(
            """
            SELECT *
            FROM admins
            WHERE username=?
            """,
            (username,),
        )

    # ==========================================================
    # Student CRUD
    # ==========================================================

    def add_student(
        self,
        student: Student,
    ) -> bool:
        try:
            self.execute(
                """
                INSERT INTO students(
                    student_id,
                    full_name,
                    class_name,
                    faculty,
                    email,
                    phone
                )
                VALUES(?,?,?,?,?,?)
                """,
                (
                    student.student_id,
                    student.full_name,
                    student.class_name,
                    student.faculty,
                    student.email,
                    student.phone,
                ),
            )

            logger.info(
                "Added student %s",
                student.student_id,
            )
            return True

        except Exception as exc:
            logger.exception(exc)
            return False

    # ----------------------------------------------------------

    def update_student(
        self,
        student: Student,
    ) -> bool:
        try:
            self.execute(
                """
                UPDATE students
                SET
                    full_name=?,
                    class_name=?,
                    faculty=?,
                    email=?,
                    phone=?
                WHERE student_id=?
                """,
                (
                    student.full_name,
                    student.class_name,
                    student.faculty,
                    student.email,
                    student.phone,
                    student.student_id,
                ),
            )
            return True

        except Exception as exc:
            logger.exception(exc)
            return False

    # ----------------------------------------------------------

    def delete_student(
        self,
        student_id: str,
    ) -> bool:

        try:

            self.execute(
                """
                DELETE FROM students
                WHERE student_id=?
                """,
                (student_id,),
            )

            logger.info(
                "Deleted student %s",
                student_id,
            )

            return True

        except Exception as exc:

            logger.exception(exc)

            return False

    # ----------------------------------------------------------

    def get_student(
        self,
        student_id: str,
    ):

        return self.fetchone(
            """
            SELECT *
            FROM students
            WHERE student_id=?
            """,
            (student_id,),
        )

    # ----------------------------------------------------------

    def get_students(self):

        return self.fetchall(
            """
            SELECT *
            FROM students
            ORDER BY full_name
            """
        )

    # ==========================================================
    # Dữ liệu khuôn mặt (nhiều mẫu cho mỗi sinh viên)
    # ==========================================================

    def add_face_sample(self, student_id: str, encoding, image_path: str, augmentation: str) -> None:
        self.execute(
            "INSERT INTO face_samples(student_id, encoding, image_path, augmentation) VALUES(?,?,?,?)",
            (student_id, np.asarray(encoding, dtype=np.float64).tobytes(), image_path, augmentation),
        )

    def replace_image_samples(self, student_id: str, image_path: str, samples) -> None:
        """Ghi lại các véc-tơ của một ảnh (gọi nhiều lần không bị trùng)."""
        name = Path(image_path).name
        for row in self.fetchall("SELECT id, image_path FROM face_samples WHERE student_id=?", (student_id,)):
            if Path(row["image_path"] or "").name == name:
                self.execute("DELETE FROM face_samples WHERE id=?", (row["id"],))
        for augmentation, encoding in samples:
            self.add_face_sample(student_id, encoding, image_path, augmentation)

    def load_samples(self) -> list[dict]:
        rows = self.fetchall(
            "SELECT student_id, encoding, image_path, augmentation FROM face_samples ORDER BY id")
        return [dict(row, encoding=np.frombuffer(row["encoding"], dtype=np.float64)) for row in rows]

    def sample_counts(self) -> dict[str, tuple[int, int]]:
        """{MSSV: (số ảnh gốc, số véc-tơ)}"""
        rows = self.fetchall(
            "SELECT student_id, COUNT(DISTINCT image_path) AS images, COUNT(*) AS samples "
            "FROM face_samples GROUP BY student_id")
        return {r["student_id"]: (r["images"], r["samples"]) for r in rows}

    def delete_face_data(self, student_id: str) -> None:
        """Xóa toàn bộ véc-tơ của sinh viên, kể cả bảng cũ."""
        self.execute("DELETE FROM face_samples WHERE student_id=?", (student_id,))
        self.execute("DELETE FROM face_encodings WHERE student_id=?", (student_id,))

    # ==========================================================
    # Buổi học và thời gian hiện diện
    # ==========================================================

    def get_or_create_session(self, class_name: str, subject_id: str, session_date: str,
                              start_time: str, end_time: str) -> dict:
        """Mỗi lớp - môn có một buổi trong ngày; mở lại thì tiếp tục buổi cũ."""
        key = (class_name, subject_id, session_date)
        query = "SELECT * FROM class_sessions WHERE class_name=? AND subject_id=? AND session_date=?"
        row = self.fetchone(query, key)
        if row is None:
            self.execute(
                "INSERT INTO class_sessions(class_name, subject_id, session_date, start_time, end_time) "
                "VALUES(?,?,?,?,?)", key + (start_time, end_time))
        elif end_time > row["end_time"]:
            self.execute("UPDATE class_sessions SET end_time=? WHERE id=?", (end_time, row["id"]))
        return dict(self.fetchone(query, key))

    def get_session(self, session_id: int):
        return self.fetchone("SELECT * FROM class_sessions WHERE id=?", (session_id,))

    def list_sessions(self, class_name: str, subject_id: str | None = None) -> list:
        query = ("SELECT c.*, s.subject_name FROM class_sessions c "
                 "JOIN subjects s ON s.subject_id = c.subject_id WHERE c.class_name=?")
        params = [class_name]
        if subject_id:
            query += " AND c.subject_id=?"
            params.append(subject_id)
        return self.fetchall(query + " ORDER BY c.session_date DESC, c.start_time DESC", tuple(params))

    def delete_session(self, session_id: int) -> None:
        """Xóa buổi học cùng dữ liệu hiện diện và lượt điểm danh của lớp trong buổi đó."""
        session = self.get_session(session_id)
        if session is None:
            return
        self.execute(
            "DELETE FROM attendance WHERE attendance_date=? AND subject_id=? "
            "AND student_id IN (SELECT student_id FROM students WHERE class_name=?)",
            (session["session_date"], session["subject_id"], session["class_name"]))
        self.execute("DELETE FROM class_sessions WHERE id=?", (session_id,))

    def add_monitored(self, session_id: int, seconds: float, last_monitored: str) -> None:
        self.execute(
            "UPDATE class_sessions SET monitored_seconds = monitored_seconds + ?, last_monitored=? WHERE id=?",
            (seconds, last_monitored, session_id))

    def open_interval(self, session_id: int, student_id: str, ts: str) -> int:
        cursor = self.conn.execute(
            "INSERT INTO presence_intervals(session_id, student_id, start_ts, end_ts) VALUES(?,?,?,?)",
            (session_id, student_id, ts, ts))
        self.conn.commit()
        return cursor.lastrowid

    def extend_interval(self, interval_id: int, ts: str) -> None:
        self.execute("UPDATE presence_intervals SET end_ts=? WHERE id=?", (ts, interval_id))

    def session_intervals(self, session_id: int) -> dict[str, list[tuple[str, str]]]:
        result: dict[str, list[tuple[str, str]]] = {}
        for row in self.fetchall(
                "SELECT student_id, start_ts, end_ts FROM presence_intervals WHERE session_id=? ORDER BY start_ts",
                (session_id,)):
            result.setdefault(row["student_id"], []).append((row["start_ts"], row["end_ts"]))
        return result

    def checkins(self, attendance_date: str, subject_id: str) -> dict:
        rows = self.fetchall("SELECT * FROM attendance WHERE attendance_date=? AND subject_id=?",
                             (attendance_date, subject_id))
        return {r["student_id"]: r for r in rows}

    def students_of_class(self, class_name: str) -> list:
        return self.fetchall("SELECT * FROM students WHERE class_name=? ORDER BY student_id", (class_name,))

    def class_names(self) -> list[str]:
        rows = self.fetchall("SELECT DISTINCT class_name FROM students WHERE class_name <> '' ORDER BY class_name")
        return [r["class_name"] for r in rows]

    # ==========================================================
    # Attendance (Đã nâng cấp để hỗ trợ Môn học)
    # ==========================================================

    def attendance_exists(
        self,
        student_id: str,
        attendance_date: str,
        subject_id: str,
    ) -> bool:
        row = self.fetchone(
            """
            SELECT id
            FROM attendance
            WHERE student_id=?
            AND attendance_date=?
            AND subject_id=?
            """,
            (student_id, attendance_date, subject_id),
        )
        return row is not None

    # ----------------------------------------------------------

    def mark_attendance(
        self,
        student_id: str,
        subject_id: str,
        attendance_date: str,
        attendance_time: str,
        status: str = "Present",
    ) -> bool:
        try:
            self.execute(
                """
                INSERT INTO attendance(
                    student_id,
                    subject_id,
                    attendance_date,
                    attendance_time,
                    status
                )
                VALUES(?,?,?,?,?)
                """,
                (student_id, subject_id, attendance_date, attendance_time, status),
            )
            logger.info("Attendance: %s for subject %s", student_id, subject_id)
            return True
        except Exception as exc:
            logger.exception(exc)
            return False

    # ----------------------------------------------------------

    def attendance_history(self):
        return self.fetchall(
            """
            SELECT
                attendance.student_id,
                students.full_name,
                students.class_name,
                subjects.subject_name,
                attendance.attendance_date,
                attendance.attendance_time,
                attendance.status
            FROM attendance
            INNER JOIN students ON students.student_id = attendance.student_id
            INNER JOIN subjects ON subjects.subject_id = attendance.subject_id
            ORDER BY attendance.id DESC
            """
        )

    # ==========================================================
    # Dashboard
    # ==========================================================

    def total_students(self) -> int:

        row = self.fetchone(
            """
            SELECT COUNT(*) AS total
            FROM students
            """
        )

        return int(row["total"])

    def total_attendance(self) -> int:

        row = self.fetchone(
            """
            SELECT COUNT(*) AS total
            FROM attendance
            """
        )

        return int(row["total"])

    def total_registered_faces(self) -> int:
        row = self.fetchone("SELECT COUNT(DISTINCT student_id) AS total FROM face_samples")
        return int(row["total"])

    def get_dashboard_stats(self) -> dict:
        # Import hàm lấy ngày hiện tại từ helpers
        from utils.helpers import current_date
        
        # Lấy các tổng số sẵn có
        total_stu = self.total_students()
        total_att = self.total_attendance()
        
        # Đếm số sinh viên ĐÃ điểm danh hôm nay (tránh đếm trùng)
        row = self.fetchone(
            """
            SELECT COUNT(DISTINCT student_id) AS total 
            FROM attendance 
            WHERE attendance_date = ?
            """,
            (current_date(),)
        )
        attended_today = int(row["total"]) if row else 0
        
        # Số sinh viên CHƯA điểm danh = Tổng số - Đã điểm danh
        absent_today = max(0, total_stu - attended_today)
        
        # Trả về từ điển khớp với yêu cầu của dashboard.py
        return {
            "total_students": total_stu,
            "attended_today": attended_today,
            "absent_today": absent_today,
            "total_attendance": total_att
        }

    # ==========================
    # Admin Authentication
    # ==========================

    @staticmethod
    def _hash(password: str) -> str:
        return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

    def verify_admin(self, username: str, password: str) -> bool:
        """Đối chiếu với mã băm bcrypt trong bảng admins."""
        row = self.get_admin(username)
        if row is None:
            return False
        try:
            return bcrypt.checkpw(password.encode(), row["password"].encode())
        except ValueError:
            return False

    def change_admin_password(self, username: str, old_password: str, new_password: str) -> bool:
        if not self.verify_admin(username, old_password):
            return False
        self.execute("UPDATE admins SET password=? WHERE username=?", (self._hash(new_password), username))
        return True

    # ==========================================================
    # Class Schedules (Cấu hình Lịch học)
    # ==========================================================

    def save_class_schedule(self, class_name: str, start_date: str, end_date: str, learning_days: str) -> bool:
        """Lưu lịch học của một lớp kèm Ngày bắt đầu và Ngày kết thúc"""
        try:
            from utils.helpers import logger
            self.execute(
                """
                REPLACE INTO class_schedules (class_name, start_date, end_date, learning_days)
                VALUES (?, ?, ?, ?)
                """,
                (class_name, start_date, end_date, learning_days)
            )
            return True
        except Exception as e:
            logger.exception("Error saving schedule: %s", e)
            return False

    def get_class_schedule(self, class_name: str) -> dict | None:
        """Lấy lịch học của một lớp"""
        row = self.fetchone(
            "SELECT * FROM class_schedules WHERE class_name = ?",
            (class_name,),
        )
        return dict(row) if row else None

    # ==========================================================
    # Quản lý Môn học (Subjects)
    # ==========================================================
    def get_subjects(self):
        """Lấy danh sách tất cả môn học"""
        return self.fetchall("SELECT * FROM subjects")

    def add_subject(self, subject_id: str, subject_name: str) -> bool:
        """Thêm môn học mới"""
        try:
            self.execute(
                "INSERT INTO subjects (subject_id, subject_name) VALUES (?, ?)",
                (subject_id, subject_name)
            )
            return True
        except Exception as e:
            logger.exception(f"Lỗi thêm môn học: {e}")
            return False

    def delete_subject(self, subject_id: str):
        """Xóa môn học"""
        self.execute("DELETE FROM subjects WHERE subject_id = ?", (subject_id,))

    # ==========================================================
    # Quản lý Lịch học (Schedules)
    # ==========================================================
    def get_schedules(self, class_name: str = None):
        """Lấy lịch học. Nếu truyền class_name thì chỉ lấy của lớp đó."""
        if class_name:
            return self.fetchall("SELECT * FROM schedules WHERE class_name = ?", (class_name,))
        return self.fetchall("SELECT * FROM schedules")

    def add_schedule(self, class_name: str, subject_id: str, day_of_week: int, start_time: str, end_time: str) -> bool:
        """Thêm lịch học vào thời khóa biểu"""
        try:
            self.execute(
                "INSERT INTO schedules (class_name, subject_id, day_of_week, start_time, end_time) VALUES (?, ?, ?, ?, ?)",
                (class_name, subject_id, day_of_week, start_time, end_time)
            )
            return True
        except Exception as e:
            logger.exception(f"Lỗi thêm lịch học: {e}")
            return False

    def delete_schedule(self, schedule_id: int):
        """Xóa một lịch học"""
        self.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))

    # ==========================================================
    # HÀM AI NỘI SOI: TÌM MÔN HỌC ĐANG DIỄN RA
    # ==========================================================
    def get_current_subject(self, class_name: str) -> str | None:
        """
        AI sẽ gọi hàm này và truyền vào Tên Lớp.
        Hệ thống tự động soi đồng hồ xem ngay giây phút này lớp đó đang học môn gì.
        Trả về: subject_id (Mã môn) hoặc None (Nếu đang rảnh/Không có lịch).
        """
        schedule = self.get_current_schedule(class_name)
        return schedule["subject_id"] if schedule else None

    def get_current_schedule(self, class_name: str):
        """Trả về lịch học đang diễn ra của một lớp."""
        now = datetime.now()
        schedules = self.fetchall(
            "SELECT * FROM schedules WHERE class_name = ? AND day_of_week = ?",
            (class_name, now.weekday()),
        )

        current_time = now.strftime("%H:%M:%S")
        return next(
            (
                schedule
                for schedule in schedules
                if schedule["start_time"] <= current_time[:5] <= schedule["end_time"]
            ),
            None,
        )

    def get_attendance_status(
        self,
        class_name: str,
        subject_id: str,
        attendance_date: str,
        attendance_time: str,
        late_minutes: int = 10,
        manual: bool = False,
    ) -> str:
        """Trả về Present, Late hoặc Closed theo khung điểm danh của buổi học."""
        date_value = datetime.strptime(attendance_date, "%Y-%m-%d")
        schedules = self.fetchall(
            """
            SELECT start_time
            FROM schedules
            WHERE class_name = ? AND subject_id = ? AND day_of_week = ?
            """,
            (class_name, subject_id, date_value.weekday()),
        )

        actual_time = datetime.strptime(
            f"{attendance_date} {attendance_time}", "%Y-%m-%d %H:%M:%S"
        )
        for schedule in schedules:
            start_time = datetime.strptime(
                f"{attendance_date} {schedule['start_time']}", "%Y-%m-%d %H:%M"
            )
            if actual_time < start_time:
                continue
            if actual_time <= start_time + timedelta(minutes=5):
                return "Present"
            if actual_time <= start_time + timedelta(minutes=late_minutes + 5):
                return "Late"
            if manual:
                return "Late"

        return "Closed"