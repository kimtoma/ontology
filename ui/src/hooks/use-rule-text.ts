import { useT, type MessageKey } from "@/i18n"

const RULES = ["rrn", "financial", "id_document", "phone", "subscriber_id", "email", "name", "address",
               "birth", "marked_confidential", "marked_internal"]

/** An unknown rule key shows the key itself. */
export function useRuleText() {
  const t = useT()
  return (key: string) => (RULES.includes(key) ? t(`grade.rule.${key}` as MessageKey) : key)
}
