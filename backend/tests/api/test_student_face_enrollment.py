import json
from io import BytesIO

import cv2
import numpy as np
import pytest
from fastapi import HTTPException
from starlette.datastructures import Headers, UploadFile
from sqlalchemy import select

from app.api.v1 import student_faces_api
from app.models.models import Student, StudentFaceEmbedding


class TestCipher:
    def encrypt(self, embedding):
        return "encrypted-template"


def make_photo(contents=b"not persisted photo"):
    return UploadFile(
        filename="student.jpg",
        file=BytesIO(contents),
        headers=Headers({"content-type": "image/jpeg"}),
    )


@pytest.mark.asyncio
async def test_enrollment_persists_only_encrypted_template(async_db_session, monkeypatch):
    student = Student(student_number="PHOTO-1", first_name="Test", last_name="Student")
    async_db_session.add(student)
    await async_db_session.flush()
    monkeypatch.setattr(
        student_faces_api,
        "_extract_face_embedding",
        lambda image: (np.array([0.1, 0.2], dtype=np.float32), "test-model"),
    )
    monkeypatch.setattr(student_faces_api, "EmbeddingCipher", TestCipher)

    result = await student_faces_api.enroll_student_face(
        student.id,
        make_photo(cv2.imencode(".jpg", np.zeros((8, 8, 3), dtype=np.uint8))[1].tobytes()),
        True,
        async_db_session,
    )

    stored = (await async_db_session.execute(
        select(StudentFaceEmbedding).where(StudentFaceEmbedding.student_id == student.id)
    )).scalar_one()
    template = json.loads(stored.embedding)
    assert result["original_photo_stored"] is False
    assert template == {"dimensions": 2, "ciphertext": "encrypted-template"}
    assert "not persisted photo" not in stored.embedding


@pytest.mark.asyncio
async def test_face_enrollment_requires_permission(async_db_session):
    with pytest.raises(HTTPException) as error:
        await student_faces_api.enroll_student_face(
            1,
            make_photo(),
            False,
            async_db_session,
        )

    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_face_enrollment_rejects_unsupported_image_type(async_db_session):
    photo = UploadFile(
        filename="student.gif",
        file=BytesIO(b"gif"),
        headers=Headers({"content-type": "image/gif"}),
    )

    with pytest.raises(HTTPException) as error:
        await student_faces_api.enroll_student_face(
            1,
            photo,
            True,
            async_db_session,
        )

    assert error.value.status_code == 415
