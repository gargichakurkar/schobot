import assert from "node:assert/strict";
import test from "node:test";

import { profilePayload } from "./apiClient.js";

test("profilePayload converts empty optional numeric fields to null", () => {
  const payload = profilePayload({
    full_name: "Guest Learner",
    academic_score: "",
    annual_family_income: "",
    disability_percentage: "",
  });

  assert.equal(payload.academic_score, null);
  assert.equal(payload.annual_family_income, null);
  assert.equal(payload.disability_percentage, null);
});

test("profilePayload preserves null optional numeric fields", () => {
  const payload = profilePayload({
    full_name: "Guest Learner",
    academic_score: null,
    annual_family_income: null,
    disability_percentage: null,
  });

  assert.equal(payload.academic_score, null);
  assert.equal(payload.annual_family_income, null);
  assert.equal(payload.disability_percentage, null);
});

test("profilePayload converts valid numeric strings to numbers", () => {
  const payload = profilePayload({
    full_name: "Guest Learner",
    academic_score: "85.5",
    annual_family_income: "4,00,000",
    disability_percentage: "40",
  });

  assert.equal(payload.academic_score, 85.5);
  assert.equal(payload.annual_family_income, 400000);
  assert.equal(payload.disability_percentage, 40);
});

test("profilePayload does not send invalid numeric strings", () => {
  const payload = profilePayload({
    full_name: "Guest Learner",
    disability_percentage: "not-a-number",
  });

  assert.equal(payload.disability_percentage, null);
});
