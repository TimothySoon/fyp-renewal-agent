const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function money(n) {
  if (n === null || n === undefined || n === "") return "-";
  return "RM " + Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

// "2026-11-16" or "2026-11-16 09:30:00" -> "16 Nov 2026" (time is kept when present and withTime is true)
export function fmtDate(s, withTime = false) {
  if (!s) return "-";
  const m = String(s).match(/^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}:\d{2}))?/);
  if (!m) return String(s);
  const base = `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]} ${m[1]}`;
  return withTime && m[4] ? `${base}, ${m[4]}` : base;
}

export function daysText(d) {
  if (d === null || d === undefined) return "";
  if (d === 0) return "today";
  if (d > 0) return `${d} day${d === 1 ? "" : "s"} left`;
  return `${-d} day${d === -1 ? "" : "s"} ago`;
}

export const FLAG_TEXT = {
  placeholder_policy_no: "Placeholder policy no.",
  duplicate_policy_no: "Duplicate policy no.",
  bad_end_date: "Bad end date",
  missing_plan: "Plan missing",
  missing_state: "State missing",
  missing_premium: "Premium missing",
};

export const BADGES = ["Pending", "Reminded", "Escalated", "Renewed", "Cancelled", "Closed"];
export const POLICY_STATUSES = ["Active", "Expiring", "In renewal", "Renewed", "Declined", "Expired", "Invalid date"];

export const INTENTS = ["renewal_agreement", "renewal_decline", "special_case_change", "special_case_query",
  "renewal_defer", "auto_reply"];

// "(blank)" for empty values in change lists.
export const showValue = (v) => (v === null || v === undefined || v === "" ? "(blank)" : String(v));
