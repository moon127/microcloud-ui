export const WARN = 85; // the claim alert's default thresholds (Settings → Alerts)
export const CRIT = 95;

/** When it fills at last week's rate, in words; "" when there's no telling. */
export function fullIn(days: number | null | undefined): string {
  if (days == null) return "";
  if (days <= 0) return "full now";
  if (days < 1) return "full within a day at this rate";
  const n = Math.round(days);
  if (n < 14) return `full in about ${n} day${n === 1 ? "" : "s"} at this rate`;
  if (n < 60) return `full in about ${Math.round(n / 7)} weeks at this rate`;
  return `full in about ${Math.round(n / 30)} months at this rate`;
}
