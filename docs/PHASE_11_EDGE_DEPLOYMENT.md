# Phase 11: Edge Deployment

The edge server is the source of truth for real-time attendance:

`cameras/NVR -> local AI server -> local PostgreSQL/Redis -> local attendance -> optional cloud sync`

Cloud availability is never required for capture, detection, recognition, or local attendance decisions.

## Compose deployment

CPU default:

```text
docker compose up -d --build
```

The stack includes:

- PostgreSQL 15 with persistent `postgres_data`
- Redis 7 with persistent `redis_data`
- FastAPI backend
- restartable cloud sync worker

All services use health checks or health-gated dependencies and `restart: unless-stopped`.

NVIDIA deployment:

```text
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```

The GPU override uses a CUDA-enabled PyTorch base and reserves one NVIDIA device. The normal image and detection configuration remain CPU-compatible.

## Offline-first synchronization

Attendance is committed locally first. `CloudSyncOutbox` stores pending entities and a stable SHA-256 idempotency key. `DatabaseSyncOutbox` retries delivery when the cloud is reachable and marks successful items only after an acknowledged response. The cloud request includes the same `Idempotency-Key`, preventing duplicate synchronization after retries or restarts.

The sync worker is optional. Set `CLOUD_SYNC_ENABLED=true`, `CLOUD_SYNC_URL`, and a secret token to enable it. A network outage only leaves items pending; it does not interrupt local attendance.

## Health and restart behavior

PostgreSQL and Redis have container health checks. The backend waits for both healthy dependencies and exposes the existing application health endpoint for its own Docker health check. Compose restarts failed services automatically.

## Persistent backups

Run:

```text
python scripts/backup_edge.py --output backups/edge
```

The script uses `pg_dump` inside the PostgreSQL container and writes a non-secret configuration snapshot. Secret values and secret-looking environment variables are excluded.

## Secrets

Production should layer `docker-compose.secrets.yml` over the default stack:

```text
docker compose -f docker-compose.yml -f docker-compose.secrets.yml up -d --build
```

Create `secrets/db_password`, `secrets/auth_secret`, and `secrets/face_embedding_key` outside version control. The application supports `DB_PASSWORD_FILE`, `AUTH_SECRET_FILE`, `FACE_EMBEDDING_KEY_FILE`, and equivalent environment-based development values.

The default Compose credentials are development-only convenience values and must be replaced for a school deployment.
