# Edge deployment and production readiness

The edge backend owns active camera connections and attendance runs. Run one backend process per edge PC. Manual attendance and local camera previews work with MongoDB and without Redis or cloud synchronization.

## 1. Bring up and audit the dashboard

Use a staging database and synthetic data. Set an administrator username and a managed password before starting the backend. Teachers sign in on the same page and receive a class-scoped workspace after sign-in. Changing a teacher's password or deactivating the account invalidates its existing sessions.

On Windows, run these commands from the repository root after installing the backend requirements into a virtual environment. Use the secret files supplied to your local service account.

```powershell
$env:AUTH_USERNAME = 'school-admin'
$env:AUTH_PASSWORD_FILE = 'C:\protected\school-attendance\admin-password'
$env:DB_NAME = 'attendance_staging'
Set-Location backend
..\.venv312\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/dashboard/`. The application requires explicit credentials, including for development administrator sign-in. Set `AUTH_SECRET_FILE` to retain sessions across restarts. Configure the Windows edge machine's time zone to match the school.

Use the Overview, Students, Classes, Live Cameras, and Teachers pages. Verify both roles, class assignment isolation, register dates, CSV contents, student transfer, and the delete and restore paths. Exercise failure states and retries against the staging data.

The Windows staging audit exercised sign-in and sign-out, role-scoped registers, class creation, enrollment and transfer, student management without a photo, delete and restore, teacher assignment and account changes, mark saves and clearing, and both CSV exports. A synthetic camera exercised ONVIF profile selection, MJPEG preview, stream interruption and automatic recovery. A deterministic recognition fixture exercised portrait upload and consent and the automatic attendance controls.

## 2. Prepare the MongoDB deployment

Production requires an authenticated replica set or sharded cluster with verified TLS. Before upgrading an existing standalone database, take a backup and restore it to staging. Check for duplicate primary keys, student numbers, teacher usernames, enrollments, and attendance records before migration. Startup creates the mapped indexes and fails if existing documents conflict with a unique index. Resolve duplicates with the school's data owner before deploying.

The app uses transactions for operations such as roster changes, attendance saves with audit entries, and student deletion. Standalone MongoDB remains available for development and lacks multi-document rollback. The local Windows service checked during this audit was standalone. The replica-set integration suite ran against MongoDB 8.2 in a separate test instance.

To run the integration tests, point `MONGO_INTEGRATION_URI` to a disposable replica set, then run the following from `backend`. The tests create and drop uniquely named databases and require permission to do so.

```powershell
..\.venv312\Scripts\python.exe -m pytest tests/test_mongo_integration.py
```

## 3. Configure secrets and dependencies

Set `ENVIRONMENT=production`. Provide the production instance with the following through the service environment or protected secret files.

| Setting | Required configuration |
| --- | --- |
| `DB_URI_FILE` | Authenticated MongoDB URI with verified TLS. Use a dedicated database account with permissions for app data, indexes, and transactions. |
| `DB_NAME` | Application database. |
| `AUTH_USERNAME` and `AUTH_PASSWORD_FILE` | Initial administrator identity and a managed password of at least 16 characters. |
| `AUTH_SECRET_FILE` | Random signing secret of at least 32 characters. |
| `FACE_EMBEDDING_KEY_FILE` | A Fernet key for existing and future face templates. Retain the original key when moving data. |
| `CAMERA_CREDENTIAL_KEY_FILE` | A separate Fernet key. Startup encrypts legacy MongoDB camera and stream configuration when this key is configured. Retain the key for restores. |
| `REDIS_MODE` | Defaults to `disabled`. Use `optional` if a separate component uses Redis and can tolerate its absence. Use `required` if the deployment relies on Redis. Enabled production Redis requires `REDIS_TLS=true` and `REDIS_PASSWORD_FILE`. |

Keep database and camera endpoints private, and serve the dashboard through an HTTPS reverse proxy. Restrict the proxy to the school network and apply login rate limiting there. Store encryption keys separately from the archives they protect. Keep camera network access scoped to the intended camera VLAN.

The production Compose manifest uses a separately provisioned MongoDB deployment and HTTPS proxy. Run it by itself, with the files under `secrets/` provisioned from your secret manager and access restricted to the operator and backend container. The repository's base Compose file is for local development.

```powershell
docker compose -f docker-compose.secrets.yml config --quiet
docker compose -f docker-compose.secrets.yml up -d --build
```

Docker build, secret mounts, and container startup still need verification on a Docker-enabled host.

## 4. Test cameras at the school

Under **Live Cameras**, select the camera or recorder source. For ONVIF, enter its device-service URL, load its media profiles, choose a profile, and retrieve the stream URL. Test the stream before saving and connecting. Manual RTSP entry remains available for equipment that uses a different ONVIF service or advertises an unreachable hostname.

Test every school camera model and channel on the actual VLAN. Record codec, resolution, frame rate, frame age, reconnect time, and CPU or GPU load at the intended concurrent camera count. Unplug and restore a camera while the preview is open. Verify that stale frames disappear, recovery happens within the school's target, and unattended restart works under the Windows service account. Run webcam checks under the same account that will own the service.

## 5. Verify recovery and monitoring

Monitor `/health/live` for process liveness and `/health/ready` for readiness. The latter returns HTTP 503 when MongoDB or required Redis is unavailable. The dashboard reports dependency status and camera diagnostics. Capture structured application logs in the Windows service or container logging system, and test alerts for readiness failures, stalled streams, repeated reconnects, and disk capacity.

Install MongoDB Database Tools on the backup host. Use a protected `mongodump` YAML connection config and write to a protected backup directory. For a database-only logical archive, pause writers for the backup window. Use a managed snapshot or coordinated backup when the system must stay writable.

```powershell
python scripts/backup_edge.py --config C:\protected\mongodump.yml --database attendance_db --output C:\protected\attendance-backups
mongorestore --config C:\protected\restore-target.yml --gzip --archive="C:\protected\attendance-backups\attendance_example.archive.gz" --nsInclude="attendance_db.*" --nsFrom="attendance_db.*" --nsTo="attendance_restore.*" --stopOnError
```

Use an empty, isolated restore target. Compare counts and indexes, check attendance history, open camera configurations with the recovered encryption key, and record the restore time. A local drill with synthetic data restored and compared 26 collections, including indexes and encrypted camera configuration. Schedule a separate rehearsal with the school's backup destination, service account, and key recovery procedure.

## 6. Obtain the school's approval before biometric use

Manual registration and attendance work without a face photo. Production disables biometric enrollment and automatic face attendance by default. The school must approve the consent and opt-out process, retention and deletion periods for photos, templates, attendance data, backups and audit logs, and access to exports.

Liveness and presentation-attack testing remain open. Before considering `BIOMETRIC_ATTENDANCE_ENABLED=true`, validate liveness on the school's equipment and measure false accepts and false rejects under representative conditions. Keep the teacher's manual register available throughout the pilot.

The production release remains gated on the school's equipment tests, deployment and monitoring rehearsal, and privacy approval.
