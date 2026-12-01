from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.student_profile import StudentProfile
from app.services.account_resolution import email_is_used_by_another, normalize_identifier


class ProfileRepository:
    def __init__(self, db: Session):
        self.db = db

    def create(self, profile_data: dict) -> StudentProfile:
        profile = StudentProfile(**profile_data)
        self.db.add(profile)
        self.db.commit()
        self.db.refresh(profile)
        return profile

    def get_by_id(self, profile_id: str) -> StudentProfile | None:
        return self.db.query(StudentProfile).filter(StudentProfile.id == profile_id).first()

    def get_by_email(self, email: str) -> StudentProfile | None:
        clean = normalize_identifier(email)
        if not clean:
            return None
        return self.db.query(StudentProfile).filter(
            func.lower(func.trim(StudentProfile.email)) == clean,
        ).order_by(StudentProfile.created_at.asc(), StudentProfile.id.asc()).first()

    def email_is_used_by_another(self, email: str, student_id: str | None = None) -> bool:
        return email_is_used_by_another(
            self.db,
            email,
            exclude_student_id=student_id,
        )

    def update(self, profile: StudentProfile, updates: dict) -> StudentProfile:
        for key, value in updates.items():
            if value is not None:
                setattr(profile, key, value)
        self.db.commit()
        self.db.refresh(profile)
        return profile
