from __future__ import annotations

from types import SimpleNamespace
from collections.abc import Mapping


DEMO_STUDENT_ID = "demo-student"


def get_demo_student(profile: Mapping | None = None) -> SimpleNamespace:
    """Build an isolated, non-persistent student from the guest payload."""
    defaults = {
        "id": DEMO_STUDENT_ID,
        "full_name": "Demo Student",
        "email": None,
        "education_level": "Undergraduate",
        "course": "B.Tech",
        "study_year": "2nd Year",
        "college_name": "Demo College",
        "academic_score": 85,
        "score_type": "Percentage",
        "domicile_state": "Maharashtra",
        "study_state": "Maharashtra",
        "category": "OBC",
        "gender": "Female",
        "disability_percentage": None,
        "has_valid_disability_certificate": None,
        "has_udid": None,
        "is_orphan": False,
        "parent_death_due_to_covid": False,
        "parent_martyred_armed_forces": False,
        "is_dependent_of_rpf_rpsf": False,
        "parent_service_category": None,
        "previous_year_passed": True,
        "receives_other_scholarship": False,
        "has_disability_certificate": False,
        "annual_family_income": 300000,
        "has_income_certificate": True,
        "profile_completed": True,
    }
    if isinstance(profile, Mapping):
        # A supplied guest profile is authoritative. Do not fill omitted
        # student facts with the legacy demo defaults, especially for chat.
        for key in (
            "education_level", "course", "study_year", "college_name",
            "domicile_state", "study_state", "category", "gender",
            "academic_score", "score_type", "annual_family_income",
            "disability_percentage", "has_valid_disability_certificate",
            "has_udid", "is_orphan", "parent_death_due_to_covid",
            "parent_martyred_armed_forces", "is_dependent_of_rpf_rpsf",
            "parent_service_category", "previous_year_passed",
            "receives_other_scholarship", "has_disability_certificate",
            "has_income_certificate",
        ):
            defaults[key] = None
        defaults["full_name"] = profile.get("full_name") or "Guest Student"
        aliases = {"state": "domicile_state"}
        for key, value in profile.items():
            target = aliases.get(key, key)
            if target in defaults and value is not None:
                defaults[target] = value
        if profile.get("state") and not profile.get("study_state"):
            defaults["study_state"] = profile["state"]
    for numeric_key in ("academic_score", "annual_family_income", "disability_percentage"):
        value = defaults.get(numeric_key)
        if isinstance(value, str):
            try:
                defaults[numeric_key] = float(value.replace(",", "").strip())
            except ValueError:
                defaults[numeric_key] = None
    defaults["id"] = DEMO_STUDENT_ID
    defaults["email"] = None
    return SimpleNamespace(**defaults)


def serialize_demo_student(profile: Mapping | None = None) -> dict:
    student = get_demo_student(profile)
    return {
        key: value
        for key, value in vars(student).items()
        if key not in {"email"}
    }
