# School Attendance System - Phase 2: Camera Gateway

A camera-agnostic school attendance platform built with FastAPI and MongoDB. Redis and cloud synchronization are optional. Follow the [deployment and verification plan](docs/PHASE_11_EDGE_DEPLOYMENT.md) before deploying at a school.

See the [quick-start guide](QUICK_START.md) for setup and the [project documentation](docs/) for phase notes and deployment guides.

## Dashboard workflow

Administrators can create teacher accounts in **Teachers**, assign one or more
classes, reset passwords, and deactivate accounts. Teachers sign in on the same
page and can review and update daily attendance for their assigned classes.
Teacher accounts currently do not start camera scans; an administrator connects
the camera and runs the scan. Changing a teacher password or deactivating an
account invalidates that teacher's existing session.

For an existing MongoDB installation, back up the database before switching.
The backend creates MongoDB indexes at startup. Production requires an authenticated replica set or sharded cluster with verified TLS.

After starting the backend with administrator credentials, open [the local dashboard](http://127.0.0.1:8000/dashboard/).

1. In **Students**, enter the student ID and name and select **Add student**. To enroll a face where biometric enrollment is enabled, add a clear JPG, PNG, or WebP photo and confirm permission.
2. Select **Enroll** next to the student, choose a class, then select **Enroll student**. Use **Manage** to edit a student, move them between classes, or delete them while retaining their saved attendance.
3. In **Live Cameras**, add a webcam or a network stream. RTSP cameras use their RTSP/RTSPS stream URL; for ONVIF cameras and compatible NVR/DVR channels, enter the device-service URL and choose a media profile to fill the RTSP URL. HTTP/MJPEG cameras can use an HTTP/HTTPS stream URL. Enter camera credentials when required, then test the stream before saving. Proprietary vendor protocols without a standard stream URL are not directly supported.
4. In **Attendance**, select the class and today's date, choose the camera, and start camera attendance. After three consistent matches, the register saves one Present mark. Stop the run when finished. The register lets you review, correct, and export saved marks. Administrators can also clear marks for the selected class and date after stopping camera attendance.

Face detection and matching run locally using the bundled [YuNet and SFace models](https://docs.opencv.org/4.x/d0/dd4/tutorial_dnn_face.html). Keep the face encryption key in `secrets/face_embedding_key` or configure `FACE_EMBEDDING_KEY_FILE` in the backend environment. Keep the same key when restoring the database. The camera attendance workflow does not perform a liveness check.

MongoDB stores student photos in the `student_photos` collection.

Docker uses one build recipe in `backend/Dockerfile`. The default Compose file runs the CPU setup. The optional GPU and secrets overrides configure NVIDIA access and file-backed credentials, respectively. See the [deployment guide](docs/PHASE_11_EDGE_DEPLOYMENT.md).

## Current Status

**Phase 1** ✅ Complete: Foundation, configuration, health checks, API structure  
**Phase 2** ✅ Complete: Camera abstraction, RTSP gateway, bounded buffer, lifecycle management  
**Phase 3** (Coming): AI inference engine (person detection)  
**Phase 4** (Coming): Face recognition  
**Phase 5** (Coming): Attendance automation  

## Architecture Overview

This implementation includes **Phase 1 + Phase 2** delivering production-grade camera gateway with real-time streaming:

1. **Camera Abstraction Layer**: Protocol-agnostic interface (RTSP, ONVIF, HTTP/MJPEG ready)
2. **Real-Time Frame Capture**: OpenCV-based RTSP streaming with non-blocking capture
3. **Bounded-Buffer Architecture**: Latest-frame policy with automatic stale frame dropping
4. **Connection Lifecycle**: State machine with automatic reconnection and exponential backoff
5. **Health Monitoring**: FPS, errors, reconnects, dropped frames tracking
6. **Modularity**: Layered design allowing independent AI services
7. **Observability**: Structured logging and metrics at every stage
8. **Production-Ready**: Docker containerization, health checks, configuration management

### System Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────┐
│                      School Attendance System                   │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │          PHASE 2: CAMERA GATEWAY (Complete)             │  │
│  │  ┌──────────────┐         ┌─────────────────────────┐   │  │
│  │  │   Cameras    │         │ Camera Abstraction      │   │  │
│  │  │ (RTSP/ONVIF) │────────→│ - CameraProtocol       │   │  │
│  │  └──────┬───────┘         │ - RTSPCamera           │   │  │
│  │         │                  │ - FrameBuffer          │   │  │
│  │         │                  │ - ConnectionManager    │   │  │
│  │         │ Live Frames      └─────────────┬──────────┘   │  │
│  │         │                                │               │  │
│  │         └─────────────┬──────────────────┘               │  │
│  │                       │                                  │  │
│  │         ┌─────────────▼──────────────┐                  │  │
│  │         │  Bounded Frame Buffer      │                  │  │
│  │         │  (Redis, Latest N frames)  │                  │  │
│  │         │  - Latest-frame policy     │                  │  │
│  │         │  - TTL auto-expiration     │                  │  │
│  │         │  - Stale frame dropping    │                  │  │
│  │         └─────────────┬──────────────┘                  │  │
│  │                       │                                  │  │
│  │  Camera Health API:   │                                  │  │
│  │  - /connect           │                                  │  │
│  │  - /disconnect        │                                  │  │
│  │  - /health            │                                  │  │
│  │  - /latest-frame      │                                  │  │
│  └─────────────┬─────────┼──────────────────────────────────┘  │
│                │         │                                      │
│  ┌─────────────▼─────────▼────────────────────────────────────┐ │
│  │  PHASE 3+: AI INFERENCE & BEYOND (Future)                 │ │
│  │         ┌──────────────────┐                              │ │
│  │         │  AI Inference    │  (Non-blocking, async)      │ │
│  │         │  - Person Det.   │                              │ │
│  │         │  - Face Recog.   │                              │ │
│  │         └────────┬─────────┘                              │ │
│  │                  │                                         │ │
│  │         ┌────────▼──────────────┐                         │ │
│  │         │ Detection Storage     │                         │ │
│  │         │ (PostgreSQL)          │                         │ │
│  │         └───────────────────────┘                         │ │
│  └───────────────────────────────────────────────────────────┘ │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```                            │
│         │  - Detection Records    │                            │
│         │  - Metrics              │                            │
│         └─────────┬────────────────┘                           │
│                   │                                             │
│         ┌─────────▼──────────┐                                 │
│         │  API Layer         │                                 │
│         │  (/api/v1/*)       │                                 │
│         └────────────────────┘                                 │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

## Directory Structure

```
school_attendance_cameras/
├── backend/                          # FastAPI backend
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py                   # FastAPI app factory
│   │   ├── config.py                 # Pydantic settings (dev/prod)
│   │   ├── logging.py                # Structured JSON logging
│   │   ├── middleware.py             # Request/response logging
│   │   ├── database.py               # PostgreSQL connection pool
│   │   ├── redis_client.py           # Redis async client
│   │   │
│   │   ├── api/
│   │   │   ├── health.py             # Liveness/readiness probes
│   │   │   └── v1/
│   │   │       ├── cameras.py        # Camera CRUD endpoints (Phase 1)
│   │   │       ├── camera_lifecycle.py # Camera lifecycle (Phase 2)
│   │   │       ├── detections.py     # Detection logging endpoints
│   │   │       └── metrics.py        # Metrics aggregation endpoints
│   │   │
│   │   ├── cameras/                  # PHASE 2: Camera gateway
│   │   │   ├── __init__.py
│   │   │   ├── base_camera.py        # Abstract protocol interface
│   │   │   ├── rtsp_camera.py        # RTSP stream handler
│   │   │   ├── frame_buffer.py       # Bounded frame buffer
│   │   │   └── camera_manager.py     # Connection lifecycle manager
│   │   │
│   │   ├── models/
│   │   │   ├── models.py             # SQLAlchemy ORM (Camera, Detection)
│   │   │   └── schemas.py            # Pydantic schemas (validation)
│   │   │
│   │   ├── services/
│   │   │   ├── camera_service.py     # Camera business logic
│   │   │   ├── detection_service.py  # Detection business logic
│   │   │   └── metrics_service.py    # Metrics aggregation
│   │   │
│   │   └── core/
│   │       ├── exceptions.py         # Custom exceptions
│   │       └── constants.py          # App constants
│   │
│   ├── tests/
│   │   ├── conftest.py               # Pytest fixtures
│   │   ├── test_config.py
│   │   ├── test_database.py
│   │   ├── test_redis.py
│   │   ├── api/
│   │   │   └── test_health.py
│   │   ├── services/
│   │   │   └── (service tests)
│   │   └── cameras/                  # PHASE 2: Camera tests
│   │       ├── test_base_camera.py
│   │       ├── test_frame_buffer.py
│   │       ├── test_camera_manager.py
│   │       └── test_rtsp_camera.py
│   │
│   ├── requirements.txt              # Production dependencies
│   ├── requirements-dev.txt          # Dev dependencies (pytest, etc.)
│   ├── pytest.ini                    # Pytest configuration
│   └── Dockerfile                    # Docker image
│
├── docker-compose.yml                # Local development stack
├── .env.example                      # Environment variables template
├── .gitignore
└── README.md                         # This file
```

## Core Components

### 1. **Configuration Management** (`config.py`)
- Pydantic-based settings with validation
- Environment variable support with dev/prod modes
- Database, Redis, and logging configuration
- Auto-enables debug/reload in development mode

### 2. **Database Layer** (`database.py`)
- AsyncIO-based MongoDB connection with an application session facade
- Async context manager for session management
- Health check support
- Connection pooling with pre-ping validation

### 3. **Cache Layer** (`redis_client.py`)
- Async Redis client for bounded-buffer pattern
- TTL-based expiration for frame metadata
- Operations: get, set, incr, lpush, lrange, ltrim
- Critical for real-time performance: Drop stale frames, never block camera capture

### 4. **Structured Logging** (`logging.py`)
- JSON or plain-text formatted logs
- Correlation IDs for request tracing
- ISO 8601 timestamps on every log entry
- Request/response tracking middleware

### 5. **Service Layer**
- **CameraService**: Create, list, update, delete cameras; manage status
- **DetectionService**: Log person detections from AI engine; track statistics
- **MetricsService**: Aggregate system-wide and per-camera metrics

### 6. **Database Models** (`models/models.py`)
- **Camera**: Stores camera configuration, status, stream metadata
- **Detection**: Stores detection results with timestamps and confidence scores
- Audit fields (created_at, updated_at) for all entities

### 7. **API Endpoints** (`api/`)
- **Health Checks**: `/health/live` and `/health/ready` for orchestration
- **Cameras**: `POST/GET/PUT/DELETE /api/v1/cameras`
- **Detections**: `POST /api/v1/detections` (AI engine submission), `GET /api/v1/detections`
- **Metrics**: `GET /api/v1/metrics/system`, `GET /api/v1/metrics/camera/{id}`

## Getting Started

### Prerequisites
- Docker & Docker Compose
- Python 3.11+ (for local development)
- MongoDB 7+
- Redis 7+

### Local Development with Docker Compose

1. **Clone the repository and navigate to the project**
```bash
cd school_attendance_cameras
```

2. **Copy environment template**
```bash
cp .env.example .env.local
```

3. **Start the stack**
```bash
docker-compose up -d
```

This starts:
- MongoDB on port 27017
- Redis on port 6379
- FastAPI backend on port 8000

4. **Verify services are running**
```bash
curl http://localhost:8000/
curl http://localhost:8000/health/live
curl http://localhost:8000/health/ready
```

5. **Stop the stack**
```bash
docker-compose down
```

### Local Development Without Docker

1. **Create virtual environment**
```bash
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

2. **Install dependencies**
```bash
pip install -r backend/requirements-dev.txt
```

3. **Set up PostgreSQL and Redis** (ensure they're running locally)

4. **Create .env.local**
```bash
cp .env.example .env.local
# Configure MongoDB and export AUTH_USERNAME and AUTH_PASSWORD_FILE before starting the backend.
```

5. **Run the application**
```bash
cd backend
uvicorn app.main:create_app --host 127.0.0.1 --port 8000 --reload --factory
```

6. **Run tests**
```bash
cd backend
pytest -v
```

## API Examples

### Create a Camera
```bash
curl -X POST http://localhost:8000/api/v1/cameras \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Main Entrance",
    "description": "Main entrance camera",
    "camera_type": "rtsp",
    "stream_url": "rtsp://192.168.1.100:554/stream1",
    "location": "Building A, Floor 1",
    "is_active": true
  }'
```

### Submit a Detection
```bash
curl -X POST http://localhost:8000/api/v1/detections \
  -H "Content-Type: application/json" \
  -d '{
    "camera_id": 1,
    "frame_number": 1234,
    "timestamp": "2024-09-01T10:30:00Z",
    "num_people": 25,
    "detection_model": "yolov8",
    "detection_version": "v1.0",
    "average_confidence": 0.87,
    "min_confidence": 0.75,
    "max_confidence": 0.95,
    "processing_latency_ms": 45.2,
    "capture_to_detection_latency_ms": 150.5
  }'
```

### Get System Metrics
```bash
curl http://localhost:8000/api/v1/metrics/system
```

### Get Camera Metrics
```bash
curl http://localhost:8000/api/v1/metrics/camera/1
```

### List Detections
```bash
curl "http://localhost:8000/api/v1/detections?camera_id=1&skip=0&limit=20"
```

## Real-Time Performance Strategy

The system implements a **bounded-buffer, latest-frame architecture** to ensure real-time performance:

### Frame Processing Pipeline

```
Camera Stream (Unbounded)
        ↓
   Capture Handler (Independent Service - Future Phase 2)
        ↓
   Redis Bounded Buffer (Max 30 frames)
        ↓
   AI Inference Engine (Async - Future Phase 3)
        ↓
   Detection Result → PostgreSQL + Metrics
```

### Key Constraints

1. **No Unbounded Queues**: Frame metadata stored in Redis with TTL
2. **Latest-Frame Policy**: Older frames automatically expire (TTL = 5s default)
3. **Async Inference**: AI processing never blocks camera capture
4. **Per-Stage Metrics**: Timestamp on every operation for latency tracking

### Metrics Collected

- **Capture Latency**: Time from frame capture to inference submission
- **Processing Latency**: Time for inference on a single frame
- **Detection Latency**: Time from detection to database storage
- **Queue Depth**: Number of pending frames in Redis buffer
- **Camera Status**: Last frame timestamp, errors

## Development Workflow

### Adding a New Endpoint

1. Create schema in `app/models/schemas.py`
2. Create service method in `app/services/`
3. Create API route in `app/api/v1/`
4. Add tests in `backend/tests/`

### Running Tests

```bash
cd backend
pytest -v                    # Run all tests
pytest tests/test_config.py  # Run specific test file
pytest -v --cov             # Run with coverage report
```

### Code Style

```bash
# Format code
black backend/app

# Sort imports
isort backend/app

# Lint
flake8 backend/app

# Type checking
mypy backend/app
```

## Production Deployment

For production deployment:

1. Use `docker-compose.prod.yml` (future Phase 1.5)
2. Set `ENVIRONMENT=production` in environment variables
3. Use managed MongoDB and Redis services (MongoDB Atlas, ElastiCache)
4. Configure health checks for orchestration (Kubernetes, Docker Swarm)
5. Set up monitoring and alerting for metrics
6. Enable HTTPS and API authentication (future)

## Future Phases

### Phase 2: Camera Gateway Service
- RTSP/ONVIF camera stream ingestion
- Bounded-buffer management
- Frame capture metrics and statistics
- Independent microservice deployable on edge

### Phase 3: AI Inference Engine
- Person detection (YOLO, MediaPipe)
- Multi-frame tracking
- Latency optimization for real-time processing
- GPU support for edge deployment

### Phase 4: Face Recognition
- Face detection and extraction
- Face embedding generation
- Student face database management
- Identification confidence thresholds

### Phase 5: Attendance Automation
- Automatic roll call generation
- Multi-frame confirmation logic
- Time-based attendance rules
- Integration with school systems (SIS)

## Monitoring & Observability

### Health Checks
- **Liveness**: `/health/live` - Is the service running?
- **Readiness**: `/health/ready` - Is it ready for traffic?

### Metrics Endpoints
- System-wide metrics: `/api/v1/metrics/system`
- Per-camera metrics: `/api/v1/metrics/camera/{id}`
- Time-range analytics: `/api/v1/metrics/time-range?hours_back=24`

### Logging
All requests logged with:
- Correlation ID for tracing
- ISO 8601 timestamps
- Request/response times
- Error details and stack traces

## Configuration

### Environment Variables

```bash
# Application
ENVIRONMENT=development          # development or production
DEBUG=true                       # Enable debug mode
APP_NAME=School Attendance      # App display name
HOST=0.0.0.0                     # Server host
PORT=8000                        # Server port

# Database
DB_HOST=localhost
DB_PORT=27017
DB_NAME=attendance_db
DB_URI=mongodb://localhost:27017

# Redis
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB=0
REDIS_TTL=3600                  # Default TTL for keys

# Logging
LOG_LEVEL=INFO                  # DEBUG, INFO, WARNING, ERROR
LOG_FORMAT=json                 # json or plain
```

## License

(To be determined)

## Contributing

(To be determined)

## Support

For issues or questions, please open a GitHub issue or contact the development team.
