/* An error toast for a failed request. A refused permission (403 `forbidden`) is already said
   once, by name, by the auth gate (components/auth-gate.tsx): saying it again here would stack
   a second toast for the same refusal, so this one stays quiet for it. */

import { toast, type ExternalToast } from "sonner"

import { isForbidden } from "@/lib/api"

export function toastError(err: unknown, title: string, options?: ExternalToast): void {
  if (isForbidden(err)) return
  toast.error(title, options)
}
