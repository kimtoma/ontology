/* Korean strings of the claim check (the same keys as en.verify.ts). */
import type { enVerify } from "@/i18n/en.verify"

export const koVerify: Record<keyof typeof enVerify, string> = {
  "nav.verify": "주장 검증",
  "nav.verify.hint": "문장이 근거와 맞는지 확인",

  "verify.title": "주장 검증",
  "verify.description":
    "업무에 관한 문장을 입력하세요. 문서가 그 문장을 뒷받침하는지 알려 주고, 근거가 된 구절을 그대로 보여 줍니다. "
    + "에이전트가 verify_claim을 호출해도 같은 답을 받습니다.",
  "verify.input.label": "검증할 문장",
  "verify.input.placeholder": "업무에 관한 문장을 입력하세요…",
  "verify.input.count": "{n} / 500",
  "verify.submit": "검증",
  "verify.submit.hint": "Ctrl+Enter 또는 ⌘+Enter로 검증합니다",
  "verify.checking": "검증하는 중",
  "verify.stage.concepts": "개념을 찾는 중…",
  "verify.stage.evidence": "근거를 읽는 중…",
  "verify.stage.judge": "판단하는 중…",

  "verify.examples": "이런 문장을 넣어 보세요",
  "verify.examples.lang": "한빛 샘플 문서에서 가져온 문장입니다. 점의 색은 예상되는 답입니다.",
  "verify.examples.none": "문서를 추가하고 온톨로지를 만든 뒤, 문서가 맞다고 하거나 아니라고 할 문장을 입력해 보세요.",
  "verify.example.supported": "예상: 뒷받침됨",
  "verify.example.contradicted": "예상: 어긋남",
  "verify.example.not_found": "예상: 근거 없음",

  "verify.verdict.supported": "근거로 뒷받침됨",
  "verify.verdict.contradicted": "근거와 어긋남",
  "verify.verdict.not_found": "근거를 찾지 못함",
  "verify.verdict.stale": "근거가 오래됐을 수 있음",
  "verify.verdict.claim": "입력한 문장",
  "verify.verdict.noModel": "모델을 호출하지 않고 답했습니다.",
  "verify.verdict.model": "모델이 근거를 판단했고, 아래 인용문은 모두 원문과 글자 단위로 대조했습니다.",

  "verify.citations": "근거",
  "verify.citations.none": "보여 줄 구절이 없습니다.",
  "verify.evidence.n": "근거 {n}",
  "verify.cite.page": "{n}쪽",
  "verify.cite.unverified": "원문에서 인용문을 찾지 못함",
  "verify.cite.concept": "개념",
  "verify.cite.open": "개념 열기",
  "verify.fingerprint": "문서 지문(SHA-256)",
  "verify.fingerprint.none": "지문 없음",

  "verify.basis.revision": "리비전 r{n}",
  "verify.basis.docs.one": "문서 {n}개와 대조",
  "verify.basis.docs.other": "문서 {n}개와 대조",
  "verify.basis.stale.one": "오래된 소스 {n}개",
  "verify.basis.stale.other": "오래된 소스 {n}개",
  "verify.basis.unknown": "최신 여부를 알 수 없음",

  "verify.agent.toggle": "에이전트가 받는 응답",
  "verify.agent.hint": "MCP 도구 verify_claim이 이 JSON을 그대로 돌려줍니다.",
  "verify.agent.copy": "JSON 복사",

  "verify.history": "최근 검증",
  "verify.history.none": "검증한 문장이 여기에 쌓입니다.",
  "verify.history.clear": "지우기",
  "verify.history.rerun": "다시 검증: {text}",

  "verify.error.rate": "검증 요청이 너무 많습니다. 1분 뒤 다시 시도하세요.",
  "verify.error.generic": "검증을 끝내지 못했습니다: {detail}",
  "verify.error.retry": "다시 시도",

  "trust.confirmed": "사람이 확정",
  "trust.table": "표 데이터",
  "trust.model_verified": "모델 추출·인용 확인",
  "trust.model_unverified": "모델 추출·미확인",
  "trust.confirmed.tip": "사람이 검토에서 이 개념을 승인했고, 그 결정이 이 리비전에 들어 있습니다.",
  "trust.table.tip": "모델이 글을 읽어 만든 것이 아니라, 표나 열에서 바로 가져왔습니다.",
  "trust.model_verified.tip": "모델이 문서에서 뽑았고, 인용문은 모두 원문에서 그대로 확인됐습니다.",
  "trust.model_unverified.tip": "모델이 문서에서 뽑았습니다. 인용문이 없거나, 원문에서 찾지 못한 인용문이 있습니다.",
  "trust.label": "신뢰: {status}",

  "overview.trust": "신뢰도",
  "overview.trust.hint": "이 리비전의 개념 {n}개를 무엇이 뒷받침하는지 보여 줍니다.",
  "overview.trust.none": "아직 개념이 없습니다.",
  "overview.trust.bar": "신뢰 수준별 개념 수",
  "overview.trust.proposals": "대기 중인 에이전트 제안",
  "overview.trust.approvals": "대기 중인 봉인 승인",
  "overview.trust.calls": "최근 7일 에이전트 호출",
  "overview.trust.check": "주장 검증",

  "connect.agent": "에이전트가 받는 답",
  "connect.agent.hint":
    "모든 답에는 어느 리비전에서 나왔고 소스가 최신인지(basis)가, 모든 개념에는 얼마나 믿을 수 있는지(status)가 함께 담깁니다.",
  "connect.agent.verify": "문장 하나를 근거와 대조해, 글자 단위로 확인된 인용문과 함께 판정을 돌려줍니다. 읽기 전용입니다.",
  "connect.agent.propose": "동의어나 정의를 인용문과 함께 제안합니다. 사람이 결정할 때까지 아무것도 바뀌지 않습니다.",
  "connect.agent.conflict": "근거가 개념과 어긋난다고 알립니다. 어떻게 할지는 사람이 정합니다.",
  "connect.agent.basis": "basis: 리비전, 빌드 시각, 오래된 소스",
  "connect.agent.status": "status: confirmed, table, model_verified, model_unverified",
  "connect.agent.try": "직접 해 보기",
  "connect.tool.verify_claim": "문장 하나를 근거와 대조합니다. 뒷받침됨, 어긋남, 근거 없음, 오래됨 중 하나로 판정하고 글자 단위로 확인된 인용문을 붙입니다. 읽기 전용입니다.",
  "connect.tool.propose_claim": "Term의 동의어나 문서 개념의 정의를 인용문과 함께 제안합니다. 사람이 결정하기 전에는 아무것도 바뀌지 않습니다.",
  "connect.tool.report_conflict": "근거가 개념과 어긋난다고 알립니다. 검토함에서 사람이 확인할 때까지 기다립니다.",
}
