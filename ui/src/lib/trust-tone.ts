import type { HumanVerified, TrustStatus } from "@/lib/api"

/** One hue per status, from the Geist scales: a person (green), a table (gray: blue is kept
    for the person-confirmed check, `VerifiedBadge`), a model with checked quotes (purple,
    like documents), a model without (amber). The label always names it, so colour is never
    the only signal. */
export const TRUST_TONE: Record<TrustStatus, { chip: string; dot: string; bar: string }> = {
  confirmed: { chip: "border-green-400 bg-green-100 text-green-900", dot: "bg-green-700", bar: "bg-green-700" },
  table: { chip: "border-gray-400 bg-gray-100 text-gray-900", dot: "bg-gray-700", bar: "bg-gray-700" },
  model_verified: { chip: "border-purple-400 bg-purple-100 text-purple-900", dot: "bg-purple-700", bar: "bg-purple-700" },
  model_unverified: { chip: "border-amber-400 bg-amber-100 text-amber-900", dot: "bg-amber-700", bar: "bg-amber-700" },
}

/** Whether the level says anything next to a person's confirmation (*mark*). A standing
    confirmation replaces the model levels ("Model, unverified" beside a blue check reads as
    a contradiction) and the review level (the check and its line already say who and when,
    or that it needs another look). "From a table" stays: it says where a Term comes from. */
export function trustShown(status: TrustStatus | string | null | undefined, mark?: HumanVerified | null): boolean {
  if (typeof status !== "string" || !(status in TRUST_TONE)) return false
  if (!mark || status === "table") return true
  if (status === "confirmed") return false
  return mark.stale
}
