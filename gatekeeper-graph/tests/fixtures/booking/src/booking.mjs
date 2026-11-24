import { isReservationExpired } from "./expiry.mjs";

export function bookingStatus(reservation, nowMs) {
  return isReservationExpired(reservation.expiresAtMs, nowMs) ? "expired" : "held";
}
