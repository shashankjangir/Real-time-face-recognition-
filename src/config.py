"""
Configuration module for Real-Time Facial Recognition & Access System
Edge-optimized settings for Raspberry Pi 5, OpenCV, and SQLite.
"""

import os
from pathlib import Path

# Base Paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"
KNOWN_FACES_DIR = BASE_DIR / "known_faces"

DATA_DIR.mkdir(parents=True, exist_ok=True)
REPORTS_DIR.mkdir(parents=True, exist_ok=True)
KNOWN_FACES_DIR.mkdir(parents=True, exist_ok=True)

# ============================================================================
# CAMERA & FRAME CAPTURE SETTINGS (Raspberry Pi 5 / Edge)
# ============================================================================
CAMERA_BACKEND = os.getenv("CAMERA_BACKEND", "auto")  # "auto", "picamera2", "opencv", "synthetic"
CAMERA_INDEX = int(os.getenv("CAMERA_INDEX", "0"))     # USB camera index if using opencv
CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480
CAMERA_FPS = 30
FRAME_SKIP = 3  # Submit every Nth captured frame
FRAME_QUEUE_SIZE = 2  # Bound queued work; discard oldest under load
CAMERA_RETRY_SECONDS = 0.5  # First wait before reopening a failed camera; doubles each time
CAMERA_RETRY_MAX_SECONDS = 10.0
MAX_FRAME_AGE_SECONDS = 0.5  # Discard stale work before inference and before action

# ============================================================================
# FACE RECOGNITION (SCRFD finds faces, ArcFace describes them)
# ============================================================================
FACE_MODEL = "scrfd_500m+arcface_mbf"  # Stored with every face; faces of different models cannot be compared
MODELS_DIR = BASE_DIR / "models"
EMBEDDING_SIZE = 512
DETECTION_SCORE = 0.5  # How certain SCRFD must be that something is a face
DETECTION_SIZE = 640  # Longest side of the picture given to SCRFD
MODEL_THREADS = 1  # Per frame; NUM_WORKER_THREADS frames run side by side
# Cosine distance: 0 is the same picture, about 1 is a stranger. Cautious starting values for
# ArcFace, not measured on real students yet. A lower threshold admits fewer wrong people.
RECOGNITION_THRESHOLD = 0.55
RECOGNITION_MIN_MARGIN = 0.10  # The next closest person must be at least this much further away.

MIN_FACE_SIZE = 20  # Minimum face size in pixels

ENROLLMENT_MIN_QUALITY = 0.70
RECOMMENDED_FACES = 3  # Captures per person, for example with and without glasses
MAX_FACES_PER_PERSON = 5

# ============================================================================
# ARRIVALS & DOOR
# ============================================================================
ARRIVAL_GAP_SECONDS = 3.0  # Out of view this long before the same person counts as arriving again
UNKNOWN_SECONDS = 3.0  # Unrecognised this long before it is saved as a failed attempt
SAME_DISTANCE_RATIO = 0.8  # A second face this close in size means "one person at a time"
RESULT_SECONDS = 3.0  # How long the door screen shows a result
WAITING_SECONDS = 300  # How long a call for staff stays on the staff page
EXPECT_SECONDS = 20  # Time to look at the camera after typing a roll number
ENROLLING_SECONDS = 6  # Face check-ins stay paused this long after the last capture or quality check
EVENT_PHOTO_SIZE = 240
MEAL_PHOTO_DAYS = 7
ATTEMPT_DAYS = 30
BACKUP_DIR = os.getenv("BACKUP_DIR", "")  # Daily copies go here; use another device
BACKUPS_KEPT = 14

# ============================================================================
# LOGINS & PINS
# ============================================================================
LOGIN_HOURS = 12
DOOR_LOGIN_DAYS = 200  # The door screen stays signed in for a whole semester
LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_SECONDS = 300
PASSWORD_MIN_LENGTH = 10
PIN_MAX_FAILURES = 5
PIN_LOCK_SECONDS = 300

# Drawing / Annotation overlay on live video
ENABLE_VIDEO_OVERLAY = True
COLOR_KNOWN_FACE = (0, 220, 115)     # Bright Green (BGR)
COLOR_UNKNOWN_FACE = (0, 50, 240)    # Crimson Red (BGR)
COLOR_OTHER_FACE = (170, 170, 170)   # Grey: visible but not being checked
COLOR_HIGHLIGHT = (255, 180, 50)     # Amber/Blue (BGR)
COLOR_BOX_THICKNESS = 2
TEXT_FONT_SCALE = 0.55
TEXT_THICKNESS = 2

# ============================================================================
# DATABASE & INDEXING SETTINGS (SQLite + WAL Mode)
# ============================================================================
DATABASE_FILE = str(DATA_DIR / "faces.db")
DATABASE_TIMEOUT = 30.0  # seconds
DATABASE_ISOLATION_LEVEL = None  # Autocommit mode for low write-latency
ENABLE_WAL_MODE = True  # Write-Ahead Logging for non-blocking concurrent reads/writes

# Connection pool settings
DB_POOL_SIZE = 5
DB_POOL_TIMEOUT = 10.0

# ============================================================================
# ACCESS LOGGING & THROTTLING
# ============================================================================
LOG_CONFIDENCE_THRESHOLD = 0.50  # Legacy setting; policy uses RECOGNITION_THRESHOLD only

# ============================================================================
# WEB SERVER & MJPEG STREAMING
# ============================================================================
# Only this computer can connect by default. Opening it to the network needs HTTPS.
WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1")
PHONE_PORT = 5443  # Encrypted address for phones, only with "Start Dashboard for Phones.cmd"
TLS_CERTIFICATE = os.getenv("TLS_CERTIFICATE", "")
TLS_KEY = os.getenv("TLS_KEY", "")
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
WEB_PORT = 5000
DEBUG_MODE = False
THREADED_MODE = True

# MJPEG streaming
MJPEG_QUALITY = 82  # JPEG quality (1-100)
MJPEG_FRAME_RATE = 25  # Target stream display FPS

# ============================================================================
# RETIRED FILES
# ============================================================================
# Older versions copied face data here. It is only ever deleted now, never written or read.
ENCODINGS_FILE = str(DATA_DIR / "encodings.pkl")

# ============================================================================
# CSV REPORT SETTINGS
# ============================================================================
MAX_HISTORY_HOURS = 24 * 366  # Longest period one history or CSV request may cover
MAX_HISTORY_ROWS = 500
CSV_DELIMITER = ","
CSV_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
CSV_REPORT_FIELDS = ["timestamp", "person_name", "confidence", "status", "match_distance", "identity_id"]

# ============================================================================
# EDGE INFERENCE PERFORMANCE TARGETS (Raspberry Pi 5 Verification)
# ============================================================================
TARGET_LATENCY_MS = 300.0   # Edge inference latency budget (<300 ms per identity)
TARGET_FPS = 15.0          # Minimum video throughput (15-20 FPS)
TARGET_IDENTITIES = 50     # Target enrolled identities
TARGET_ACCURACY = 0.95     # >95% classification accuracy

# Worker threads for multi-threaded inference pipeline
NUM_WORKER_THREADS = 4

# Logging
LOG_LEVEL = "INFO"
LOG_FILE = str(DATA_DIR / "access_system.log")
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 3
