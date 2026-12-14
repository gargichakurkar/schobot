from __future__ import annotations

from io import BytesIO

from PIL import Image

from app.core.database import get_db
from app.main import app
from app.models import Scholarship, StudentProfile
from app.routers.demo import get_demo_document_service
from app.services.ai_chat_service import AIChatService


def _db(client):
    return next(client.app.dependency_overrides[get_db]())


def _add_scholarship(client):
    db = _db(client)
    scholarship = Scholarship(
        scholarship_name="Demo Engineering Scholarship",
        provider="Demo Foundation",
        state="All India",
        category="All Categories",
        qualification_text="Undergraduate",
        eligible_level="Undergraduate",
        eligible_course="B.Tech",
        income_text="Up to 500000 per year",
        max_income=500000,
        minimum_marks_text="Minimum 60%",
        min_percentage=60,
        required_documents="Income Certificate, Academic Marksheet",
        active_status="open",
        is_active=True,
    )
    db.add(scholarship)
    db.commit()
    db.refresh(scholarship)
    return scholarship


def test_demo_session_is_public_and_non_persistent(isolated_client):
    response = isolated_client.get("/api/demo/session")
    assert response.status_code == 200
    assert response.json()["demo_mode"] is True
    assert response.json()["student_id"] == "demo-student"
    assert "email" not in response.json()["student"]
    assert _db(isolated_client).query(StudentProfile).count() == 0


def test_demo_recommendations_use_rule_engine_without_creating_student(isolated_client):
    _add_scholarship(isolated_client)
    response = isolated_client.get("/api/demo/recommendations")
    assert response.status_code == 200
    assert response.json()["demo_mode"] is True
    assert response.json()["recommendations"][0]["match_status"] in {"likely_eligible", "needs_verification"}
    assert _db(isolated_client).query(StudentProfile).count() == 0


def test_demo_recommendations_use_latest_profile_without_persisting(isolated_client):
    scholarship = _add_scholarship(isolated_client)
    response = isolated_client.post(
        "/api/demo/recommendations",
        json={
            "full_name": "Guest Learner",
            "academic_score": 45,
            "annual_family_income": 900000,
            "state": "Kerala",
        },
    )
    assert response.status_code == 200
    assert response.json()["student"]["full_name"] == "Guest Learner"
    assert response.json()["student"]["academic_score"] == 45
    assert response.json()["recommendations"][0]["scholarship_id"] == scholarship.id
    assert _db(isolated_client).query(StudentProfile).count() == 0


def test_demo_recommendations_accept_null_disability_percentage(isolated_client):
    response = isolated_client.post(
        "/api/demo/recommendations",
        json={"full_name": "Guest Learner", "disability_percentage": None},
    )

    assert response.status_code == 200
    assert response.json()["student"]["disability_percentage"] is None


def test_demo_recommendations_reject_empty_disability_percentage(isolated_client):
    response = isolated_client.post(
        "/api/demo/recommendations",
        json={"full_name": "Guest Learner", "disability_percentage": ""},
    )

    assert response.status_code == 422


def test_demo_recommendations_preserve_numeric_disability_percentage(isolated_client):
    response = isolated_client.post(
        "/api/demo/recommendations",
        json={"full_name": "Guest Learner", "disability_percentage": 40},
    )

    assert response.status_code == 200
    assert response.json()["student"]["disability_percentage"] == 40


def test_demo_recommendations_reject_invalid_disability_percentage(isolated_client):
    for value in ("not-a-number", -1, 101):
        response = isolated_client.post(
            "/api/demo/recommendations",
            json={"full_name": "Guest Learner", "disability_percentage": value},
        )

        assert response.status_code == 422


def test_demo_eligibility_and_documents_are_read_only(isolated_client):
    scholarship = _add_scholarship(isolated_client)
    eligibility = isolated_client.get(f"/api/demo/scholarships/{scholarship.id}/eligibility")
    documents = isolated_client.get(f"/api/demo/scholarships/{scholarship.id}/documents")
    assert eligibility.status_code == 200
    assert eligibility.json()["student_id"] == "demo-student"
    assert documents.status_code == 200
    assert documents.json()["missing_count"] == 2


def test_demo_chat_is_available_without_student_auth(isolated_client, monkeypatch):
    monkeypatch.setattr(
        AIChatService,
        "__init__",
        lambda self, db: setattr(self, "db", db),
    )
    monkeypatch.setattr(
        AIChatService,
        "answer",
        lambda self, question, student_id=None, student_profile=None, conversation_history=None: {
            "answer": "Demo answer",
            "sources": [],
        },
    )
    response = isolated_client.post(
        "/api/chat",
        json={"message": "What scholarships exist?", "demo_mode": True, "demo_profile": {"course": "B.Tech"}},
    )
    assert response.status_code == 200
    assert response.json()["answer"] == "Demo answer"


def test_demo_scan_uses_temporary_storage_and_no_account(monkeypatch, isolated_client):
    class StubDocumentService:
        def scan_document(self, **kwargs):
            return {"status": "needs_manual_review", "fields": {}}

    app.dependency_overrides[get_demo_document_service] = lambda: StubDocumentService()
    try:
        response = isolated_client.post(
            "/api/demo/documents/scan",
            data={"certificate_type": "income_certificate"},
            files={"file": ("income.pdf", b"demo upload", "application/pdf")},
        )
    finally:
        app.dependency_overrides.pop(get_demo_document_service, None)

    assert response.status_code == 200
    assert response.json()["demo_mode"] is True
    assert response.json()["temporary_storage"] is True
    assert response.json()["saved_to_vault"] is False
    assert _db(isolated_client).query(StudentProfile).count() == 0


def test_demo_scan_rejects_unreadable_image_without_http_500(isolated_client):
    response = isolated_client.post(
        "/api/demo/documents/scan",
        data={"certificate_type": "income_certificate"},
        files={"file": ("blank.png", b"not-an-image", "image/png")},
    )

    assert response.status_code == 422
    assert "image" in response.json()["detail"].lower() or "format" in response.json()["detail"].lower()


def test_demo_scan_accepts_temporary_png_upload(monkeypatch, isolated_client):
    class StubDocumentService:
        def scan_document(self, **kwargs):
            assert kwargs["content_type"] == "image/png"
            return {"status": "needs_manual_review", "fields": {}}

    app.dependency_overrides[get_demo_document_service] = lambda: StubDocumentService()
    image = Image.new("RGB", (20, 20), color="white")
    image_bytes = BytesIO()
    image.save(image_bytes, format="PNG")
    try:
        response = isolated_client.post(
            "/api/demo/documents/scan",
            data={"certificate_type": "income_certificate"},
            files={"file": ("certificate.png", image_bytes.getvalue(), "image/png")},
        )
    finally:
        app.dependency_overrides.pop(get_demo_document_service, None)

    assert response.status_code == 200
    assert response.json()["temporary_storage"] is True
    assert response.json()["saved_to_vault"] is False
