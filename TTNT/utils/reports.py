# utils/reports.py
"""Kết quả điểm danh và thời gian hiện diện theo danh sách lớp."""

from __future__ import annotations

from datetime import date, timedelta

from utils.database import DatabaseManager
from utils.presence import format_duration, summarize

STATUS_VN = {"Present": "Đúng giờ", "Late": "Đi muộn"}

SESSION_COLUMNS = ["MSSV", "Họ tên", "Giờ điểm danh", "Điểm danh", "Thấy lần đầu", "Thấy lần cuối",
                   "Thời gian có mặt", "Tỷ lệ", "Số đoạn", "Đánh giá"]
SUMMARY_COLUMNS = ["MSSV", "Họ tên", "Số buổi", "Đúng giờ", "Đi muộn", "Vắng",
                   "Tổng thời gian có mặt", "Tỷ lệ trung bình"]


def class_learning_dates(db: DatabaseManager, class_name: str, today: date) -> set[str]:
    """
    Các ngày học của lớp tính đến hôm nay: theo thời gian học đã khai báo,
    cộng mọi ngày đã thực sự mở buổi học bằng camera (kể cả ngoài khoảng đó).
    """
    dates = {s["session_date"] for s in db.list_sessions(class_name) if s["session_date"] <= today.isoformat()}
    schedule = db.get_class_schedule(class_name)
    if not (schedule and schedule.get("start_date") and schedule.get("learning_days")):
        return dates
    try:
        day = date.fromisoformat(schedule["start_date"].strip())
        end = date.fromisoformat(schedule["end_date"].strip()) if schedule.get("end_date") else today
        weekdays = {int(x) for x in str(schedule["learning_days"]).split(",") if x.strip()}
    except ValueError:
        return dates
    while day <= min(today, end):
        if day.weekday() in weekdays:
            dates.add(day.isoformat())
        day += timedelta(days=1)
    return dates


def session_report(db: DatabaseManager, session_id: int) -> list[dict]:
    """Một dòng cho MỖI sinh viên trong lớp, kể cả người vắng."""
    session = db.get_session(session_id)
    if session is None:
        return []
    intervals = db.session_intervals(session_id)
    checkins = db.checkins(session["session_date"], session["subject_id"])

    rows = []
    for student in db.students_of_class(session["class_name"]):
        sid = student["student_id"]
        info = summarize(intervals.get(sid, []), session["monitored_seconds"], session["last_monitored"])
        checkin = checkins.get(sid)
        if checkin:
            status = STATUS_VN.get(checkin["status"], checkin["status"])
        elif info["segments"]:
            status = "Đến quá giờ"
        else:
            status = "Vắng"
        rows.append(dict(info, student_id=sid, full_name=student["full_name"], status=status,
                         checkin_time=checkin["attendance_time"] if checkin else ""))
    return rows


def session_row_values(row: dict) -> list:
    return [row["student_id"], row["full_name"], row["checkin_time"], row["status"],
            row["first_seen"], row["last_seen"], format_duration(row["total_seconds"]),
            f"{row['ratio']:.0%}", row["segments"], row["verdict"]]


def class_summary(db: DatabaseManager, class_name: str, subject_id: str) -> list[list]:
    """Cộng dồn mọi buổi đã mở của một lớp - môn."""
    sessions = db.list_sessions(class_name, subject_id)
    totals = {s["student_id"]: {"name": s["full_name"], "present": 0, "late": 0, "absent": 0,
                                "seconds": 0.0, "ratios": []}
              for s in db.students_of_class(class_name)}
    for session in sessions:
        for row in session_report(db, session["id"]):
            item = totals[row["student_id"]]
            if row["status"] == "Đúng giờ":
                item["present"] += 1
            elif row["status"] == "Đi muộn":
                item["late"] += 1
            else:
                item["absent"] += 1
            item["seconds"] += row["total_seconds"]
            if session["monitored_seconds"] > 0:      # buổi chỉ điểm danh tay không tính tỷ lệ
                item["ratios"].append(row["ratio"])

    result = []
    for sid, item in totals.items():
        average = sum(item["ratios"]) / len(item["ratios"]) if item["ratios"] else 0.0
        result.append([sid, item["name"], len(sessions), item["present"], item["late"], item["absent"],
                       format_duration(item["seconds"]), f"{average:.0%}"])
    return result


def export_table(path: str, columns: list[str], rows: list[list], sheet: str, notes: list[str] | None = None) -> None:
    import pandas as pd
    from openpyxl.styles import Alignment, Font, PatternFill

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        start = len(notes or [])
        pd.DataFrame(rows, columns=columns).to_excel(writer, index=False, sheet_name=sheet, startrow=start)
        ws = writer.sheets[sheet]
        for i, note in enumerate(notes or [], 1):
            ws.cell(row=i, column=1, value=note)
        for cell in ws[start + 1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill(start_color="1976D2", end_color="1976D2", fill_type="solid")
            cell.alignment = Alignment(horizontal="center")
        for index, name in enumerate(columns):
            ws.column_dimensions[chr(ord("A") + index)].width = max(14, len(name) + 4)
        ws.column_dimensions["B"].width = 28
