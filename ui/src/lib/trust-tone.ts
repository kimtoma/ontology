import type { TrustStatus } from "@/lib/api"

/** One hue per status, from the Geist scales: a person (green), a table (blue, like the
    structured origin), a model with checked quotes (purple, like documents), a model
    without (amber). The label always names it, so colour is never the only signal. */
export const TRUST_TONE: Record<TrustStatus, { chip: string; dot: string; bar: string }> = {
  confirmed: { chip: "border-green-400 bg-green-100 text-green-900", dot: "bg-green-700", bar: "bg-green-700" },
  table: { chip: "border-blue-400 bg-blue-100 text-blue-900", dot: "bg-blue-700", bar: "bg-blue-700" },
  model_verified: { chip: "border-purple-400 bg-purple-100 text-purple-900", dot: "bg-purple-700", bar: "bg-purple-700" },
  model_unverified: { chip: "border-amber-400 bg-amber-100 text-amber-900", dot: "bg-amber-700", bar: "bg-amber-700" },
}

