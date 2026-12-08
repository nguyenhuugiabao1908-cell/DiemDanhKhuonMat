# database/init_db.py
"""Khởi tạo CSDL thủ công. Ứng dụng cũng tự tạo bảng khi chạy lần đầu."""

import sys
from pathlib import Path

# Thay sys.path[0] (thư mục database/) để database.py không che mất package "database"
sys.path[0] = str(Path(__file__).resolve().parent.parent)

from utils.database import DatabaseManager  # noqa: E402

DatabaseManager()
print("Database initialized.")
