export function daysBetween(startMs, endMs) {
  return Math.floor((endMs - startMs) / 86400000);
}
