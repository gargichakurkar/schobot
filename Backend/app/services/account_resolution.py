"""Deterministic resolution of student accounts for authentication identifiers."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.scholarship_match import ScholarshipMatch
from app.models.student_profile import StudentProfile
from app.models.student_scholarship_document import StudentScholarshipDocument


def normalize_identifier(identifier: str | None) -> str:
    """Normalize identifiers without conflating email and student-ID lookup."""
    return (identifier or "").strip().casefold()


def _count_for(model, student_id_column, profile_id):
    return (
        select(func.count(model.id))
        .where(student_id_column == profile_id)
        .correlate(StudentProfile)
        .scalar_subquery()
    )


def _candidate_query(db: Session, identifier: str):
    normalized = normalize_identifier(identifier)
    if not normalized:
        return None

    # Email and student ID are intentionally separate namespaces. An email
    # never falls through to a loose ID match, and an ID never matches email.
    if "@" in normalized:
        predicate = func.lower(func.trim(StudentProfile.email)) == normalized
    else:
        predicate = func.lower(StudentProfile.id) == normalized

    match_count = _count_for(ScholarshipMatch, ScholarshipMatch.student_id, StudentProfile.id)
    scholarship_document_count = _count_for(
        StudentScholarshipDocument,
        StudentScholarshipDocument.student_id,
        StudentProfile.id,
    )
    vault_document_count = _count_for(Document, Document.student_id, StudentProfile.id)

    return (
        db.query(StudentProfile)
        .filter(predicate)
        .order_by(
            # Activated/completed records are stronger canonical candidates,
            # followed by evidence of real linked account activity.
            StudentProfile.password_hash.isnot(None).desc(),
            StudentProfile.profile_completed.desc(),
            match_count.desc(),
            scholarship_document_count.desc(),
            vault_document_count.desc(),
            # Oldest account wins a complete tie; ID makes the result stable
            # even when timestamps have the same precision.
            StudentProfile.created_at.asc(),
            StudentProfile.id.asc(),
        )
    )


def list_student_accounts(db: Session, identifier: str | None) -> list[StudentProfile]:
    """List all rows matching an identifier for safe duplicate cleanup."""
    query = _candidate_query(db, identifier or "")
    return query.all() if query is not None else []


def resolve_student_account(
    db: Session,
    identifier: str | None,
    *,
    for_update: bool = False,
    prefer_pending_otp: bool = False,
) -> StudentProfile | None:
    """Return the same canonical account for a normalized email or student ID.

    ``for_update`` locks the selected PostgreSQL row during OTP mutation. The
    option is ignored by SQLite, which is appropriate for the test database.
    Existing duplicate records are never merged or deleted here.
    """
    query = _candidate_query(db, identifier or "")
    if query is None:
        return None
    if prefer_pending_otp:
        query = query.order_by(None).order_by(
            StudentProfile.otp_hash.isnot(None).desc(),
            StudentProfile.password_hash.isnot(None).desc(),
            StudentProfile.profile_completed.desc(),
            StudentProfile.created_at.asc(),
            StudentProfile.id.asc(),
        )
    if for_update:
        query = query.with_for_update()
    return query.first()


def email_is_used_by_another(
    db: Session,
    email: str | None,
    *,
    exclude_student_id: str | None = None,
) -> bool:
    normalized = normalize_identifier(email)
    if not normalized or "@" not in normalized:
        return False
    query = db.query(StudentProfile.id).filter(
        func.lower(func.trim(StudentProfile.email)) == normalized
    )
    if exclude_student_id:
        query = query.filter(StudentProfile.id != exclude_student_id)
    return query.first() is not None
