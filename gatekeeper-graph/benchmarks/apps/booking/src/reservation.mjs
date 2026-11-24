import { HOLD_SECONDS } from "./policy.mjs";
import { secondsToMs } from "./clock.mjs";

export function reserve(nowMs) {
  return { expiresAtMs: nowMs + secondsToMs(HOLD_SECONDS) };
}
