import {
  clearAuthToken,
  getAuthToken,
  isDemoMode,
  loadStudentProfile,
  normalizeCategory,
  normalizeEducationLevel,
  profileFromBackend,
  saveAuthToken,
  saveStudentId,
  saveStudentProfile,
} from "./data/profile.js";

export const apiBaseUrl = (import.meta.env?.VITE_API_URL || "http://localhost:8000").replace(/\/+$/, "");

async function request(path, options = {}, timeoutMs = 30000) {
  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), timeoutMs);
  const isFormData = typeof FormData !== "undefined" && options.body instanceof FormData;
  const token = getAuthToken();
  const authHeaders = token ? { Authorization: `Bearer ${token}` } : {};
  let response;
  try {
    response = await fetch(`${apiBaseUrl}${path}`, {
      ...options,
      signal: controller.signal,
      headers: {
        ...(options.body && !isFormData ? { "Content-Type": "application/json" } : {}),
        ...authHeaders,
        ...options.headers,
      },
    });
  } catch (error) {
    window.clearTimeout(timeoutId);
    if (controller.signal.aborted) {
      const timeoutSec = Math.round(timeoutMs / 1000);
      throw new Error(`Backend request to ${path} timed out after ${timeoutSec} seconds at ${apiBaseUrl}.`, { cause: error });
    }
    throw new Error(
      `Could not reach the backend at ${apiBaseUrl}. Check that it is running and allows this frontend origin (CORS).`,
      { cause: error },
    );
  }

  const contentType = (response.headers.get("content-type") || "").toLowerCase();
  const isJson = contentType.includes("application/json") || contentType.includes("+json");
  if (!response.ok) {
    let detail = "";
    try {
      if (isJson) {
        const body = await response.json();
        if (typeof body.detail === "string") {
          detail = body.detail;
        } else if (Array.isArray(body.detail)) {
          detail = body.detail
            .map((item) => `${item.loc?.join(".") || "Request"}: ${item.msg || "Invalid value"}`)
            .join("; ");
        }
      } else {
        detail = (await response.text())
          .replace(/<[^>]*>/g, " ")
          .replace(/\s+/g, " ")
          .trim()
          .slice(0, 300);
      }
    } catch (error) {
      if (!(error instanceof SyntaxError)) {
        console.warn("Could not read the Schobot server error response.", error);
      }
    }
    window.clearTimeout(timeoutId);

    if (response.status === 401) {
      clearAuthToken();
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("schobot-session-expired", { detail: { path } }));
        window.dispatchEvent(new Event("schobot-auth-changed"));
      }
      throw new Error(detail || "Your session has expired or authentication is required. Please log in to continue.");
    }

    throw new Error(`${detail || response.statusText || "The server returned an error"} for ${apiBaseUrl}${path} (HTTP ${response.status}).`);
  }

  if (!isJson) {
    window.clearTimeout(timeoutId);
    throw new Error(`Server returned an invalid response for ${apiBaseUrl}${path} (HTTP ${response.status}; expected JSON).`);
  }

  try {
    const data = await response.json();
    window.clearTimeout(timeoutId);
    return data;
  } catch (error) {
    window.clearTimeout(timeoutId);
    if (controller.signal.aborted) {
      const timeoutSec = Math.round(timeoutMs / 1000);
      throw new Error(`Backend request to ${path} timed out after ${timeoutSec} seconds at ${apiBaseUrl}.`, { cause: error });
    }
    throw new Error(`Server returned an invalid response for ${apiBaseUrl}${path} (HTTP ${response.status}; response was not valid JSON).`, { cause: error });
  }
}

function numericValue(value) {
  if (value == null || String(value).trim() === "") return null;
  const number = Number(String(value).replace(/[₹,\s]/g, ""));
  return Number.isFinite(number) ? number : null;
}

function booleanValue(val) {
  if (val === true || val === "true") return true;
  if (val === false || val === "false") return false;
  return null;
}

export function profilePayload(profile) {
  return {
    full_name: profile.full_name,
    email: profile.email || null,
    education_level: normalizeEducationLevel(profile.education_level) || null,
    course: profile.course || null,
    study_year: profile.study_year || null,
    college_name: profile.college_name || null,
    academic_score: numericValue(profile.academic_score),
    score_type: profile.score_type || null,
    domicile_state: profile.state || null,
    study_state: profile.state || null,
    category: normalizeCategory(profile.category) || null,
    gender: profile.gender || null,
    disability_percentage: numericValue(profile.disability_percentage),
    has_valid_disability_certificate: booleanValue(profile.has_valid_disability_certificate),
    has_udid: booleanValue(profile.has_udid),
    has_disability_certificate: booleanValue(profile.has_disability_certificate),
    is_orphan: booleanValue(profile.is_orphan),
    parent_death_due_to_covid: booleanValue(profile.parent_death_due_to_covid),
    parent_martyred_armed_forces: booleanValue(profile.parent_martyred_armed_forces),
    is_dependent_of_rpf_rpsf: booleanValue(profile.is_dependent_of_rpf_rpsf),
    parent_service_category: profile.parent_service_category || null,
    previous_year_passed: booleanValue(profile.previous_year_passed),
    receives_other_scholarship: booleanValue(profile.receives_other_scholarship),
    annual_family_income: numericValue(profile.annual_family_income),
    has_income_certificate: booleanValue(profile.has_income_certificate),
    password: profile.password || null,
    profile_completed: true,
  };
}

export async function loginStudent(credentials, maybePassword) {
  let identifier = "";
  let password = "";
  if (typeof credentials === "object" && credentials !== null) {
    identifier = (credentials.identifier || credentials.email || credentials.student_id || "").trim();
    password = (credentials.password || "").trim();
  } else {
    identifier = String(credentials || "").trim();
    password = String(maybePassword || "").trim();
  }

  if (!identifier) {
    throw new Error("Please enter your registered email address or Student ID.");
  }
  if (!password) {
    throw new Error("Please enter your account password.");
  }

  const data = await request("/api/auth/token", {
    method: "POST",
    body: JSON.stringify({ identifier, password }),
  });
  if (data?.access_token) {
    saveAuthToken(data.access_token);
  }
  if (data?.student_id) {
    saveStudentId(data.student_id);
  }
  if (data?.student) {
    const profile = profileFromBackend(data.student);
    saveStudentProfile(profile);
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("schobot-auth-changed"));
    window.dispatchEvent(new Event("schobot-profile-updated"));
  }
  return data;
}

export async function requestOTP(identifier) {
  const cleanId = (identifier || "").trim();
  if (!cleanId) {
    throw new Error("Please enter your registered email address or Student ID.");
  }
  return await request("/api/auth/request-otp", {
    method: "POST",
    body: JSON.stringify({ identifier: cleanId }),
  });
}

export async function verifyOTPAndSetPassword({ identifier, otp, newPassword }) {
  const cleanId = (identifier || "").trim();
  // Keep OTPs as strings so codes beginning with zero are never coerced.
  const cleanOtp = String(otp ?? "").trim();
  const cleanPassword = (newPassword || "").trim();

  if (!cleanId) throw new Error("Identifier is required.");
  if (!/^\d{6}$/.test(cleanOtp)) throw new Error("Verification code must be exactly 6 digits.");
  if (!cleanPassword || cleanPassword.length < 10) {
    throw new Error("New password must be at least 10 characters.");
  }

  const data = await request("/api/auth/verify-otp-set-password", {
    method: "POST",
    body: JSON.stringify({
      identifier: cleanId,
      otp: cleanOtp,
      new_password: cleanPassword,
    }),
  });
  if (data?.access_token) {
    saveAuthToken(data.access_token);
  }
  if (data?.student_id) {
    saveStudentId(data.student_id);
  }
  if (data?.student) {
    const profile = profileFromBackend(data.student);
    saveStudentProfile(profile);
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("schobot-auth-changed"));
    window.dispatchEvent(new Event("schobot-profile-updated"));
  }
  return data;
}

export async function getAuthStatus() {
  return await request("/api/auth/status");
}

export async function getDemoSession() {
  return await request("/api/demo/session");
}

export async function fetchAuthToken(studentId) {
  if (!studentId) return null;
  const data = await request("/api/auth/token", {
    method: "POST",
    body: JSON.stringify({ student_id: studentId }),
  });
  if (data?.access_token) {
    saveAuthToken(data.access_token);
    return data.access_token;
  }
  return null;
}

export async function createProfile(profile) {
  const data = await request("/api/profiles", {
    method: "POST",
    body: JSON.stringify(profilePayload(profile)),
  });
  if (data?.access_token) {
    saveAuthToken(data.access_token);
  }
  if (data?.id) {
    saveStudentId(data.id);
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("schobot-auth-changed"));
    window.dispatchEvent(new Event("schobot-profile-updated"));
  }
  return data;
}

export async function submitProfileAndGetRecommendations(profile) {
  const data = await request("/api/profile/submit-and-recommend", {
    method: "POST",
    body: JSON.stringify(profilePayload(profile)),
  });
  const token = data?.access_token || data?.student?.access_token;
  if (token) {
    saveAuthToken(token);
  }
  const studentId = data?.student?.id;
  if (studentId) {
    saveStudentId(studentId);
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("schobot-auth-changed"));
    window.dispatchEvent(new Event("schobot-profile-updated"));
  }
  return data;
}

export function getProfile(studentId) {
  if (isDemoMode()) {
    return Promise.resolve(loadStudentProfile());
  }
  return request(`/api/profiles/${encodeURIComponent(studentId)}`);
}

export function getHealth() {
  return request("/api/health");
}

export function scanCertificateDocument(certificateType, file, studentId = null, saveToVault = false) {
  const formData = new FormData();
  formData.append("certificate_type", certificateType);
  formData.append("file", file);
  if (studentId) {
    formData.append("student_id", studentId);
  }
  if (saveToVault) {
    formData.append("save_to_vault", "true");
  }
  return request(
    isDemoMode() && !saveToVault ? "/api/demo/documents/scan" : "/api/documents/scan",
    {
      method: "POST",
      body: formData,
    },
    120000,
  );
}

export function getStudentDocuments(studentId) {
  return request(`/api/student/documents?student_id=${encodeURIComponent(studentId)}`);
}

export function uploadStudentDocument(studentId, documentType, file, runOcr = true) {
  const formData = new FormData();
  formData.append("student_id", studentId);
  formData.append("document_type", documentType);
  formData.append("file", file);
  formData.append("run_ocr", runOcr ? "true" : "false");
  return request(
    "/api/student/documents/upload",
    {
      method: "POST",
      body: formData,
    },
    120000,
  );
}

export function deleteStudentDocument(documentId, studentId) {
  return request(
    `/api/student/documents/${encodeURIComponent(documentId)}?student_id=${encodeURIComponent(studentId)}`,
    {
      method: "DELETE",
    },
  );
}

export function matchScholarshipDocuments(studentId, scholarshipId) {
  return request(
    `/api/recommendations/${encodeURIComponent(studentId)}/scholarship/${encodeURIComponent(scholarshipId)}/documents/match`,
    {
      method: "POST",
    },
  );
}

export function updateProfile(studentId, profile) {
  return request(`/api/profiles/${encodeURIComponent(studentId)}`, {
    method: "PUT",
    body: JSON.stringify(profilePayload(profile)),
  });
}

export function getRecommendations(studentId, profile = null) {
  if (isDemoMode()) {
    return request("/api/demo/recommendations", {
      method: "POST",
      body: JSON.stringify(profilePayload(profile || loadStudentProfile())),
    });
  }
  return request(`/api/recommendations/${encodeURIComponent(studentId)}`);
}

export function updateScholarshipProgress(studentId, scholarshipId, progress) {
  return request(
    `/api/recommendations/${encodeURIComponent(studentId)}/scholarship/${encodeURIComponent(scholarshipId)}/progress`,
    {
      method: "PATCH",
      body: JSON.stringify(progress),
    },
  );
}

export function getScholarshipDocuments(studentId, scholarshipId) {
  if (isDemoMode()) {
    return request(`/api/demo/scholarships/${encodeURIComponent(scholarshipId)}/documents`);
  }
  return request(
    `/api/recommendations/${encodeURIComponent(studentId)}/scholarship/${encodeURIComponent(scholarshipId)}/documents`,
  );
}

export function updateScholarshipDocument(studentId, scholarshipId, documentName, document) {
  if (isDemoMode()) {
    return Promise.reject(new Error("Guest mode is read-only. Upload documents from the temporary OCR scanner instead."));
  }
  return request(
    `/api/recommendations/${encodeURIComponent(studentId)}/scholarship/${encodeURIComponent(scholarshipId)}/documents/${encodeURIComponent(documentName)}`,
    {
      method: "PATCH",
      body: JSON.stringify(document),
    },
  );
}

export function getScholarship(scholarshipId) {
  return request(`/api/scholarships/${encodeURIComponent(scholarshipId)}`);
}

export function getScholarshipEligibility(scholarshipId, studentId) {
  if (isDemoMode()) {
    return request(`/api/demo/scholarships/${encodeURIComponent(scholarshipId)}/eligibility`, {
      method: "POST",
      body: JSON.stringify(loadStudentProfile()),
    });
  }
  return request(
    `/api/scholarships/${encodeURIComponent(scholarshipId)}/eligibility/${encodeURIComponent(studentId)}`,
  );
}

export function getScholarships(filters = {}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value) query.set(key, value);
  }
  const suffix = query.size ? `?${query.toString()}` : "";
  return request(`/api/scholarships${suffix}`);
}

export function getReminderPreferences(studentId, scholarshipId) {
  if (isDemoMode()) return Promise.resolve({ preferences: [] });
  const query = new URLSearchParams({ student_id: studentId });
  if (scholarshipId) query.set("scholarship_id", scholarshipId);
  return request(`/api/reminders/preferences?${query.toString()}`);
}

export function updateReminderPreferences({ studentId, scholarshipId, channel, enabled }) {
  if (isDemoMode()) {
    return Promise.reject(new Error("Reminders are available after signing in to a student account."));
  }
  return request("/api/reminders/preferences", {
    method: "POST",
    body: JSON.stringify({
      student_id: studentId,
      scholarship_id: scholarshipId,
      channel,
      enabled,
    }),
  });
}

export function sendChatMessage({ message, studentId, conversationHistory = [] }) {
  return request("/api/chat", {
    method: "POST",
    body: JSON.stringify({
      message,
      student_id: isDemoMode() ? null : (studentId || null),
      demo_mode: isDemoMode(),
      demo_profile: isDemoMode() ? loadStudentProfile() : null,
      conversation_history: conversationHistory,
    }),
  });
}
