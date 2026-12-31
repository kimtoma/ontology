/* Korean postposition (josa) selection for Hangul syllables, Arabic digits and Latin words/acronyms.
   Hangul strings are encoded with Unicode escapes so UI source stays ASCII-clean outside ko*.ts. */

export const JOSA_EUL_REUL = "\uC744/\uB97C" as const
export const JOSA_I_GA = "\uC774/\uAC00" as const
export const JOSA_EUN_NEUN = "\uC740/\uB294" as const
export const JOSA_GWA_WA = "\uACFC/\uC640" as const
export const JOSA_EURO_RO = "\uC73C\uB85C/\uB85C" as const

export type JosaPair =
  | typeof JOSA_EUL_REUL
  | typeof JOSA_I_GA
  | typeof JOSA_EUN_NEUN
  | typeof JOSA_GWA_WA
  | typeof JOSA_EURO_RO

interface Ending {
  hasBatchim: boolean
  isRieul: boolean
}

const NONE: Ending = { hasBatchim: false, isRieul: false }
const BATCHIM: Ending = { hasBatchim: true, isRieul: false }
const RIEUL: Ending = { hasBatchim: true, isRieul: true }

/** Lowercase initialisms normally pronounced letter-by-letter in Korean (e.g. ops-ui -> U-I). */
const LETTER_ACRONYMS = new Set([
  "ui", "api", "sql", "url", "uri", "mcp", "owl", "rdf", "okf", "db", "csv", "pdf", "llm",
  "sso", "cli", "ttl", "id", "ip", "os", "qa", "hr", "it", "io", "ai", "bi", "ml", "nl",
  "fk", "pk", "ocr", "jwt", "ssh", "tls", "ssl", "dns", "http", "https", "html", "xml",
  "yaml", "css", "js", "ts", "jsx", "tsx", "ok", "byoa", "rbac", "saml", "oidc", "sse",
])

const VOWELS = new Set(["a", "e", "i", "o", "u"])

function latinLetterEnding(ch: string): Ending {
  const c = ch.toLowerCase()
  if (c === "l" || c === "r") return RIEUL
  if (c === "m" || c === "n") return BATCHIM
  return NONE
}

function latinWordEnding(token: string): Ending {
  const lower = token.toLowerCase()
  const isAllCaps = token.length <= 5 && /^[A-Z]+$/.test(token)
  if (token.length === 1 || isAllCaps || LETTER_ACRONYMS.has(lower)) {
    if (lower === "yaml") return RIEUL
    if (lower === "json") return BATCHIM
    if (lower === "ok" || lower === "byoa" || lower === "saml") {
      return lower === "saml" ? RIEUL : NONE
    }
    return latinLetterEnding(lower.charAt(lower.length - 1))
  }

  if (lower === "theme") return NONE
  if (lower.endsWith("le")) return RIEUL
  if (lower.endsWith("l")) return RIEUL
  if (lower.endsWith("m") || lower.endsWith("me")) return BATCHIM
  if (lower.endsWith("n") || lower.endsWith("ng")) return BATCHIM
  if (lower.length >= 3 && lower.endsWith("ne") && VOWELS.has(lower.charAt(lower.length - 3))) {
    return BATCHIM
  }
  if (lower.endsWith("ype")) return BATCHIM
  if (lower.endsWith("ck") && lower !== "check") return BATCHIM

  const last = lower.charAt(lower.length - 1)
  const prev = lower.length >= 2 ? lower.charAt(lower.length - 2) : ""
  if (VOWELS.has(prev) && (last === "k" || last === "p" || last === "b" || last === "c" || last === "t")) {
    return BATCHIM
  }
  return NONE
}

function detectEnding(word: string): Ending {
  // Strip trailing whitespace, quotes, brackets and sentence punctuation.
  const cleaned = word.trim().replace(/[\s"'`\u2019\u201D\u300D\u300F\u00BB)\]}.,!?:;\u2026>]+$/g, "")
  if (!cleaned) return NONE

  const lastCode = cleaned.charCodeAt(cleaned.length - 1)

  // Hangul syllable block (AC00..D7A3)
  if (lastCode >= 0xac00 && lastCode <= 0xd7a3) {
    const jong = (lastCode - 0xac00) % 28
    if (jong === 0) return NONE
    return jong === 8 ? RIEUL : BATCHIM
  }

  // Arabic digit (0..9) read as Sino-Korean numeral
  if (lastCode >= 0x30 && lastCode <= 0x39) {
    const digit = lastCode - 0x30
    if (digit === 1 || digit === 7 || digit === 8) return RIEUL
    if (digit === 0 || digit === 3 || digit === 6) return BATCHIM
    return NONE
  }

  // Trailing Latin segment
  const latin = cleaned.match(/[A-Za-z]+$/)
  if (latin) return latinWordEnding(latin[0])

  return NONE
}

/** Pick only the grammatically correct Korean particle for *word*. */
export function pickJosa(word: string, pair: JosaPair): string {
  const [consonantForm, vowelForm] = pair.split("/") as [string, string]
  const ending = detectEnding(word)
  if (pair === JOSA_EURO_RO) {
    return ending.hasBatchim && !ending.isRieul ? consonantForm : vowelForm
  }
  return ending.hasBatchim ? consonantForm : vowelForm
}

/** Append the grammatically correct Korean particle to *word* (e.g. "ops-ui" -> "ops-ui\uB97C"). */
export function josa(word: string, pair: JosaPair): string {
  return `${word}${pickJosa(word, pair)}`
}

const PLACEHOLDER_MAP: Record<string, JosaPair> = {
  "\uC744(\uB97C)": JOSA_EUL_REUL,
  "\uC774(\uAC00)": JOSA_I_GA,
  "\uC740(\uB294)": JOSA_EUN_NEUN,
  "\uACFC(\uC640)": JOSA_GWA_WA,
  "(\uC73C)\uB85C": JOSA_EURO_RO,
}

const PLACEHOLDER_RE = /(\S+?)(\uC744\(\uB97C\)|\uC774\(\uAC00\)|\uC740\(\uB294\)|\uACFC\(\uC640\)|\(\uC73C\)\uB85C)/g

/** Resolve parenthesised Korean particle placeholders (e.g. "ops-ui\uC744(\uB97C)") inside *text*. */
export function resolveJosa(text: string): string {
  if (!text.includes("(")) return text
  return text.replace(PLACEHOLDER_RE, (_, word: string, marker: string) => {
    const pair = PLACEHOLDER_MAP[marker]
    return pair ? `${word}${pickJosa(word, pair)}` : `${word}${marker}`
  })
}
