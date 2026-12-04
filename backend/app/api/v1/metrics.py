"""
Metrics API endpoints.
"""
from datetime import date as date_type, datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_database
from app.models.schemas import CameraMetricsResponse, SystemMetricsResponse
from app.services.metrics_service import MetricsService
from app.core.exceptions import DatabaseError
from app.logging import get_logger
from app.auth import require_administrator

router = APIRouter(prefix="/metrics", tags=["metrics"], dependencies=[Depends(require_administrator)])
logger = get_logger(__name__)


async def get_db_session() -> AsyncSession:
    """Get database session."""
    database = get_database()
    async with database.async_session_maker() as session:
        yield session


@router.get("/system", response_model=SystemMetricsResponse)
async def get_system_metrics(
    db: AsyncSession = Depends(get_db_session)
):
    """Get system-wide metrics."""
    try:
        service = MetricsService(db)
        return await service.get_system_metrics()
    except DatabaseError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error getting system metrics: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/camera/{camera_id}", response_model=CameraMetricsResponse)
async def get_camera_metrics(
    camera_id: int,
    db: AsyncSession = Depends(get_db_session)
):
    """Get metrics for a specific camera."""
    try:
        service = MetricsService(db)
        metrics = await service.get_camera_metrics(camera_id)
        
        if not metrics:
            raise HTTPException(status_code=404, detail=f"Camera {camera_id} not found")
        
        return metrics
    except HTTPException:
        raise
    except DatabaseError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error getting camera metrics: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/time-range", response_model=dict)
async def get_metrics_for_time_range(
    camera_id: int | None = Query(None),
    hours_back: int = Query(1, ge=1, le=720),
    db: AsyncSession = Depends(get_db_session)
):
    """Get metrics for a specific time range."""
    try:
        service = MetricsService(db)
        return await service.get_metrics_for_time_range(
            camera_id=camera_id,
            hours_back=hours_back
        )
    except DatabaseError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error getting time range metrics: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/overview-summary", response_model=dict)
async def get_overview_summary(
    days: int = Query(7, ge=3, le=30),
    day: str | None = Query(None),
):
    """Aggregate live class registers, trend series, recent activity, and alerts."""
    db = get_database().mongo
    if db is None:
        raise HTTPException(status_code=503, detail="Database is unavailable")

    try:
        target_day = date_type.fromisoformat(day) if day else date_type.today()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid day format; expected YYYY-MM-DD") from exc
    day_start = datetime.combine(target_day, datetime.min.time())
    day_end = day_start + timedelta(days=1)

    classes = await db.classes.find({}, {"_id": 0}).sort("id", 1).to_list(length=200)
    enrollments = await db.enrollments.find({}, {"_id": 0}).to_list(length=5000)
    enrolled_by_class: dict[int, int] = {}
    for row in enrollments:
        cid = row.get("class_id")
        if cid is not None:
            enrolled_by_class[cid] = enrolled_by_class.get(cid, 0) + 1

    day_sessions = await db.attendance_sessions.find(
        {"starts_at": {"$gte": day_start, "$lt": day_end}}, {"_id": 0}
    ).to_list(length=500)
    session_ids_by_class: dict[int, list[str]] = {}
    for sess in day_sessions:
        session_ids_by_class.setdefault(sess["class_id"], []).append(sess["id"])

    all_day_sids = [s["id"] for s in day_sessions]
    day_records = (
        await db.attendance_records.find({"session_id": {"$in": all_day_sids}}, {"_id": 0}).to_list(length=5000)
        if all_day_sids
        else []
    )
    records_by_class: dict[int, list[dict]] = {}
    for rec in day_records:
        records_by_class.setdefault(rec["class_id"], []).append(rec)

    class_summaries = []
    total_present_today = 0
    total_marked_today = 0
    unmarked_classes = []
    for cls in classes:
        cid = cls["id"]
        enrolled = enrolled_by_class.get(cid, 0)
        recs = records_by_class.get(cid, [])
        marked = len(recs)
        present = sum(1 for r in recs if r.get("state") in ("PRESENT", "LATE"))
        total_present_today += present
        total_marked_today += marked
        if enrolled > 0 and marked == 0:
            unmarked_classes.append(cls["name"])
        status = (
            "Completed"
            if enrolled > 0 and marked >= enrolled
            else ("In progress" if marked > 0 else "Upcoming")
        )
        class_summaries.append({
            "id": cid,
            "name": cls["name"],
            "section": cls.get("section"),
            "enrolled": enrolled,
            "present": present,
            "marked": marked,
            "status": status,
        })

    # Trend series over last `days`
    trend_start = datetime.combine(target_day - timedelta(days=days - 1), datetime.min.time())
    range_sessions = await db.attendance_sessions.find(
        {"starts_at": {"$gte": trend_start, "$lt": day_end}}, {"_id": 0}
    ).to_list(length=2000)
    sess_day_map = {
        s["id"]: s["starts_at"].date().isoformat()
        for s in range_sessions
        if isinstance(s.get("starts_at"), datetime)
    }
    range_records = (
        await db.attendance_records.find(
            {"session_id": {"$in": list(sess_day_map.keys())}}, {"_id": 0}
        ).to_list(length=10000)
        if sess_day_map
        else []
    )
    day_totals: dict[str, list[int]] = {}
    for rec in range_records:
        d_str = sess_day_map.get(rec.get("session_id"))
        if not d_str:
            continue
        bucket = day_totals.setdefault(d_str, [0, 0])
        bucket[1] += 1
        if rec.get("state") in ("PRESENT", "LATE"):
            bucket[0] += 1

    trend = []
    for offset in range(days - 1, -1, -1):
        d = (target_day - timedelta(days=offset)).isoformat()
        pres, tot = day_totals.get(d, [0, 0])
        rate = round((pres / tot) * 100, 1) if tot > 0 else None
        trend.append({"date": d, "rate": rate, "present": pres, "marked": tot})

    # Recent activity from audit_logs
    audits = await db.audit_logs.find({}, {"_id": 0}).sort("id", -1).limit(6).to_list(length=6)
    recent_activity = []
    for log in audits:
        action = (log.get("action") or "update").capitalize()
        res_type = (log.get("resource_type") or "record").replace("_", " ")
        res_id = log.get("resource_id") or ""
        recent_activity.append({
            "title": f"{action} {res_type}".strip(),
            "detail": f"ID {res_id} · by {log.get('actor_id') or 'system'}",
        })

    # Alerts
    alerts = []
    enrolled_student_ids = await db.student_face_embeddings.distinct("student_id")
    pending_faces = await db.students.count_documents(
        {"is_active": True, "id": {"$nin": enrolled_student_ids}}
    )
    if pending_faces:
        alerts.append({"level": "warning", "title": f"{pending_faces} students pending face enrollment", "target": "students"})
    if unmarked_classes:
        alerts.append({"level": "info", "title": f"{len(unmarked_classes)} classes have no marks today", "target": "classes"})
    offline_cams = await db.cameras.count_documents({"status": {"$ne": "active"}})
    if offline_cams:
        alerts.append({"level": "warning", "title": f"{offline_cams} camera(s) currently inactive", "target": "cameras"})

    overall_rate = round((total_present_today / total_marked_today) * 100, 1) if total_marked_today > 0 else None

    return {
        "date": target_day.isoformat(),
        "overall_rate": overall_rate,
        "total_present": total_present_today,
        "total_marked": total_marked_today,
        "class_summaries": class_summaries,
        "trend": trend,
        "recent_activity": recent_activity,
        "alerts": alerts,
    }


@router.get("/student/{student_id}/attendance-summary", response_model=dict)
async def get_student_attendance_summary(student_id: int):
    """Return attendance stats and recent records for a single student."""
    db = get_database().mongo
    if db is None:
        raise HTTPException(status_code=503, detail="Database is unavailable")

    records = await db.attendance_records.find({"student_id": student_id}, {"_id": 0}).sort("id", -1).limit(30).to_list(length=30)
    classes = {c["id"]: c["name"] for c in await db.classes.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(length=200)}
    present = sum(1 for r in records if r.get("state") == "PRESENT")
    late = sum(1 for r in records if r.get("state") == "LATE")
    absent = sum(1 for r in records if r.get("state") == "ABSENT")
    total = len(records)
    rate = round(((present + late) / total) * 100, 1) if total > 0 else None
    recent = [
        {
            "class_name": classes.get(r.get("class_id"), f"Class #{r.get('class_id')}"),
            "state": r.get("state"),
            "source": r.get("source", "manual"),
            "recorded_at": r["recorded_at"].isoformat() if isinstance(r.get("recorded_at"), datetime) else None,
        }
        for r in records[:8]
    ]
    return {"total": total, "present": present, "late": late, "absent": absent, "rate": rate, "recent": recent}


@router.get("/recent-matches", response_model=dict)
async def get_recent_matches():
    """Return latest recognition or attendance events for the camera match feed."""
    db = get_database().mongo
    if db is None:
        raise HTTPException(status_code=503, detail="Database is unavailable")

    students = {s["id"]: f"{s.get('first_name', '')} {s.get('last_name', '')}".strip() for s in await db.students.find({}, {"_id": 0, "id": 1, "first_name": 1, "last_name": 1}).to_list(length=500)}
    classes = {c["id"]: c["name"] for c in await db.classes.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(length=200)}
    recs = await db.attendance_records.find({}, {"_id": 0}).sort("id", -1).limit(10).to_list(length=10)
    items = [
        {
            "student_name": students.get(r.get("student_id"), f"Student #{r.get('student_id')}"),
            "class_name": classes.get(r.get("class_id"), f"Class #{r.get('class_id')}"),
            "state": r.get("state"),
            "source": r.get("source", "manual"),
            "recorded_at": r["recorded_at"].isoformat() if isinstance(r.get("recorded_at"), datetime) else None,
        }
        for r in recs
    ]
    return {"items": items}
