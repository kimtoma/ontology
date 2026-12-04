import type { GradeCode } from "@/lib/api"

/** One tone per grade, from the Geist scales; blue and purple stay with the kind badge.
    The label always names the grade, so colour is never the only signal. */
export const GRADE_TONE: Record<GradeCode, { chip: string; dot: string }> = {
  O: { chip: "border-gray-400 bg-gray-100 text-gray-900", dot: "bg-gray-700" },
  S: { chip: "border-teal-400 bg-teal-100 text-teal-900", dot: "bg-teal-700" },
  C: { chip: "border-amber-400 bg-amber-100 text-amber-900", dot: "bg-amber-700" },
  R: { chip: "border-red-400 bg-red-200 text-red-900", dot: "bg-red-700" },
}

export const GRADE_CODES: GradeCode[] = ["O", "S", "C", "R"]

/** O < S < C < R. */
export const gradeRank = (code: GradeCode) => GRADE_CODES.indexOf(code)
