# Phase 10: Admin and Teacher Dashboard

The dashboard is available at `/dashboard` and is served by FastAPI from the `frontend/` directory.

## Pages

The responsive SPA provides navigation for:

- Login
- Dashboard
- Live Cameras
- Camera Management
- Camera Health
- Students
- Student Enrollment
- Classes
- Attendance
- Attendance Session
- Reports
- Users
- Settings

The operational dashboard includes camera name, classroom, online state, source FPS, processing FPS, latency, dropped frames, recognition count, and active tracks. Status indicators are explicit: healthy, degraded, and offline.

## Low-latency viewing

The live camera view uses the existing latest-frame preview endpoint as a cache-busted JPEG snapshot fallback. It does not proxy or buffer an RTSP stream in the browser or create another queue. AI processing remains independent through the detection/tracking/recognition runtime APIs.

A production deployment with WebRTC signaling can replace the snapshot fallback without changing the dashboard telemetry contract. WebRTC should be used when continuous interactive video is required; the current fallback preserves freshness and avoids latency creep without requiring a media server in this phase.

## Authentication

The login screen accepts an API bearer token and stores it in browser local storage for the current dashboard session. The backend APIs enforce the configured role permissions. Production deployments should add a dedicated token exchange/SSO provider and use HTTPS.

## Frontend files

- `frontend/index.html`
- `frontend/app.css`
- `frontend/app.js`

The visual direction uses a restrained green/lime operations palette, Space Grotesk for display hierarchy, DM Sans for scanning, responsive grid layouts, compact telemetry cards, and no marketing landing page.
