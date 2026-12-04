import { Database, FileText } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { FAMILY_LABEL, familyOf } from "@/lib/labels"
import { cn } from "@/lib/utils"

export function KindBadge({ kind }: { kind: string }) {
  const family = familyOf(kind)
  const Icon = family === "documents" ? FileText : Database
  return (
    <Badge variant="outline" data-kind={family}
           className={cn("font-normal", family === "documents"
             ? "border-purple-400 bg-purple-100 text-purple-900"
             : "border-blue-400 bg-blue-100 text-blue-900")}>
      <Icon aria-hidden /> {FAMILY_LABEL[family]}
    </Badge>
  )
}
