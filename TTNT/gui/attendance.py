# StudentAttendance/gui/attendance.py
from __future__ import annotations

import threading
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import messagebox, ttk

import cv2
from PIL import Image, ImageTk

from utils.attendance_manager import AttendanceManager
from utils.camera import Camera
from utils.database import DatabaseManager
from utils.face_encoder import FaceEncoder
from utils.helpers import logger, modern_theme_colors
from utils.presence import format_duration
from utils.recognizer import Recognizer
from utils.reports import session_report
from utils.tracking import UNKNOWN
from utils.trainer import load_model
from utils.vision import VisionPipeline

COLORS = {"present": (0, 200, 0), "closed": (0, 165, 255), "wait": (0, 255, 255),
          "other": (0, 0, 255), "error": (0, 0, 255)}


class AttendanceFrame:
    def __init__(self, parent: tk.Widget, db: DatabaseManager, base_dir: Path, on_marked=None) -> None:
        self.parent = parent
        self.db = db
        self.base_dir = base_dir
        self.on_marked = on_marked
        self.colors = modern_theme_colors()

        self.camera = Camera()
        self.manager = AttendanceManager(db)
        self.recognizer = Recognizer([], [])
        self.pipeline: VisionPipeline | None = None
        self.worker: threading.Thread | None = None
        self.result = None
        self.overlay: list[tuple] = []
        self.running = False
        self.last_table_refresh = datetime.min

        self.class_var = tk.StringVar()
        self.subject_var = tk.StringVar()
        self.duration_var = tk.StringVar(value="90")
        self.liveness_var = tk.BooleanVar(value=False)
        self.schedule_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Sẵn sàng")
        self.info_var = tk.StringVar(value="Camera: ✗")
        self.schedule = None

        self._build_ui()
        self.reload_encodings()
        self._on_class_change()

    # ------------------------------------------------------------------ giao diện
    def _build_ui(self) -> None:
        wrapper = tk.Frame(self.parent, bg=self.colors["bg"])
        wrapper.pack(fill="both", expand=True)
        wrapper.bind("<Destroy>", lambda e: self.stop() if e.widget is wrapper else None)

        right = tk.Frame(wrapper, bg="white", highlightthickness=1,
                         highlightbackground=self.colors["border"], width=320)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)

        left = tk.Frame(wrapper, bg="white", highlightthickness=1, highlightbackground=self.colors["border"])
        left.pack(side="left", fill="both", expand=True, padx=(0, 10))

        tk.Label(left, text="Điểm danh và theo dõi hiện diện", bg="white", fg=self.colors["text"],
                 font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=16, pady=(10, 4))

        table_box = tk.Frame(left, bg="white")
        table_box.pack(side="bottom", fill="x", padx=16, pady=(0, 10))
        columns = ("sid", "name", "status", "time", "total")
        self.tree = ttk.Treeview(table_box, columns=columns, show="headings", height=6)
        for col, title, width in zip(columns, ["MSSV", "Họ tên", "Điểm danh", "Giờ vào", "Có mặt"],
                                     [90, 200, 110, 90, 90]):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, anchor="center")
        scroll = ttk.Scrollbar(table_box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="x", expand=True)
        scroll.pack(side="right", fill="y")

        holder = tk.Frame(left, bg="#111827")
        holder.pack(fill="both", expand=True, padx=16, pady=(0, 10))
        holder.pack_propagate(False)
        self.holder = holder
        self.preview_label = tk.Label(holder, bg="#111827")
        self.preview_label.pack(expand=True)

        def title(text):
            tk.Label(right, text=text, bg="white", fg=self.colors["muted"],
                     font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=16, pady=(10, 2))

        def button(text, command, color):
            tk.Button(right, text=text, command=command, bg=color, fg="white", bd=0, pady=8,
                      cursor="hand2", font=("Segoe UI", 10, "bold")).pack(fill="x", padx=16, pady=3)

        title("Lớp")
        self.class_box = ttk.Combobox(right, textvariable=self.class_var, state="readonly",
                                      values=self.db.class_names())
        self.class_box.pack(fill="x", padx=16)
        self.class_box.bind("<<ComboboxSelected>>", self._on_class_change)
        if self.class_box["values"]:
            self.class_box.current(0)

        title("Môn học")
        self.subject_box = ttk.Combobox(
            right, textvariable=self.subject_var, state="readonly",
            values=[f"{s['subject_id']} - {s['subject_name']}" for s in self.db.get_subjects()])
        self.subject_box.pack(fill="x", padx=16)
        tk.Label(right, textvariable=self.schedule_var, bg="white", fg="#0369a1", wraplength=280,
                 justify="left", font=("Segoe UI", 9, "italic")).pack(anchor="w", padx=16, pady=(4, 0))

        row = tk.Frame(right, bg="white")
        row.pack(fill="x", padx=16, pady=(4, 0))
        tk.Label(row, text="Thời lượng (phút):", bg="white", font=("Segoe UI", 9)).pack(side="left")
        self.duration_box = ttk.Spinbox(row, from_=1, to=300, textvariable=self.duration_var, width=6)
        self.duration_box.pack(side="right")

        tk.Checkbutton(right, text="Yêu cầu nhắm - mở mắt (chống ảnh giả)", variable=self.liveness_var,
                       bg="white", font=("Segoe UI", 9)).pack(anchor="w", padx=12, pady=(8, 4))

        button("Bắt đầu buổi học", self.start, "#16a34a")
        button("Dừng camera", self.stop, "#dc2626")
        button("Nạp lại dữ liệu khuôn mặt", self.reload_encodings, "#2563eb")

        box = tk.Frame(right, bg="#f0f9ff", highlightthickness=1, highlightbackground="#bae6fd")
        box.pack(fill="x", padx=16, pady=(10, 6))
        tk.Label(box, textvariable=self.info_var, bg="#f0f9ff", fg="#0369a1", justify="left",
                 wraplength=270, font=("Consolas", 9)).pack(anchor="w", padx=10, pady=8)
        tk.Label(right, textvariable=self.status_var, bg="white", fg=self.colors["text"], justify="left",
                 wraplength=285, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=16, pady=(4, 0))

    # ------------------------------------------------------------------ điều khiển
    def _on_class_change(self, _event=None) -> None:
        class_name = self.class_var.get()
        self.schedule = self.db.get_current_schedule(class_name) if class_name else None
        values = list(self.subject_box["values"])
        if self.schedule:
            for value in values:
                if value.split(" - ")[0] == self.schedule["subject_id"]:
                    self.subject_var.set(value)
            self.schedule_var.set(
                f"Theo thời khóa biểu: {self.schedule['start_time']} - {self.schedule['end_time']}")
            self.subject_box.configure(state="disabled")
            self.duration_box.configure(state="disabled")
        else:
            if values and not self.subject_var.get():
                self.subject_var.set(values[0])
            self.schedule_var.set("Không có lịch lúc này: buổi ngoài lịch bắt đầu từ bây giờ.")
            self.subject_box.configure(state="readonly")
            self.duration_box.configure(state="normal")

    def _session_times(self) -> tuple[str, str] | None:
        if self.schedule:
            return self.schedule["start_time"], self.schedule["end_time"]
        try:
            minutes = int(self.duration_var.get())
        except ValueError:
            return None
        if not 1 <= minutes <= 300:
            return None
        now = datetime.now()
        end = min(now + timedelta(minutes=minutes), now.replace(hour=23, minute=59))
        return now.strftime("%H:%M"), end.strftime("%H:%M")

    def start(self) -> None:
        if self.running:
            return
        self._on_class_change()
        class_name, subject = self.class_var.get(), self.subject_var.get()
        times = self._session_times()
        if not class_name or not subject or times is None:
            messagebox.showwarning("Thiếu thông tin", "Hãy chọn lớp, môn học và thời lượng hợp lệ (1-300 phút).")
            return
        if not self.recognizer.total_faces():
            messagebox.showwarning("Thiếu dữ liệu", "Chưa có sinh viên nào đăng ký khuôn mặt.")
            return
        if not self.camera.start():
            messagebox.showerror("Lỗi", "Không thể kết nối với Camera.")
            return

        session = self.manager.open_session(class_name, subject.split(" - ")[0], *times)
        self.pipeline = VisionPipeline(self.recognizer, self.liveness_var.get())
        self.running = True
        self.result = None
        self.overlay = []
        self.status_var.set(f"Buổi {session['start_time']} - {session['end_time']} đang diễn ra")
        self._refresh_table()
        self._update_frame()

    def stop(self) -> None:
        if not self.running:
            return
        self.running = False
        if self.worker:
            self.worker.join(timeout=3)
        self.camera.stop()
        self.manager.close()
        try:
            self.preview_label.configure(image="")
            self.preview_label.image = None
            self.info_var.set("Camera: ✗")
            self.status_var.set("Đã dừng. Xem chi tiết ở mục 'Kết quả buổi học'.")
            self._refresh_table()
        except tk.TclError:
            pass  # màn hình đã bị đóng

    def reload_encodings(self) -> None:
        encodings, ids = FaceEncoder().load_all_encodings()
        self.recognizer.update_database(encodings, ids, load_model(self.base_dir / "data" / "model"))
        self.status_var.set(f"{self.recognizer.total_faces()} sinh viên có dữ liệu khuôn mặt.\n"
                            f"Bộ phân loại: {self.recognizer.model_note}")

    # ------------------------------------------------------------------ vòng lặp
    def _analyze(self, frame) -> None:
        try:
            self.result = self.pipeline.process(frame)
        except Exception as exc:  # luồng nền không được làm sập giao diện
            logger.exception(exc)
            self.result = []

    def _apply(self, faces) -> None:
        now = datetime.now()
        self.manager.tick(now)
        self.overlay = []
        recognized = 0
        message = None
        for face in faces:
            if face.identity == UNKNOWN:
                label = "Unknown" if face.candidate == UNKNOWN else "Dang xac minh..."
                color = (0, 0, 255) if face.candidate == UNKNOWN else (0, 255, 255)
            elif not face.live:
                label, color = f"{face.identity} - hay chop mat", (255, 128, 0)
                message = f"{face.identity}: hãy nhắm mắt khoảng nửa giây rồi mở ra."
            else:
                recognized += 1
                state, text = self.manager.observe(face.identity, now)
                color = COLORS[state]
                label = f"{face.identity} d={face.distance:.2f}"
                student = self.db.get_student(face.identity)
                message = f"{student['full_name'] if student else face.identity}\n{text}"
            self.overlay.append((face.box, color, label))

        if message:
            self.status_var.set(message)
        session = self.db.get_session(self.manager.session["id"])
        self.info_var.set(f"Camera: ✓\nKhuôn mặt: {len(faces)} | Đã nhận diện: {recognized}\n"
                          f"Thời gian giám sát: {format_duration(session['monitored_seconds'])}")

    def _refresh_table(self) -> None:
        if self.manager.session is None:
            return
        self.tree.delete(*self.tree.get_children())
        for row in session_report(self.db, self.manager.session["id"]):
            self.tree.insert("", "end", values=(
                row["student_id"], row["full_name"], row["status"], row["checkin_time"],
                format_duration(row["total_seconds"])))
        self.last_table_refresh = datetime.now()

    def _update_frame(self) -> None:
        if not self.running:
            return
        if self.manager.is_over():
            self.stop()
            self.status_var.set("Buổi học đã kết thúc.")
            return

        frame = self.camera.read()
        if frame is not None:
            if self.worker is None or not self.worker.is_alive():
                if self.result is not None:
                    self._apply(self.result)
                    self.result = None
                self.worker = threading.Thread(target=self._analyze, args=(frame.copy(),), daemon=True)
                self.worker.start()

            for (top, right, bottom, left), color, label in self.overlay:
                cv2.rectangle(frame, (left, top), (right, bottom), color, 2)
                cv2.putText(frame, label, (left, max(20, top - 10)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)

            width, height = self.holder.winfo_width(), self.holder.winfo_height()
            if width > 10 and height > 10:   # giữ đúng tỷ lệ khung hình
                scale = min(width / frame.shape[1], height / frame.shape[0])
                frame = cv2.resize(frame, (int(frame.shape[1] * scale), int(frame.shape[0] * scale)))
            image = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)))
            self.preview_label.configure(image=image)
            self.preview_label.image = image

        if (datetime.now() - self.last_table_refresh).total_seconds() >= 2:
            self._refresh_table()
        self.preview_label.after(30, self._update_frame)
