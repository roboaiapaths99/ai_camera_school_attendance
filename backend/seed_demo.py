"""
Seed script to populate development database with test data.
Usage:
    python backend/seed_demo.py
"""
import asyncio
import sys
import os
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent))

from app.database import initialize_database
from app.config import Settings
from app.models.models import (
    School, Campus, Building, Classroom, Class, Student, Enrollment,
    Camera, CameraStream, CameraHealthEvent, AttendanceRecord
)
from sqlalchemy import select
from datetime import datetime, timedelta


async def seed_database():
    """Populate database with demo data."""
    from app.config import Settings
    
    # Initialize database
    settings = Settings()
    db_manager = initialize_database(settings)
    await db_manager.initialize()
    
    async with db_manager.async_session_maker() as session:
        # Create school hierarchy
        school = School(name="Roosevelt High School")
        session.add(school)
        await session.flush()
        
        campus = Campus(school_id=school.id, name="Main Campus")
        session.add(campus)
        await session.flush()
        
        building_a = Building(campus_id=campus.id, name="Building A")
        building_b = Building(campus_id=campus.id, name="Building B")
        session.add(building_a)
        session.add(building_b)
        await session.flush()
        
        # Create classrooms
        classrooms = []
        for i in range(1, 7):
            classroom = Classroom(
                building_id=building_a.id if i <= 3 else building_b.id,
                name=f"Room {i:02d}",
                capacity=30
            )
            session.add(classroom)
            classrooms.append(classroom)
        await session.flush()
        
        # Create classes
        classes = []
        class_data = [
            ("AP Computer Science", "A"),
            ("AP Computer Science", "B"),
            ("Biology 101", "A"),
            ("US History", "A"),
            ("Spanish 2", "A"),
        ]
        for i, (name, section) in enumerate(class_data):
            cls = Class(
                name=name,
                section=section,
                classroom_id=classrooms[i % len(classrooms)].id,
            )
            session.add(cls)
            classes.append(cls)
        await session.flush()
        
        # Create students
        students = []
        first_names = ["Alice", "Bob", "Charlie", "Diana", "Ethan", "Fiona", "George", "Hannah"]
        last_names = ["Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller", "Davis"]
        for i, (first, last) in enumerate(zip(first_names, last_names)):
            student = Student(
                student_number=f"STU{1001+i:04d}",
                first_name=first,
                last_name=last,
            )
            session.add(student)
            students.append(student)
        await session.flush()
        
        # Create enrollments
        for student in students:
            # Each student in 2-3 classes
            for cls in classes[:2]:
                enrollment = Enrollment(
                    student_id=student.id,
                    class_id=cls.id
                )
                session.add(enrollment)
        await session.flush()
        
        # Create cameras
        cameras = []
        camera_data = [
            ("Room 01 Front", "rtsp://demo.example.com/stream/room01", True),
            ("Room 02 Front", "rtsp://demo.example.com/stream/room02", True),
            ("Room 03 Front", "rtsp://demo.example.com/stream/room03", False),
            ("Hallway A", "rtsp://demo.example.com/stream/hallway_a", True),
            ("Cafeteria", "rtsp://demo.example.com/stream/cafeteria", False),
        ]
        for name, stream_url, is_active in camera_data:
            from app.models.models import CameraType, CameraStatus
            camera = Camera(
                name=name,
                stream_url=stream_url,
                camera_type=CameraType.RTSP,
                status=CameraStatus.ACTIVE if is_active else CameraStatus.INACTIVE,
                is_active=is_active,
                classroom_id=classrooms[0].id if "Room" in name else None,
            )
            session.add(camera)
            cameras.append(camera)
        await session.flush()
        
        # Create camera streams
        for camera in cameras:
            stream = CameraStream(
                camera_id=camera.id,
                name="Main Stream",
                stream_url=camera.stream_url,
                is_main=True,
            )
            session.add(stream)
        await session.flush()
        
        # Create camera health events
        for camera in cameras:
            health = CameraHealthEvent(
                camera_id=camera.id,
                status="healthy" if camera.is_active else "offline",
                message="Initial health check",
                observed_at=datetime.utcnow(),
            )
            session.add(health)
        await session.flush()
        
        # Create attendance records for today
        today = datetime.utcnow().date()
        for student in students:
            for cls in [e.class_id for e in session.query(Enrollment).filter(Enrollment.student_id == student.id).all()]:
                # Random attendance state
                state = ["PRESENT", "ABSENT", "LATE"][hash(f"{student.id}{cls}") % 3]
                record = AttendanceRecord(
                    student_id=student.id,
                    class_id=cls,
                    recorded_at=datetime.combine(today, datetime.min.time()) + timedelta(hours=hash(student.id) % 8),
                    state=state,
                    confidence=0.95,
                )
                session.add(record)
        
        await session.commit()
        
        print("✓ Database seeded successfully!")
        print(f"  - Created school: {school.name}")
        print(f"  - Created {len(students)} students")
        print(f"  - Created {len(classes)} classes")
        print(f"  - Created {len(cameras)} cameras")
        print(f"  - Created {len(classrooms)} classrooms")
        print(f"  - Seeded attendance records for {today}")


async def main():
    """Main entry point."""
    try:
        await seed_database()
    except Exception as e:
        print(f"✗ Error seeding database: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
