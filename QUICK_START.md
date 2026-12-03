# Quick Start Guide - School Attendance System Phase 1

## 📋 What Was Built

A production-grade FastAPI backend for a school attendance system with:
- ✅ MongoDB database for persistent storage
- ✅ Redis cache for bounded-buffer frame storage
- ✅ Structured JSON logging with correlation IDs
- ✅ Health check endpoints (liveness/readiness probes)
- ✅ RESTful API for camera management
- ✅ Detection logging endpoints
- ✅ System & per-camera metrics
- ✅ Docker & docker-compose for local development
- ✅ Unit test structure with pytest
- ✅ Configuration management with dev/prod modes

## 🚀 Getting Started (5 minutes)

### Option 1: Docker Compose (Recommended)

```bash
# 1. Navigate to project
cd school_attendance_cameras

# 2. Start the stack
docker-compose up -d

# 3. Verify it's running
curl http://localhost:8000/
# Should return: {"service": "School Attendance System", "version": "0.1.0", ...}

# 4. Check health
curl http://localhost:8000/health/live
curl http://localhost:8000/health/ready
```

**Services:**
- Backend API: http://localhost:8000
- MongoDB: localhost:27017
- Redis: localhost:6379

### Option 2: Local Development (Python 3.11+)

```bash
# 1. Navigate to project
cd school_attendance_cameras

# 2. Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# 3. Install dependencies
pip install -r backend/requirements-dev.txt

# 4. Copy environment
cp .env.example .env.local
# Configure MongoDB and export AUTH_USERNAME and AUTH_PASSWORD_FILE before starting the backend.

# 5. Start MongoDB and Redis
# (Ensure they're running locally)

# 6. Run the application
cd backend
uvicorn app.main:create_app --host 127.0.0.1 --port 8000 --reload --factory

# 7. In another terminal, run tests
cd backend
pytest -v
```

## 📡 API Quick Start

### Test with a webcam or RTSP camera

Open **Live Cameras** in the [local dashboard](http://127.0.0.1:3000/). In **Add camera**, enter a name and choose a source.

- For a laptop or USB webcam attached to the backend computer, start with webcam index `0` and select **Test webcam**.
- For a network camera, enter its RTSP stream URL and any required credentials, then select **Test RTSP stream**.

Select **Save camera**, then **Connect** to view the preview. Select **Disconnect** when finished.

If index `0` is not the right device, try `1`. On Windows, allow desktop apps to access the camera in **Settings → Privacy & security → Camera**, and close other apps that may already be using it. This direct webcam option requires the backend to run on the same computer as the webcam; Docker deployments need separate webcam device passthrough configuration.

Redis is optional for the local dashboard and webcam preview. Docker Compose starts the project's Redis service when Docker is available.

### 1. Create a Camera

```bash
curl -X POST http://localhost:8000/api/v1/cameras \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Main Entrance",
    "camera_type": "rtsp",
    "stream_url": "rtsp://192.168.1.100:554/stream",
    "location": "Building A",
    "is_active": true
  }'

# Response: Camera object with ID (e.g., {"id": 1, "name": "Main Entrance", ...})
```

### 2. Submit a Detection (from AI Engine)

```bash
curl -X POST http://localhost:8000/api/v1/detections \
  -H "Content-Type: application/json" \
  -d '{
    "camera_id": 1,
    "frame_number": 100,
    "timestamp": "2024-09-01T10:30:00Z",
    "num_people": 25,
    "detection_model": "yolov8",
    "average_confidence": 0.87,
    "processing_latency_ms": 45.2,
    "capture_to_detection_latency_ms": 150.5
  }'
```

### 3. List Detections for a Camera

```bash
curl "http://localhost:8000/api/v1/detections?camera_id=1&skip=0&limit=20"
```

### 4. Get System Metrics

```bash
curl http://localhost:8000/api/v1/metrics/system
```

### 5. Get Camera Metrics

```bash
curl http://localhost:8000/api/v1/metrics/camera/1
```

## 📁 Project Structure

```
school_attendance_cameras/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI app factory
│   │   ├── config.py            # Configuration
│   │   ├── database.py          # MongoDB connection/session facade
│   │   ├── redis_client.py      # Redis cache
│   │   ├── logging.py           # Structured logging
│   │   ├── middleware.py        # Request logging
│   │   ├── models/              # ORM + Schemas
│   │   ├── services/            # Business logic
│   │   ├── api/                 # Endpoints
│   │   │   ├── health.py        # Liveness/readiness
│   │   │   └── v1/
│   │   │       ├── cameras.py
│   │   │       ├── detections.py
│   │   │       └── metrics.py
│   │   └── core/                # Constants, exceptions
│   ├── tests/                   # Unit tests
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   └── Dockerfile
├── docker-compose.yml
├── .env.example
├── .gitignore
└── README.md                    # Full documentation
```

## 🧪 Running Tests

```bash
cd backend

# Run all tests
pytest -v

# Run specific test
pytest tests/test_config.py -v

# Run with coverage
pytest --cov=app tests/
```

## 🔧 Configuration

### Environment Variables

Edit `.env.local` for local development:

```bash
# Application
ENVIRONMENT=development
DEBUG=true
PORT=8000

# Database
DB_HOST=localhost
DB_PORT=27017
DB_NAME=attendance_db
DB_URI=mongodb://localhost:27017

# Redis
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB=0

# Logging
LOG_LEVEL=INFO
LOG_FORMAT=json
```

## 📊 Architecture Overview

```
Camera Stream (RTSP/ONVIF/etc.)
    ↓
Bounded Buffer (Redis, max 30 frames, TTL 5s)
    ↓
AI Inference Engine (Future Phase 2-3)
    ↓
Detection Results → MongoDB + Metrics
    ↓
REST API (/api/v1/*)
```

**Key Design Principles:**
- **No Unbounded Queues**: Stale frames automatically expire
- **Non-Blocking Capture**: AI inference never blocks camera streams
- **Measurable Latency**: Every operation timestamped
- **Production-Ready**: Health checks, metrics, structured logging

## 🚦 Health Checks (Kubernetes/Docker Ready)

**Liveness Probe** (Is the service running?)
```bash
curl http://localhost:8000/health/live
# Returns 200 if service is alive (checks database and Redis connectivity)
```

**Readiness Probe** (Is it ready for traffic?)
```bash
curl http://localhost:8000/health/ready
# Returns 200 only if database and Redis are both healthy
```

## 🛑 Stopping Services

```bash
# Stop Docker services
docker-compose down

# Stop local server (Ctrl+C in terminal)
# Tests continue running independently
```

## 📝 Next Steps

### For Phase 2 (Camera Gateway):
1. Implement camera stream ingestion (RTSP/ONVIF)
2. Create frame buffering with bounded queue
3. Implement latency tracking
4. Deploy as independent microservice

### For Phase 3 (AI Engine):
1. Integrate YOLO for person detection
2. Implement multi-frame tracking
3. Add confidence scoring
4. Deploy on GPU (edge or cloud)

### For Phase 4 (Face Recognition):
1. Add face detection
2. Generate face embeddings
3. Build student database
4. Implement identification logic

### For Phase 5 (Attendance):
1. Implement automatic roll call
2. Add multi-frame confirmation
3. Integrate with school SIS
4. Handle edge cases and rules

## 📚 Documentation

- **Full Architecture**: See [README.md](README.md)
- **API Endpoints**: See endpoint docstrings in `backend/app/api/`
- **Configuration**: See `backend/app/config.py`
- **Database Models**: See `backend/app/models/models.py`

## 🐛 Troubleshooting

### Docker: "Ports already in use"
```bash
# Find process using port
lsof -i :8000  # On macOS/Linux
# Or manually change ports in docker-compose.yml
```

### Database connection error
```bash
# Check MongoDB is running
docker-compose logs mongodb

# Check connection string in .env.local
```

### Redis connection error
```bash
# Check Redis is running
docker-compose logs redis

# Verify connection
redis-cli ping  # Should return PONG
```

### Tests failing
```bash
# Check if all dependencies are installed
pip install -r backend/requirements-dev.txt

# Run with verbose output
pytest -vv tests/test_config.py
```

## 📞 Support

For issues or questions:
1. Check README.md for full documentation
2. Review test examples in `backend/tests/`
3. Check logs: `docker-compose logs backend`
4. Verify configuration in `.env.local`

---

**Congratulations!** You now have a production-grade foundation for a real-time school attendance system. 🎉

Next: Choose your Phase 2 priority (Camera Gateway, AI Engine, or another component).
