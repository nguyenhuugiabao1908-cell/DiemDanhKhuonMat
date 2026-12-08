# StudentAttendance/gui/sessions.py
"""Kết quả điểm danh theo danh sách lớp và thống kê thời gian có mặt."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from utils.database import DatabaseManager
from utils.helpers import modern_theme_colors
from utils.presence import format_duration
from utils.reports import (SESSION_COLUMNS, SUMMARY_COLUMNS, class_summary, export_table,
                           session_report, session_row_values)


class SessionsFrame:
    def __init__(self, parent: tk.Widget, db: DatabaseManager, base_dir: Path) -> None:
        self.db = db
        self.colors = modern_theme_colors()
        self.sessions: list = []
        self.session_rows: list[list] = []
        self.summary_rows: list[list] = []

        wrapper = tk.Frame(parent, bg="white", highlightthickness=1, highlightbackground=self.colors["border"])
        wrapper.pack(fill="both", expand=True)

        top = tk.Frame(wrapper, bg="white")
        top.pack(fill="x", padx=16, pady=(14, 8))
        tk.Label(top, text="Kết quả buổi học", bg="white", fg=self.colors["text"],
                 font=("Segoe UI", 15, "bold")).pack(side="left")
        tk.Label(top, text="Lớp:", bg="white", font=("Segoe UI", 10, "bold")).pack(side="left", padx=(30, 5))
        self.class_box = ttk.Combobox(top, values=db.class_names(), state="readonly", width=14)
        self.class_box.pack(side="left")
        self.class_box.bind("<<ComboboxSelected>>", lambda e: self.refresh())

        notebook = ttk.Notebook(wrapper)
        notebook.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        by_session = tk.Frame(notebook, bg="white")
        by_class = tk.Frame(notebook, bg="white")
        notebook.add(by_session, text="Theo từng buổi")
        notebook.add(by_class, text="Tổng hợp theo lớp - môn")

        # ---- theo buổi
        bar = tk.Frame(by_session, bg="white")
        bar.pack(fill="x", pady=8, padx=8)
        tk.Label(bar, text="Buổi học:", bg="white").pack(side="left")
        self.session_box = ttk.Combobox(bar, state="readonly", width=52)
        self.session_box.pack(side="left", padx=6)
        self.session_box.bind("<<ComboboxSelected>>", lambda e: self.show_session())
        self._button(bar, "Xuất Excel", self.export_session, "#107c41")
        self._button(bar, "Xóa buổi", self.delete_session, "#dc2626")
        self._button(bar, "Làm mới", self.refresh, "#2563eb")
        self.info_var = tk.StringVar()
        tk.Label(by_session, textvariable=self.info_var, bg="white", fg="#475569", justify="left",
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=8)
        self.session_tree = self._table(by_session, SESSION_COLUMNS,
                                        [80, 160, 90, 95, 90, 90, 100, 60, 60, 110])

        # ---- tổng hợp
        bar = tk.Frame(by_class, bg="white")
        bar.pack(fill="x", pady=8, padx=8)
        tk.Label(bar, text="Môn học:", bg="white").pack(side="left")
        self.subject_box = ttk.Combobox(
            bar, state="readonly", width=40,
            values=[f"{s['subject_id']} - {s['subject_name']}" for s in db.get_subjects()])
        self.subject_box.pack(side="left", padx=6)
        self.subject_box.bind("<<ComboboxSelected>>", lambda e: self.show_summary())
        self._button(bar, "Xuất Excel", self.export_summary, "#107c41")
        self.summary_tree = self._table(by_class, SUMMARY_COLUMNS, [90, 200, 70, 80, 80, 70, 160, 120])

        if self.class_box["values"]:
            self.class_box.current(0)
        if self.subject_box["values"]:
            self.subject_box.current(0)
        self.refresh()

    def _button(self, parent, text, command, color):
        tk.Button(parent, text=text, command=command, bg=color, fg="white", bd=0, padx=14, pady=5,
                  cursor="hand2", font=("Segoe UI", 9, "bold")).pack(side="right", padx=(8, 0))

    def _table(self, parent, columns, widths) -> ttk.Treeview:
        body = tk.Frame(parent, bg="white")
        body.pack(fill="both", expand=True, padx=8, pady=8)
        tree = ttk.Treeview(body, columns=columns, show="headings")
        for column, width in zip(columns, widths):
            tree.heading(column, text=column)
            tree.column(column, width=width, anchor="center")
        scroll = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.tag_configure("bad", foreground="#dc2626")
        return tree

    def refresh(self) -> None:
        self.sessions = self.db.list_sessions(self.class_box.get())
        self.session_box["values"] = [
            f"{s['session_date']}  {s['start_time']}-{s['end_time']}  |  {s['subject_id']} - {s['subject_name']}"
            for s in self.sessions]
        if self.sessions:
            self.session_box.current(0)
        else:
            self.session_box.set("")
        self.show_session()
        self.show_summary()

    def _current(self):
        index = self.session_box.current()
        return self.sessions[index] if 0 <= index < len(self.sessions) else None

    def show_session(self) -> None:
        self.session_tree.delete(*self.session_tree.get_children())
        session = self._current()
        if session is None:
            self.session_rows = []
            self.info_var.set("Lớp này chưa có buổi học nào được mở từ màn hình Điểm danh.")
            return
        report = session_report(self.db, session["id"])
        self.session_rows = [session_row_values(r) for r in report]
        for row, values in zip(report, self.session_rows):
            bad = row["status"] in ("Vắng", "Đến quá giờ") or row["verdict"] != "Đủ thời gian"
            self.session_tree.insert("", "end", values=values, tags=("bad",) if bad else ())
        attended = sum(r["status"] in ("Đúng giờ", "Đi muộn") for r in report)
        enough = sum(r["verdict"] == "Đủ thời gian" for r in report)
        self.info_var.set(
            f"Sĩ số: {len(report)}   |   Đã điểm danh: {attended}   |   Đủ thời gian: {enough}   |   "
            f"Camera giám sát: {format_duration(session['monitored_seconds'])}")

    def show_summary(self) -> None:
        self.summary_tree.delete(*self.summary_tree.get_children())
        subject = self.subject_box.get().split(" - ")[0]
        self.summary_rows = class_summary(self.db, self.class_box.get(), subject) if subject else []
        for values in self.summary_rows:
            self.summary_tree.insert("", "end", values=values)

    def delete_session(self) -> None:
        session = self._current()
        if session is None:
            return
        if messagebox.askyesno(
                "Xác nhận", f"Xóa buổi ngày {session['session_date']}?\n"
                            "Dữ liệu hiện diện và lượt điểm danh của lớp trong buổi này sẽ bị xóa."):
            self.db.delete_session(session["id"])
            self.refresh()

    def _export(self, columns, rows, sheet, notes, name) -> None:
        if not rows:
            messagebox.showinfo("Thông báo", "Không có dữ liệu để xuất.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")],
                                            initialfile=name)
        if not path:
            return
        try:
            export_table(path, columns, rows, sheet, notes)
            messagebox.showinfo("Thành công", "Đã xuất file Excel.")
        except Exception as exc:
            messagebox.showerror("Lỗi", f"Không thể xuất file: {exc}")

    def export_session(self) -> None:
        session = self._current()
        if session is None:
            return
        notes = [f"Lớp {session['class_name']} - {session['subject_name']}",
                 f"Ngày {session['session_date']}, {session['start_time']} - {session['end_time']}",
                 self.info_var.get()]
        self._export(SESSION_COLUMNS, self.session_rows, "Buoi_hoc", notes,
                     f"buoi_{session['class_name']}_{session['session_date']}.xlsx")

    def export_summary(self) -> None:
        notes = [f"Lớp {self.class_box.get()} - {self.subject_box.get()}"]
        self._export(SUMMARY_COLUMNS, self.summary_rows, "Tong_hop", notes,
                     f"tong_hop_{self.class_box.get()}.xlsx")
