# utils/config.py
"""Tham số của hệ thống. Chỉnh tại đây khi hiệu chỉnh bằng thực nghiệm."""

# ----- Phát hiện và nhận diện -----
DETECT_SCALE = 0.5          # thu nhỏ khung hình khi phát hiện; mã hóa vẫn trên ảnh gốc
DEFAULT_TOLERANCE = 0.45    # ngưỡng khoảng cách khi chưa huấn luyện mô hình
TOLERANCE_RANGE = (0.35, 0.55)

# ----- Bám vết (tracking) và bỏ phiếu theo thời gian -----
TRACK_IOU = 0.3             # IoU tối thiểu để coi là cùng một khuôn mặt
TRACK_MAX_AGE = 1.5         # giây không thấy thì hủy vết
VOTE_WINDOW = 5             # số lần mã hóa gần nhất được xét
VOTE_REQUIRED = 3           # số phiếu tối thiểu để xác nhận danh tính
REVERIFY_SECONDS = 3.0      # đã xác nhận thì bao lâu mã hóa lại một lần
MAX_ENCODE_PER_CYCLE = 2    # số khuôn mặt tối đa được mã hóa trong một chu kỳ

# ----- Chất lượng ảnh -----
BLUR_THRESHOLD = 60.0       # phương sai Laplacian trên vùng mặt 150x150
MIN_FACE_SIZE = 100         # cạnh khuôn mặt tối thiểu khi đăng ký (pixel)
BRIGHTNESS_RANGE = (50, 215)
DARK_THRESHOLD = 90         # vùng ảnh tối hơn mức này thì cân bằng sáng CLAHE

# ----- Điểm danh -----
ON_TIME_MINUTES = 5         # trong khoảng này tính là đúng giờ
LATE_MINUTES = 15           # sau mốc này không điểm danh bằng camera

# ----- Theo dõi sự hiện diện -----
PRESENCE_MAX_GAP = 60       # vắng khỏi khung hình tối đa (giây) vẫn tính là liên tục
PRESENCE_MIN_RATIO = 0.8    # tỷ lệ thời gian có mặt tối thiểu
EARLY_LEAVE_MINUTES = 10    # không thấy trong ngần ấy phút cuối thì coi là rời sớm

# ----- Chống giả mạo bằng chớp mắt -----
BLINK_CLOSED_RATIO = 0.75   # EAR < 75% mức mở mắt thì coi là đang nhắm
