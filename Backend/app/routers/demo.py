from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.scholarship import Scholarship
from app.schemas.document import DynamicScholarshipDocumentsResponse
from app.services.certificate_knowledge import CertificateType
from app.services.demo_service import get_demo_student, serialize_demo_student
from app.services.document_service import (
    DocumentService,
    MAX_UPLOAD_BYTES,
    UnsupportedMediaTypeError,
    UploadTooLargeError,
)
from app.services.ocr_service import InvalidDocumentError, OCRUnavailableError
from app.services.rule_engine import evaluate_eligibility
from app.services.best_bets_service import compute_best_bets
from app.services.ranking_service import sort_matches
from app.utils.document_standards import parse_scholarship_required_documents
from app.utils.dedupe import dedupe_by_scholarship_id

router = APIRouter(prefix="/api/demo", tags=["demo"])


class DemoProfileRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    full_name: str = Field(default="Demo Student", min_length=1, max_length=120)
    education_level: str | None = Field(default=None, max_length=80)
    course: str | None = Field(default=None, max_length=120)
    study_year: str | None = Field(default=None, max_length=80)
    college_name: str | None = Field(default=None, max_length=160)
    state: str | None = Field(default=None, max_length=80)
    domicile_state: str | None = Field(default=None, max_length=80)
    study_state: str | None = Field(default=None, max_length=80)
    category: str | None = Field(default=None, max_length=40)
    gender: str | None = Field(default=None, max_length=40)
    academic_score: float | None = None
    score_type: str | None = Field(default=None, max_length=40)
    annual_family_income: float | None = None
    disability_percentage: float | None = Field(default=None, ge=0, le=100)
    has_valid_disability_certificate: bool | None = None
    has_udid: bool | None = None
    is_orphan: bool | None = None
    parent_death_due_to_covid: bool | None = None
    parent_martyred_armed_forces: bool | None = None
    is_dependent_of_rpf_rpsf: bool | None = None
    parent_service_category: str | None = Field(default=None, max_length=80)
    previous_year_passed: bool | None = None
    receives_other_scholarship: bool | None = None
    has_disability_certificate: bool | None = None
    has_income_certificate: bool | None = None


def _recommendations(db: Session, student=None) -> list[dict]:
    student = student or get_demo_student()
    scholarships = (
        db.query(Scholarship)
        .filter(
            Scholarship.scholarship_name != "Untitled Scholarship",
            (Scholarship.is_active.is_(True) | (Scholarship.active_status == "unknown")),
        )
        .all()
    )
    results = []
    for scholarship in scholarships:
        result = evaluate_eligibility(student, scholarship)
        results.append(
            {
                "scholarship_id": scholarship.id,
                "scholarship_name": scholarship.scholarship_name,
                "state": scholarship.state,
                "scholarship_type": scholarship.scholarship_type,
                "deadline": scholarship.deadline,
                "official_link": scholarship.official_link,
                "match_status": result["match_status"],
                "match_score": result["match_score"],
                "doc_status": "not_started",
                "passed_rules": result["passed_rules"],
                "failed_rules": result["failed_rules"],
                "unknown_rules": result["unknown_rules"],
                "warnings": result["warnings"],
            }
        )
    return dedupe_by_scholarship_id(sort_matches(results))


@router.get("/session")
def demo_session() -> dict:
    return {"demo_mode": True, "student_id": get_demo_student().id, "student": serialize_demo_student()}


@router.api_route("/recommendations", methods=["GET", "POST"])
def demo_recommendations(
    payload: DemoProfileRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> dict:
    student = get_demo_student(payload.model_dump(exclude_none=True) if payload else None)
    return {
        "demo_mode": True,
        "student": serialize_demo_student(vars(student)),
        "recommendations": _recommendations(db, student)[:10],
        "best_bets": compute_best_bets(student, db),
    }


@router.api_route("/scholarships/{scholarship_id}/eligibility", methods=["GET", "POST"])
def demo_eligibility(
    scholarship_id: str,
    payload: DemoProfileRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> dict:
    scholarship = db.query(Scholarship).filter(Scholarship.id == scholarship_id).first()
    if scholarship is None:
        raise HTTPException(status_code=404, detail="Scholarship not found")
    student = get_demo_student(payload.model_dump(exclude_none=True) if payload else None)
    result = evaluate_eligibility(student, scholarship)
    return {
        "demo_mode": True,
        "student_id": student.id,
        "scholarship_id": scholarship.id,
        "scholarship_name": scholarship.scholarship_name,
        **result,
    }


@router.get(
    "/scholarships/{scholarship_id}/documents",
    response_model=DynamicScholarshipDocumentsResponse,
)
def demo_documents(scholarship_id: str, db: Session = Depends(get_db)) -> DynamicScholarshipDocumentsResponse:
    scholarship = db.query(Scholarship).filter(Scholarship.id == scholarship_id).first()
    if scholarship is None:
        raise HTTPException(status_code=404, detail="Scholarship not found")
    requirements = parse_scholarship_required_documents(scholarship.required_documents)
    documents = [
        {
            **requirement,
            "status": "missing",
            "matched_document_id": None,
            "matched_document_filename": None,
            "verification_status": "missing",
            "notes": None,
            "updated_at": None,
        }
        for requirement in requirements
    ]
    return DynamicScholarshipDocumentsResponse(
        student_id=get_demo_student().id,
        scholarship_id=scholarship.id,
        scholarship_name=scholarship.scholarship_name,
        required_count=len(documents),
        available_count=0,
        missing_count=len(documents),
        documents=documents,
        official_required_documents_text=scholarship.required_documents,
    )


def get_demo_document_service() -> DocumentService:
    return DocumentService()


@router.post("/documents/scan")
async def demo_scan_document(
    certificate_type: CertificateType = Form(...),
    file: UploadFile = File(...),
    service: DocumentService = Depends(get_demo_document_service),
) -> dict:
    file_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
    await file.close()
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds the 10 MB upload limit.")

    # A guest upload exists only inside this request and is never linked to a
    # StudentProfile, Document row, Supabase bucket, or another account.
    with tempfile.TemporaryDirectory(prefix="schobot-demo-") as directory:
        temporary_path = Path(directory) / Path(file.filename or "guest-document").name
        temporary_path.write_bytes(file_bytes)
        try:
            result = service.scan_document(
                certificate_type=certificate_type,
                filename=temporary_path.name,
                content_type=file.content_type or "",
                file_bytes=temporary_path.read_bytes(),
            )
        except UploadTooLargeError as error:
            raise HTTPException(status_code=413, detail=str(error)) from error
        except UnsupportedMediaTypeError as error:
            raise HTTPException(status_code=415, detail=str(error)) from error
        except InvalidDocumentError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except OCRUnavailableError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
    result["demo_mode"] = True
    result["temporary_storage"] = True
    result["saved_to_vault"] = False
    return result
