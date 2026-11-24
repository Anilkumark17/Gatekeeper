export function isReservationExpired(expiresAtMs, nowMs) {
  return nowMs >= expiresAtMs;
}
