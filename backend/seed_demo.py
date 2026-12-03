"""
Seed script to populate development MongoDB database with Indian school demo data.
Usage:
    python backend/seed_demo.py
"""
from __future__ import annotations

import datetime
import json
import os
import urllib.error
import urllib.request

API_BASE = os.getenv("API_BASE", "http://127.0.0.1:8001/api/v1")
USERNAME = os.getenv("AUTH_USERNAME", "admin")
PASSWORD = os.getenv("AUTH_PASSWORD", "admin123")


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(f"{API_BASE}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    token = api("/auth/token", "POST", {"username": USERNAME, "password": PASSWORD})["access_token"]

    existing_classes = {(c["name"], c.get("section") or ""): c["id"] for c in api("/classes?limit=100", token=token)["items"]}
    demo_classes = [("Class 10", "A"), ("Class 10", "B"), ("Class 11", "Science"), ("Class 12", "Commerce")]
    class_ids: dict[tuple[str, str], int] = {}
    for name, section in demo_classes:
        if (name, section) in existing_classes:
            class_ids[(name, section)] = existing_classes[(name, section)]
        else:
            created = api("/classes", "POST", {"name": name, "section": section}, token=token)
            class_ids[(name, section)] = created["id"]

    existing_students = {s["student_number"]: s["id"] for s in api("/students?limit=100", token=token)["items"]}
    indian_students = [
        ("IND-101", "Aanya", "Sharma", ("Class 10", "A")),
        ("IND-102", "Vihaan", "Patel", ("Class 10", "A")),
        ("IND-103", "Ishaan", "Verma", ("Class 10", "A")),
        ("IND-104", "Diya", "Nair", ("Class 10", "B")),
        ("IND-105", "Arjun", "Kulkarni", ("Class 10", "B")),
        ("IND-106", "Meera", "Iyer", ("Class 11", "Science")),
        ("IND-107", "Kabir", "Malhotra", ("Class 11", "Science")),
        ("IND-108", "Ananya", "Reddy", ("Class 11", "Science")),
        ("IND-109", "Rohan", "Deshmukh", ("Class 12", "Commerce")),
        ("IND-110", "Kavya", "Menon", ("Class 12", "Commerce")),
    ]
    student_assignments: list[tuple[int, int]] = []
    for num, first, last, cls_key in indian_students:
        sid = existing_students.get(num) or api(
            "/students", "POST", {"student_number": num, "first_name": first, "last_name": last}, token=token
        )["id"]
        student_assignments.append((sid, class_ids[cls_key]))

    for sid, cid in student_assignments:
        try:
            api("/enrollments", "POST", {"class_id": cid, "student_id": sid}, token=token)
        except urllib.error.HTTPError:
            pass

    today_str = datetime.date.today().isoformat()
    states = ["PRESENT", "PRESENT", "LATE", "PRESENT", "ABSENT"]
    by_class: dict[int, dict[str, str]] = {}
    for idx, (sid, cid) in enumerate(student_assignments):
        by_class.setdefault(cid, {})[str(sid)] = states[idx % len(states)]
    for cid, marks in by_class.items():
        api(f"/classes/{cid}/attendance/{today_str}", "PUT", {"marks": marks}, token=token)

    existing_staff = {t["username"]: t["id"] for t in api("/staff", token=token)}
    teachers = [
        ("rajeshwari.iyer", "Rajeshwari Iyer", "Technula@2026!", [class_ids[("Class 10", "A")], class_ids[("Class 10", "B")]]),
        ("sandeep.kulkarni", "Sandeep Kulkarni", "Technula@2026!", [class_ids[("Class 11", "Science")], class_ids[("Class 12", "Commerce")]]),
    ]
    for username, display_name, password, cids in teachers:
        tid = existing_staff.get(username) or api(
            "/staff", "POST", {"username": username, "display_name": display_name, "password": password}, token=token
        )["id"]
        api(f"/staff/{tid}/classes", "PUT", {"class_ids": cids}, token=token)

    print("Seeded Indian demo data successfully.")


if __name__ == "__main__":
    main()
