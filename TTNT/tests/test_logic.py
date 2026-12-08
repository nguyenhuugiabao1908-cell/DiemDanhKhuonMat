# tests/test_logic.py
"""Kiểm thử logic nghiệp vụ. Chạy tại thư mục TTNT:  python -m unittest -v"""

import pickle
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

from database.database import Database
from database.schema import SCHEMA
from models.student import Student
from utils import config
from utils.attendance_manager import AttendanceManager, attendance_status
from utils.database import DatabaseManager
from utils.liveness import BlinkDetector, eye_aspect_ratio
from utils.presence import summarize
from utils.recognizer import Recognizer
from utils.reports import class_learning_dates, class_summary, session_report
from utils.tracking import UNKNOWN, FaceTracker, iou
from utils.trainer import load_model, make_folds, train

START = datetime(2026, 12, 7, 7, 0, 0)


def memory_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:", check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def vector(seed: int, noise: float = 0.0, noise_seed: int = 0) -> np.ndarray:
    base = np.random.default_rng(seed).normal(0, 0.09, 128)
    return base + np.random.default_rng(1000 + noise_seed).normal(0, noise, 128)


class DatabaseCase(unittest.TestCase):
    """Dùng CSDL trong bộ nhớ, không đụng tới attendance.db."""

    def setUp(self):
        self.saved = Database().connection
        Database().connection = memory_connection()
        self.db = DatabaseManager()
        for sid, cls in (("11111111", "L1"), ("22222222", "L1"), ("33333333", "L2")):
            self.db.add_student(Student(None, sid, f"SV {sid}", cls, "CNTT", f"{sid}@x.vn", "0900000000"))
        self.db.add_subject("CV", "Thị giác máy tính")

    def tearDown(self):
        Database().connection.close()
        Database().connection = self.saved


class AttendanceRules(unittest.TestCase):
    def test_status_boundaries(self):
        at = lambda minutes, seconds=0: attendance_status(START, START + timedelta(minutes=minutes, seconds=seconds))
        self.assertEqual(at(0), "Present")
        self.assertEqual(at(5), "Present")
        self.assertEqual(at(5, 1), "Late")
        self.assertEqual(at(15), "Late")
        self.assertEqual(at(15, 1), "Closed")
        self.assertEqual(at(-1), "Closed")


class SessionFlow(DatabaseCase):
    def run_session(self):
        manager = AttendanceManager(self.db)
        session = manager.open_session("L1", "CV", "07:00", "08:00", now=START)
        # Camera chạy 60 phút, mỗi giây một chu kỳ.
        # SV1 có mặt suốt, mất khỏi khung hình 30 giây (vẫn tính liên tục).
        # SV2 đến phút thứ 10 và rời lớp từ phút 30.
        for second in range(0, 3601):
            now = START + timedelta(seconds=second)
            manager.tick(now)
            if not 600 <= second < 630:
                manager.observe("11111111", now)
            if 600 <= second <= 1800:
                manager.observe("22222222", now)
        manager.close()
        return session["id"]

    def test_presence_and_checkin(self):
        session_id = self.run_session()
        rows = {r["student_id"]: r for r in session_report(self.db, session_id)}
        self.assertEqual(set(rows), {"11111111", "22222222"})

        first = rows["11111111"]
        self.assertEqual(first["status"], "Đúng giờ")
        self.assertEqual(first["segments"], 1)
        self.assertAlmostEqual(first["total_seconds"], 3600, delta=2)
        self.assertEqual(first["verdict"], "Đủ thời gian")

        second = rows["22222222"]
        self.assertEqual(second["status"], "Đi muộn")
        self.assertAlmostEqual(second["total_seconds"], 1200, delta=2)
        self.assertEqual(second["verdict"], "Rời sớm")
        self.assertAlmostEqual(self.db.get_session(session_id)["monitored_seconds"], 3600, delta=2)

    def test_long_gap_opens_new_segment(self):
        manager = AttendanceManager(self.db)
        session = manager.open_session("L1", "CV", "07:00", "08:00", now=START)
        for second in (0, 10, 20, 20 + config.PRESENCE_MAX_GAP + 1, 30 + config.PRESENCE_MAX_GAP + 1):
            manager.observe("11111111", START + timedelta(seconds=second))
        manager.close()
        spans = self.db.session_intervals(session["id"])["11111111"]
        self.assertEqual(len(spans), 2)
        self.assertEqual(summarize(spans, 0, None)["total_seconds"], 30)   # 20 s + 10 s

    def test_camera_pause_is_not_counted(self):
        manager = AttendanceManager(self.db)
        session = manager.open_session("L1", "CV", "07:00", "08:00", now=START)
        for second in (0, 1, 2, 3, 600, 601):
            manager.tick(START + timedelta(seconds=second))
        self.assertEqual(self.db.get_session(session["id"])["monitored_seconds"], 4)

    def test_other_class_and_outside_hours(self):
        manager = AttendanceManager(self.db)
        manager.open_session("L1", "CV", "07:00", "08:00", now=START)
        self.assertEqual(manager.observe("33333333", START)[0], "other")
        self.assertEqual(manager.observe("11111111", START - timedelta(minutes=1))[0], "wait")
        # Đến trước giờ rồi vẫn được điểm danh khi vào giờ (không bị khóa trạng thái)
        self.assertEqual(manager.observe("11111111", START)[0], "present")
        self.assertEqual(manager.observe("22222222", START + timedelta(minutes=20))[0], "closed")

    def test_summary_and_delete(self):
        session_id = self.run_session()
        summary = {r[0]: r for r in class_summary(self.db, "L1", "CV")}
        self.assertEqual(summary["11111111"][2:6], [1, 1, 0, 0])
        self.assertEqual(summary["22222222"][2:6], [1, 0, 1, 0])
        self.db.delete_session(session_id)
        self.assertEqual(self.db.session_intervals(session_id), {})
        self.assertFalse(self.db.attendance_exists("11111111", "2026-12-07", "CV"))


class LearningDates(DatabaseCase):
    def test_session_outside_term_still_counts(self):
        # Khai giảng ngày mai (thứ Ba tuần sau là 15/12), nhưng hôm nay 08/12 đã mở buổi bằng camera
        self.db.save_class_schedule("L1", "2026-12-09", "2027-01-09", "1")
        today = date(2026, 12, 8)
        self.assertEqual(class_learning_dates(self.db, "L1", today), set())
        self.db.get_or_create_session("L1", "CV", "2026-12-08", "09:00", "09:30")
        self.assertEqual(class_learning_dates(self.db, "L1", today), {"2026-12-08"})
        self.assertEqual(class_learning_dates(self.db, "L1", date(2026, 12, 16)), {"2026-12-08", "2026-12-15"})


class FaceData(DatabaseCase):
    def test_multiple_samples_and_cascade(self):
        self.db.replace_image_samples("11111111", "a.jpg", [("original", vector(1)), ("flip", vector(1, 0.01))])
        self.db.replace_image_samples("11111111", "a.jpg", [("original", vector(1))])
        self.db.replace_image_samples("11111111", "b.jpg", [("original", vector(1, 0.01, 2))])
        self.assertEqual(self.db.sample_counts()["11111111"], (2, 2))
        np.testing.assert_array_equal(self.db.load_samples()[0]["encoding"], vector(1))
        self.db.delete_student("11111111")
        self.assertEqual(self.db.load_samples(), [])

    def test_delete_face_data(self):
        self.db.add_face_sample("22222222", vector(2), "x.jpg", "original")
        self.db.delete_face_data("22222222")
        self.assertEqual(self.db.load_samples(), [])

    def test_admin_password(self):
        self.assertTrue(self.db.verify_admin("admin", "admin123"))
        self.assertFalse(self.db.change_admin_password("admin", "sai", "matkhaumoi"))
        self.assertTrue(self.db.change_admin_password("admin", "admin123", "matkhaumoi"))
        self.assertFalse(self.db.verify_admin("admin", "admin123"))
        self.assertTrue(self.db.verify_admin("admin", "matkhaumoi"))


class Migration(unittest.TestCase):
    def test_old_pickle_vector_is_moved(self):
        saved = Database().connection
        connection = Database().connection = memory_connection()
        try:
            old_schema = SCHEMA[:SCHEMA.index("CREATE TABLE IF NOT EXISTS face_samples")]
            connection.executescript(old_schema)
            connection.execute("INSERT INTO students(student_id, full_name, class_name) VALUES('1','A','L')")
            connection.execute("INSERT INTO face_encodings(student_id, encoding, image_path) VALUES(?,?,?)",
                               ("1", pickle.dumps(vector(5)), "p.jpg"))
            with mock.patch.object(DatabaseManager, "_backup") as backup:
                db = DatabaseManager()
                DatabaseManager()
            backup.assert_called_once()
            rows = db.load_samples()
            self.assertEqual(len(rows), 1)
            np.testing.assert_array_equal(rows[0]["encoding"], vector(5))
        finally:
            connection.close()
            Database().connection = saved


class Tracking(unittest.TestCase):
    def test_iou(self):
        self.assertEqual(iou((0, 10, 10, 0), (0, 10, 10, 0)), 1.0)
        self.assertEqual(iou((0, 10, 10, 0), (20, 30, 30, 20)), 0.0)
        self.assertAlmostEqual(iou((0, 10, 10, 0), (0, 15, 10, 5)), 1 / 3)

    def test_identity_needs_votes(self):
        tracker = FaceTracker()
        for step in range(config.VOTE_REQUIRED):
            track = tracker.update([(0, 100, 100, 0)], step * 0.1)[0]
            self.assertEqual(track.identity, UNKNOWN)
            track.vote("11111111", 0.3, step * 0.1)
        self.assertEqual(track.identity, "11111111")
        self.assertFalse(track.needs_encoding(0.3))
        self.assertTrue(track.needs_encoding(0.3 + config.REVERIFY_SECONDS))
        track.vote(UNKNOWN, 0.9, 5.0)                 # kiểm tra lại thất bại
        self.assertEqual(track.identity, UNKNOWN)

    def test_tracks_follow_and_expire(self):
        tracker = FaceTracker()
        first = tracker.update([(0, 100, 100, 0)], 0.0)[0]
        self.assertIs(tracker.update([(5, 105, 105, 5)], 0.5)[0], first)
        self.assertIsNot(tracker.update([(5, 105, 105, 5)], 10.0)[0], first)


class Liveness(unittest.TestCase):
    def test_ear(self):
        eye = [(0, 0), (1, 1), (2, 1), (3, 0), (2, -1), (1, -1)]
        self.assertAlmostEqual(eye_aspect_ratio(eye), 4 / 6)

    def test_blink_sequence(self):
        detector = BlinkDetector()
        for ear in (0.30, 0.31, 0.30, 0.29):
            self.assertFalse(detector.update(ear))
        self.assertFalse(detector.update(0.12))
        self.assertTrue(detector.update(0.30))

    def test_still_photo_never_passes(self):
        detector = BlinkDetector()
        self.assertFalse(any(detector.update(0.30 + 0.01 * (i % 3)) for i in range(100)))


class Model(unittest.TestCase):
    def rows(self, people=3, images=4):
        rows = []
        for person in range(people):
            for image in range(images):
                for index, kind in enumerate(("original", "flip")):
                    rows.append({"student_id": str(person), "image_path": f"{image}.jpg", "augmentation": kind,
                                 "encoding": vector(person, 0.012, person * 100 + image * 10 + index)})
        return rows

    def test_folds_keep_variants_together(self):
        rows = self.rows()
        labels = [r["student_id"] for r in rows]
        groups = [r["student_id"] + r["image_path"] for r in rows]
        folds = make_folds(labels, groups)
        self.assertEqual(len(folds), 4)
        for test in folds:
            held = {g for g, t in zip(groups, test) if t}
            kept = {g for g, t in zip(groups, test) if not t}
            self.assertFalse(held & kept)
        self.assertEqual(make_folds(["a", "b", "b"], ["1", "2", "3"]), [])

    def test_train_and_reject_stranger(self):
        rows = self.rows()
        with tempfile.TemporaryDirectory() as folder:
            report = train(rows, Path(folder))
            model = load_model(Path(folder))
        self.assertEqual(report["students"], 3)
        self.assertTrue(report["scores"])
        low, high = config.TOLERANCE_RANGE
        self.assertTrue(low <= report["calibration"]["threshold"] <= high)
        recognizer = Recognizer([r["encoding"] for r in rows], [r["student_id"] for r in rows], model)
        self.assertEqual(recognizer.identify(vector(1, 0.012, 999))[0], "1")
        self.assertEqual(recognizer.identify(vector(77))[0], UNKNOWN)

    def test_stale_model_is_ignored(self):
        recognizer = Recognizer([vector(1)], ["1"], {"classes": ["1", "2"], "classifier": None,
                                                     "threshold": 0.5, "name": "x"})
        self.assertIsNone(recognizer.classifier)
        self.assertEqual(recognizer.tolerance, config.DEFAULT_TOLERANCE)

    def test_training_needs_two_people(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(ValueError):
            train(self.rows(people=1), Path(folder))


if __name__ == "__main__":
    unittest.main()
