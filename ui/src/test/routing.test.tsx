import { screen, within } from "@testing-library/react"

import { ApiError, errorMessage, streamErrorMessage } from "@/lib/api"
import { setLang } from "@/i18n/core"
import StatusPage from "@/pages/status"
import { mockFetch, renderPage } from "@/test/utils"

const STATUS = {
  status: "ok", version: "0.1.0", kordoc_available: true, service_url: "http://127.0.0.1:7810",
  providers: { chat_provider: "ollama", chat_model: "openai/qwen3:8b", embed_provider: "ollama",
               embed_model: "bge-m3", openai_base_url: "" },
  checks: { backend: { status: "ok", detail: "" }, postgres: { status: "ok", detail: "" } },
  doctor: "uv run onto doctor", upload_max_mb: 1, ocr_ready: true, vision_model: null,
}

const ROUTING = {
  enabled: true, ceiling: "S",
  internal: { model: "llama3", base_url: "http://gpu:8000/v1", configured: true, detail: "http://gpu:8000/v1 model llama3" },
  warnings: [],
}

describe("Status page: data-grade routing", () => {
  it("shows nothing about routing when the payload has no routing block", async () => {
    mockFetch({ "GET /status": STATUS })
    renderPage(<StatusPage />)
    await screen.findByRole("table")
    expect(document.getElementById("status-routing")).toBeNull()
    expect(screen.queryByText("Internal model")).toBeNull()
  })

  it("shows the internal model, the external limit and the warnings", async () => {
    mockFetch({ "GET /status": { ...STATUS, routing: { ...ROUTING, warnings: ["grades_off", "no_internal_model"] } } })
    renderPage(<StatusPage />)
    const box = await screen.findByText("Internal model").then((el) => el.closest("#status-routing") as HTMLElement)
    expect(within(box).getByText("llama3")).toBeInTheDocument()
    expect(within(box).getByText(/configured/)).toBeInTheDocument()
    expect(box.querySelector("[data-routing=limit]")).toHaveTextContent("External model limit")
    expect(box.querySelector("[data-routing=limit]")).toHaveTextContent("Internal")
    expect(box.querySelectorAll("[data-routing-warning]")).toHaveLength(2)
    expect(box.querySelector("[data-routing-warning=grades_off]")).toHaveTextContent(/Data grades are off/)
    expect(box.querySelector("[data-routing-warning=no_internal_model]")).toHaveTextContent(/refused/)
  })

  it("says routing is off when only an internal model is configured", async () => {
    mockFetch({ "GET /status": { ...STATUS, routing: { ...ROUTING, enabled: false, ceiling: "" } } })
    renderPage(<StatusPage />)
    await screen.findByText("Internal model")
    expect(document.querySelector("[data-routing=limit]")).toHaveTextContent("Off")
  })

  it("is in Korean", async () => {
    setLang("ko", false)
    mockFetch({ "GET /status": { ...STATUS, routing: { ...ROUTING, warnings: ["external_embeddings"] } } })
    renderPage(<StatusPage />)
    await screen.findByText("사내 모델")
    expect(document.querySelector("[data-routing=limit]")).toHaveTextContent("외부 모델 허용 등급")
    expect(document.querySelector("[data-routing=limit]")).toHaveTextContent("내부")
    expect(document.querySelector("[data-routing-warning=external_embeddings]")).toHaveTextContent("임베딩이 외부 주소로 갑니다")
  })
})

describe("grade routing refusals", () => {
  const refused = (code: string, body: Record<string, unknown> = { grade: "R", limit: "S" }) =>
    new ApiError("server text", 403, code, { error: code, detail: "server text", ...body })

  it("words a model refusal with the grade and the limit", () => {
    expect(errorMessage(refused("model_not_allowed"))).toBe(
      "This project's data is graded Restricted, above the limit for the external model (Internal), "
      + "and no internal model is set. An administrator can set one in Settings.")
  })

  it("words an embeddings refusal", () => {
    expect(errorMessage(refused("embedding_not_allowed", { grade: "C", limit: "O" }))).toBe(
      "This project's data is graded Confidential, above the limit for the external model (Public), "
      + "and embeddings go to an external address. An administrator can use Ollama embeddings or an internal address in Settings.")
  })

  it("keeps the server text without grades, and for other errors", () => {
    expect(errorMessage(refused("model_not_allowed", {}))).toBe("server text")
    expect(errorMessage(new ApiError("boom", 502, "provider_unreachable"))).toBe("boom")
    expect(errorMessage(new ApiError("nope", 404, "model_not_allowed", { grade: "R", limit: "S" }))).toBe("nope")
  })

  it("reads a stream error event the same way", () => {
    expect(streamErrorMessage({ status: 403, error: "model_not_allowed", detail: "server text", grade: "R", limit: "S" }))
      .toMatch(/graded Restricted, above the limit for the external model \(Internal\)/)
    expect(streamErrorMessage({ status: 502, error: "stream_truncated", detail: "cut" })).toBe("cut")
  })

  it("is Korean in the Korean UI", () => {
    setLang("ko", false)
    expect(errorMessage(refused("model_not_allowed"))).toBe(
      "이 프로젝트의 데이터는 극비 등급으로, 외부 모델 허용 등급(내부)을 넘고 사내 모델도 설정돼 있지 않습니다. 관리자가 설정에서 사내 모델을 지정할 수 있습니다.")
  })
})
