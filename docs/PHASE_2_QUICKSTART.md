# Phase 2 Quick Start: Camera Gateway

## 🎯 What's New in Phase 2

- **Camera Abstraction Layer**: Protocol-agnostic interface for all camera types
- **RTSP Stream Capture**: OpenCV-based real-time RTSP stream handling
- **Bounded Frame Buffer**: Latest-frame policy in Redis (no queue growth)
- **Connection Manager**: Lifecycle management with automatic reconnection
- **Health Metrics**: FPS, errors, reconnects, dropped frames
- **Lifecycle Endpoints**: Connect/disconnect/status APIs

## 🚀 Quick Start (10 minutes)

### 1. Start the Stack (If Not Already Running)

```bash
cd school_attendance_cameras
docker-compose up -d

# Verify it's running
curl http://localhost:8000/health/live
```

### 2. Create a Camera

```bash
curl -X POST http://localhost:8000/api/v1/cameras \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Front Door",
    "camera_type": "rtsp",
    "stream_url": "rtsp://192.168.1.100:554/stream",
    "location": "Building A",
    "is_active": true
  }'

# Response: {"id": 1, "name": "Front Door", ...}
```

### 3. Connect to Camera

```bash
curl -X POST http://localhost:8000/api/v1/cameras/1/connect

# Response: {"status": "connected", "camera_id": 1, "state": "online"}
```

### 4. Check Camera Health

```bash
curl http://localhost:8000/api/v1/cameras/1/health

# Response:
# {
#   "camera_id": 1,
#   "state": "online",
#   "connected": true,
#   "health_status": "healthy",
#   "frames_captured": 250,
#   "capture_fps": 24.8,
#   "stream_errors": 0,
#   "reconnect_count": 0
# }
```

### 5. Get Latest Frame

```bash
curl http://localhost:8000/api/v1/cameras/1/latest-frame

# Response:
# {
#   "camera_id": 1,
#   "frame": {
#     "frame_id": 250,
#     "timestamp": "2024-09-01T10:30:45.123Z",
#     "width": 1920,
#     "height": 1080,
#     "encoding": "jpeg",
#     "processing_latency_ms": 33.5
#   }
# }
```

### 6. List Connected Cameras

```bash
curl http://localhost:8000/api/v1/cameras/

# Response:
# {
#   "total": 1,
#   "cameras": [
#     {
#       "camera_id": 1,
#       "name": "Front Door",
#       "type": "rtsp",
#       "state": "online",
#       "connected": true,
#       "capture_fps": 24.8
#     }
#   ]
# }
```

### 7. Disconnect Camera

```bash
curl -X POST http://localhost:8000/api/v1/cameras/1/disconnect

# Response: {"status": "disconnected", "camera_id": 1}
```

## 🏗️ Architecture Concepts

### Real-Time Performance

The system maintains **independent, non-blocking camera capture**:

```
RTSP Stream (Real-time)
    ↓
Frame Capture (Background thread, non-blocking)
    ↓
Bounded Buffer (Redis, latest-frame policy)
    ↓
AI Processing (Async, always gets newest frame)
```

**Key Property**: If AI processing is slow, stale frames are automatically discarded. No queue growth. Latest frame always available.

### Camera States

```
CREATED
   ↓
CONNECTING ──→ ONLINE ──→ DEGRADED
   ↓                         ↓
OFFLINE ←──── RECONNECTING ──┘
```

- **ONLINE**: Connected, capturing frames
- **DEGRADED**: Connected but experiencing issues
- **RECONNECTING**: Lost connection, auto-reconnecting (exponential backoff)
- **OFFLINE**: Not connected or unable to connect

### Health Metrics

Every connected camera exposes:
- **Connection Status**: current state
- **Capture Performance**: FPS, frame count, dropped frames
- **Reliability**: reconnection count, stream errors
- **Timing**: last frame timestamp, connection time

## 🧪 Running Tests

### Run All Camera Tests

```bash
cd backend
pytest tests/cameras/ -v
```

### Run Specific Test

```bash
# Test frame buffer stale frame dropping
pytest tests/cameras/test_frame_buffer.py::test_frame_buffer_stale_frame_dropping -v

# Test connection manager reconnection
pytest tests/cameras/test_camera_manager.py::test_camera_reconnect_behavior -v

# Test RTSP timeout handling
pytest tests/cameras/test_rtsp_camera.py::test_rtsp_camera_connect_timeout -v
```

### Coverage Report

```bash
pytest tests/cameras/ --cov=app.cameras --cov-report=html
```

## 📊 Example: Multi-Camera Setup

```bash
# Create 3 cameras
for i in {1..3}; do
  curl -X POST http://localhost:8000/api/v1/cameras \
    -H "Content-Type: application/json" \
    -d "{
      \"name\": \"Camera $i\",
      \"camera_type\": \"rtsp\",
      \"stream_url\": \"rtsp://192.168.1.$((100+i))/stream\",
      \"location\": \"Building A, Floor $((i/2))\",
      \"is_active\": true
    }"
done

# Connect all cameras
for i in {1..3}; do
  curl -X POST http://localhost:8000/api/v1/cameras/$i/connect
done

# Get all camera health
for i in {1..3}; do
  echo "=== Camera $i ==="
  curl http://localhost:8000/api/v1/cameras/$i/health
  echo ""
done

# List all connected
curl http://localhost:8000/api/v1/cameras/
```

## 🔧 Configuration

### Camera Connection Parameters

```python
CameraConfig(
    # Basic
    camera_id=1,
    name="Front Door",
    camera_type=CameraType.RTSP,
    stream_url="rtsp://192.168.1.100:554/stream",
    
    # Timeouts
    connect_timeout_seconds=10.0,    # Connection timeout
    read_timeout_seconds=30.0,       # Read timeout
    
    # Buffering
    buffer_size=10,                  # Max frames in buffer
    frame_ttl_seconds=5,             # Auto-expiration
    
    # Performance
    expected_fps=25.0,               # Expected source FPS
    
    # Resilience
    retry_on_error=True,             # Auto-reconnect
    retry_interval_seconds=5,        # Initial retry delay (exponential backoff)
    max_retries=0,                   # 0 = infinite
)
```

## 🚨 Error Handling

### Connection Fails

```json
{
  "status": "error",
  "detail": "Failed to connect to camera: Connection timeout after 10s"
}
```

→ Camera state: OFFLINE  
→ Will retry according to retry_interval_seconds with exponential backoff

### Stream Errors

If frames fail to read:
1. State: ONLINE → DEGRADED
2. Continue attempting to capture
3. If recovers: DEGRADED → ONLINE

### Max Retries Exceeded

If max_retries > 0 and exceeded:
1. Stop reconnection attempts
2. Remain in OFFLINE state
3. Manual reconnection required: `POST /cameras/{id}/connect`

## 🐛 Troubleshooting

### Camera Won't Connect

```bash
# Check camera credentials and URL
curl -v rtsp://192.168.1.100:554/stream

# Check camera is online
ping 192.168.1.100

# Check firewall allows port 554
nc -zv 192.168.1.100 554
```

### Frames Not Capturing

```bash
# Check health status
curl http://localhost:8000/api/v1/cameras/1/health

# Look for:
# - "state": "online" (not degraded/offline)
# - "connected": true
# - "frames_captured" > 0
# - "capture_fps" close to expected
```

### High Frame Drop Rate

- Network congestion: Check bandwidth
- Camera overload: Reduce resolution/FPS on camera
- Slow consumer: Speed up AI processing

## 📈 Performance Expectations

**Typical Latency Profile** (25 FPS camera):
- Camera frame rate: 40ms per frame
- Capture + encode: ~30ms
- Buffer store: ~1ms
- Total latency: ~30-50ms (< 2 frame times)

**Resource Usage**:
- Per-camera: ~50-100MB (buffer + encoding)
- 10 cameras: ~500-1000MB
- Threads: 1 per connected camera

## 🔄 Reconnection Behavior

Automatic reconnection with exponential backoff:
- 1st attempt: 5s delay
- 2nd attempt: 10s delay
- 3rd attempt: 20s delay
- 4th attempt: 40s delay
- Caps at 300s (5 minutes)

Example with max_retries=3:
```
Connection Lost (Attempt 0)
    ↓ (wait 5s)
Reconnect Attempt 1 (fails)
    ↓ (wait 10s)
Reconnect Attempt 2 (fails)
    ↓ (wait 20s)
Reconnect Attempt 3 (fails)
    ↓
Max retries exceeded → OFFLINE
```

## 📝 API Reference

### Endpoints

| Method | Endpoint | Purpose |
|--------|----------|---------|
| POST | `/api/v1/cameras/{id}/connect` | Start capture |
| POST | `/api/v1/cameras/{id}/disconnect` | Stop capture |
| GET | `/api/v1/cameras/{id}/health` | Health status |
| GET | `/api/v1/cameras/{id}/latest-frame` | Latest frame metadata |
| GET | `/api/v1/cameras/` | List connected cameras |

### Camera CRUD (Phase 1, still available)

| Method | Endpoint | Purpose |
|--------|----------|---------|
| POST | `/api/v1/cameras/` | Create camera config |
| GET | `/api/v1/cameras/{id}` | Get camera config |
| GET | `/api/v1/cameras/` | List all cameras |
| PUT | `/api/v1/cameras/{id}` | Update camera config |
| DELETE | `/api/v1/cameras/{id}` | Delete camera config |

## 🎓 Next Steps

1. **Run the tests**: `pytest tests/cameras/ -v`
2. **Connect real RTSP cameras**: Get RTSP URLs from your cameras
3. **Monitor health**: Set up health check polling
4. **Phase 3**: AI inference (person detection with YOLO)

---

**Phase 2 is complete and production-ready.**

Real-time camera capture with bounded buffers ✓
