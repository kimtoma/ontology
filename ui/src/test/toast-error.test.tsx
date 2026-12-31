import { render, screen, waitFor } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { Toaster } from "sonner"

import { AuthErrors } from "@/components/auth-gate"
import { api, errorMessage } from "@/lib/api"
import { toastError } from "@/lib/toast-error"
import { mockFetch } from "@/test/utils"

const refuse = (status: number, body: unknown) =>
  () => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } })

function mount() {
  render(<QueryClientProvider client={new QueryClient()}><AuthErrors /><Toaster /></QueryClientProvider>)
}

describe("a failed request's toast", () => {
  it("is one toast for a refused permission: the gate's, naming the permission", async () => {
    mockFetch({ "DELETE /sources/hr": refuse(403, { error: "forbidden", detail: "needs sources.write", permission: "sources.write" }) })
    mount()
    // what a page's own onError does after the request failed
    await api.deleteSource("hr", false).catch((e) => toastError(e, "Could not delete the source", { description: errorMessage(e) }))
    expect(await screen.findByText("You do not have permission (sources.write)")).toBeInTheDocument()
    await waitFor(() => expect(document.querySelectorAll("[data-sonner-toast]")).toHaveLength(1))
    expect(screen.queryByText("Could not delete the source")).toBeNull()
  })

  it("is the page's own toast for any other failure", async () => {
    mockFetch({ "DELETE /sources/hr": refuse(409, { error: "busy", detail: "a build is running" }) })
    mount()
    await api.deleteSource("hr", false).catch((e) => toastError(e, "Could not delete the source", { description: errorMessage(e) }))
    expect(await screen.findByText("Could not delete the source")).toBeInTheDocument()
    expect(document.querySelectorAll("[data-sonner-toast]")).toHaveLength(1)
  })
})
