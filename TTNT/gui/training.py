# StudentAttendance/gui/training.py
"""Chuẩn bị dữ liệu, trích đặc trưng và huấn luyện bộ phân loại."""

from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from utils.database import DatabaseManager
from utils.face_encoder import extract_samples
from utils.helpers import logger, modern_theme_colors
from utils.trainer import load_report, train


class TrainingFrame:
    def __init__(self, parent: tk.Widget, db: DatabaseManager, base_dir: Path) -> None:
        self.db = db
        self.base_dir = base_dir
        self.model_dir = base_dir / "data" / "model"
        self.colors = modern_theme_colors()
        self.busy = False

        wrapper = tk.Frame(parent, bg="white", highlightthickness=1, highlightbackground=self.colors["border"])
        wrapper.pack(fill="both", expand=True)
        self.wrapper = wrapper

        top = tk.Frame(wrapper, bg="white")
        top.pack(fill="x", padx=16, pady=(14, 8))
        tk.Label(top, text="Dữ liệu và huấn luyện mô hình", bg="white", fg=self.colors["text"],
                 font=("Segoe UI", 15, "bold")).pack(side="left")
        for text, command, color in (("2. Huấn luyện và đánh giá", self.run_training, "#7c3aed"),
                                     ("1. Trích đặc trưng từ ảnh", self.run_extraction, "#2563eb")):
            tk.Button(top, text=text, command=command, bg=color, fg="white", bd=0, padx=14, pady=6,
                      cursor="hand2", font=("Segoe UI", 10, "bold")).pack(side="right", padx=(8, 0))

        self.status_var = tk.StringVar(value="Sẵn sàng")
        self.progress = ttk.Progressbar(wrapper, maximum=100)
        self.progress.pack(fill="x", padx=16)
        tk.Label(wrapper, textvariable=self.status_var, bg="white", fg="#475569").pack(anchor="w", padx=16, pady=4)

        body = tk.Frame(wrapper, bg="white")
        body.pack(fill="both", expand=True, padx=16, pady=(0, 16))

        columns = ("sid", "name", "class", "files", "images", "samples")
        self.tree = ttk.Treeview(body, columns=columns, show="headings")
        for column, title, width in zip(columns, ["MSSV", "Họ tên", "Lớp", "Tệp ảnh", "Ảnh đã dùng", "Số véc-tơ"],
                                        [90, 170, 70, 70, 90, 80]):
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, anchor="center")
        self.tree.pack(side="left", fill="both", expand=True)

        self.report = tk.Text(body, width=52, font=("Consolas", 10), bg="#f8fafc", relief="flat",
                              padx=12, pady=10, wrap="word")
        self.report.pack(side="left", fill="y", padx=(10, 0))

        self.refresh()
        self.show_report(load_report(self.model_dir))

    def _image_files(self, student_id: str) -> list[Path]:
        return sorted((self.base_dir / "data" / "faces" / student_id).glob("*.jpg"))

    def refresh(self) -> None:
        self.tree.delete(*self.tree.get_children())
        counts = self.db.sample_counts()
        for student in self.db.get_students():
            sid = student["student_id"]
            images, samples = counts.get(sid, (0, 0))
            self.tree.insert("", "end", values=(sid, student["full_name"], student["class_name"],
                                                len(self._image_files(sid)), images, samples))

    def show_report(self, report: dict | None) -> None:
        self.report.configure(state="normal")
        self.report.delete("1.0", "end")
        if report is None:
            text = ("Chưa huấn luyện.\n\nCần ít nhất 2 sinh viên có dữ liệu. Để đánh giá được, mỗi người "
                    "cần từ 2 ảnh gốc trở lên (khuyến nghị 5 ảnh, dùng nút 'Chụp tự động').")
        else:
            lines = [f"Huấn luyện lúc : {report['trained_at']}",
                     f"Số sinh viên   : {report['students']}",
                     f"Ảnh gốc        : {report['original_images']}",
                     f"Số véc-tơ      : {report['samples']}", ""]
            if report["scores"]:
                lines.append(f"Kiểm định chéo {report['folds']} phần (theo ảnh gốc):")
                lines += [f"  {name:<18}{score:>7.1%}" for name, score in report["scores"].items()]
            else:
                lines.append("Không đủ ảnh để kiểm định chéo (có người chỉ có 1 ảnh).")
            cal = report["calibration"]
            lines += ["", f"Mô hình chọn   : {report['selected']}",
                      f"Ngưỡng từ chối : {cal['threshold']:.3f}"]
            if cal["far"] is not None:
                lines += [f"FAR / FRR      : {cal['far']:.1%} / {cal['frr']:.1%}",
                          f"(trên {cal['genuine_pairs']} cặp cùng người, {cal['impostor_pairs']} cặp khác người)"]
            lines += ["", "Lưu ý: số liệu tính trên dữ liệu đăng ký, chưa phải độ chính xác khi chạy thật."]
            text = "\n".join(lines)
        self.report.insert("1.0", text)
        self.report.configure(state="disabled")

    # ------------------------------------------------------------------ tác vụ nền
    def _alive(self) -> bool:
        try:
            return bool(self.wrapper.winfo_exists())
        except tk.TclError:
            return False

    def run_extraction(self) -> None:
        if self.busy:
            return
        jobs = [(s["student_id"], path) for s in self.db.get_students()
                for path in self._image_files(s["student_id"])]
        if not jobs:
            messagebox.showinfo("Thông báo", "Chưa có ảnh nào trong data/faces.")
            return
        self.busy = True
        results: list[tuple] = []

        def work():
            for sid, path in jobs:
                try:
                    samples, message = extract_samples(path)
                except Exception as exc:
                    logger.exception(exc)
                    samples, message = [], str(exc)
                results.append((sid, path, samples, message))

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        saved = {"count": 0, "rejected": []}

        def poll():
            if not self._alive():
                return
            while saved["count"] < len(results):      # ghi CSDL trên luồng giao diện
                sid, path, samples, message = results[saved["count"]]
                if samples:
                    self.db.replace_image_samples(sid, str(path), samples)
                else:
                    saved["rejected"].append(f"{path.name}: {message}")
                saved["count"] += 1
            self.progress["value"] = saved["count"] / len(jobs) * 100
            self.status_var.set(f"Đang xử lý ảnh {saved['count']}/{len(jobs)}...")
            if thread.is_alive() or saved["count"] < len(results):
                self.wrapper.after(200, poll)
                return
            self.busy = False
            self.refresh()
            note = f"Xong: {len(jobs) - len(saved['rejected'])}/{len(jobs)} ảnh đạt."
            self.status_var.set(note)
            if saved["rejected"]:
                messagebox.showwarning("Ảnh không đạt (không bị xóa)", "\n".join(saved["rejected"][:12]))

        poll()

    def run_training(self) -> None:
        if self.busy:
            return
        rows = self.db.load_samples()
        self.busy = True
        outcome: dict = {}

        def work():
            try:
                outcome["report"] = train(rows, self.model_dir)
            except Exception as exc:
                logger.exception(exc)
                outcome["error"] = str(exc)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        self.status_var.set("Đang huấn luyện...")

        def poll():
            if not self._alive():
                return
            if thread.is_alive():
                self.wrapper.after(200, poll)
                return
            self.busy = False
            if "error" in outcome:
                self.status_var.set("Huấn luyện không thành công.")
                messagebox.showwarning("Không thể huấn luyện", outcome["error"])
                return
            self.progress["value"] = 100
            self.status_var.set("Đã huấn luyện và lưu mô hình tại data/model.")
            self.show_report(outcome["report"])

        poll()
