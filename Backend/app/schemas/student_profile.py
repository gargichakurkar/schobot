from __future__ import annotations

from typing import Optional
from typing_extensions import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StudentProfileBase(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=255)
    email: str | None = None
    education_level: str | None = None
    course: str | None = None
    study_year: str | None = None
    college_name: str | None = None
    academic_score: float | None = None
    score_type: str | None = None
    domicile_state: str | None = None
    study_state: str | None = None
    category: str | None = None
    gender: str | None = None
    # Disability-related information
    disability_percentage: float | None = Field(default=None, ge=0, le=100)
    has_valid_disability_certificate: bool | None = None
    has_udid: bool | None = None

    # Swanath-related information
    is_orphan: bool | None = None
    parent_death_due_to_covid: bool | None = None
    parent_martyred_armed_forces: bool | None = None

    # Railway scholarship information
    is_dependent_of_rpf_rpsf: bool | None = None
    parent_service_category: str | None = None

    # Academic and other scholarship conditions
    previous_year_passed: bool | None = None
    receives_other_scholarship: bool | None = None
    has_disability_certificate: bool | None = None
    annual_family_income: float | None = None
    has_income_certificate: bool | None = None
    profile_completed: bool = False


class StudentProfileCreate(StudentProfileBase):
    password: str = Field(..., min_length=10, max_length=128)


class StudentLoginRequest(BaseModel):
    identifier: Optional[str] = Field(default=None, max_length=255)
    email: Optional[str] = Field(default=None, max_length=255)
    student_id: Optional[str] = Field(default=None, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_identifier(self) -> Self:
        clean_id = (self.identifier or self.email or self.student_id or "").strip()
        if not clean_id:
            raise ValueError("Email address, student ID, or identifier is required.")
        self.identifier = clean_id
        return self


class RequestOTPRequest(BaseModel):
    identifier: str = Field(..., min_length=1, max_length=255)


class VerifyOTPSetPasswordRequest(BaseModel):
    identifier: str = Field(..., min_length=1, max_length=255)
    otp: str = Field(..., min_length=6, max_length=6)
    new_password: str = Field(..., min_length=10, max_length=128)


class StudentProfileUpdate(BaseModel):
    full_name: str | None = None
    email: str | None = None
    education_level: str | None = None
    course: str | None = None
    study_year: str | None = None
    college_name: str | None = None
    academic_score: float | None = None
    score_type: str | None = None
    domicile_state: str | None = None
    study_state: str | None = None
    category: str | None = None
    gender: str | None = None
    disability_percentage: float | None = Field(default=None, ge=0, le=100)
    has_valid_disability_certificate: bool | None = None
    has_udid: bool | None = None
    is_orphan: bool | None = None
    parent_death_due_to_covid: bool | None = None
    parent_martyred_armed_forces: bool | None = None
    is_dependent_of_rpf_rpsf: bool | None = None
    parent_service_category: str | None = None
    previous_year_passed: bool | None = None
    receives_other_scholarship: bool | None = None
    has_disability_certificate: bool | None = None
    annual_family_income: float | None = None
    has_income_certificate: bool | None = None
    profile_completed: bool | None = None


class StudentProfileResponse(StudentProfileBase):
    id: str
    access_token: str | None = None
    model_config = ConfigDict(from_attributes=True)
