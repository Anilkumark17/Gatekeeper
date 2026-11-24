import { LOAN_DAYS } from "./policy.mjs";
import { daysBetween } from "./dates.mjs";

export function createLoan(title, borrowedAtMs, nowMs, returned = false) {
  return { title, returned, daysLate: daysBetween(borrowedAtMs, nowMs) - LOAN_DAYS };
}
