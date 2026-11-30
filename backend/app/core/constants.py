"""
Application constants.
"""

# Camera-related constants
MAX_CAMERAS = 100
CAMERA_STATUS_ACTIVE = "active"
CAMERA_STATUS_INACTIVE = "inactive"
CAMERA_STATUS_ERROR = "error"

CAMERA_TYPES = [
    "rtsp",
    "onvif",
    "nvr",
    "dvr",
]

# Detection-related constants
MAX_PEOPLE_PER_FRAME = 1000
DETECTION_CONFIDENCE_THRESHOLD = 0.5

# Redis keys patterns
REDIS_CAMERA_KEY_PREFIX = "camera:"
REDIS_DETECTION_KEY_PREFIX = "detection:"
REDIS_FRAME_BUFFER_PREFIX = "frame_buffer:"
REDIS_METRICS_PREFIX = "metrics:"

# Frame buffer configuration (bounded buffer)
MAX_FRAME_BUFFER_SIZE = 30  # Maximum frames to keep in Redis
FRAME_TTL_SECONDS = 5  # Time-to-live for frame metadata

# Metrics configuration
METRICS_RETENTION_MINUTES = 60  # Keep metrics for 1 hour
METRICS_AGGREGATION_INTERVAL_SECONDS = 60  # Aggregate metrics every minute

# API pagination
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100

# API versions
API_V1_PREFIX = "/api/v1"
