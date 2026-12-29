import type { DocumentAsset, DocumentLocator } from './knowledge'

export interface Paper {
  id?: string | number
  source_id?: string
  evidence_id?: string
  evidence_ids?: string[]
  title: string
  url?: string
  doi?: string
  year?: number | string
  authors?: (string | { name?: string })[]
  abstract?: string
  content?: string
  provider?: string
  verified?: boolean
  verification?: string | Record<string, unknown>
  evidence_level?: string
  locator?: DocumentLocator
  locators?: DocumentLocator[]
  assets?: (DocumentAsset & { document_id?: string })[]
  document_id?: string
  knowledge_base_id?: string
  document_version?: number | string
  chunk_id?: string
  asset_ids?: string[]
}

export interface ClaimEvidenceLink {
  evidence_id: string
  document_id?: string
  knowledge_base_id?: string
  chunk_id?: string
  asset_id?: string
  locator?: DocumentLocator
  quote?: string
  quote_id?: string
  selected_row_text?: string
  text_span?: [number, number] | { start: number; end: number }
  precision?: string
  document_version?: number | string
}

interface UnitCheck {
  relation: 'supports' | 'contradicts' | 'insufficient' | 'unreadable'
  reason: string
}

interface ClaimDetails {
  assertion_checks?: (UnitCheck & { assertion_id: string; text: string; evidence_ids?: string[]; location_ids?: string[] })[]
  location_checks?: (UnitCheck & { location_id: string; evidence_id: string; excerpt?: string })[]
  evidence_checks?: (UnitCheck & { evidence_id: string })[]
}

export interface Claim {
  claim_id: string
  section_id?: string
  claim_text: string
  evidence_ids: string[]
  verification_status?: string
  reason?: string
  evidence_links?: ClaimEvidenceLink[]
  review_details?: ClaimDetails
}

export interface ClaimVerification {
  checked?: number
  total?: number
  skipped?: number
  supported?: number
  contradicted?: number
  insufficient?: number
  unverified?: number
  coverage?: number
  results?: (ClaimDetails & { claim_id: string; status: string; reason?: string })[]
}

/** A new draft can keep the same claim id. Never reuse a verdict for its old text. */
export function claimReview(claim: Claim, verification?: ClaimVerification) {
  if (claim.verification_status === 'pending') {
    return { status: 'pending', reason: claim.reason, flags: [] }
  }
  const result = verification?.results?.find(r => r.claim_id === claim.claim_id)
  const details = claim.review_details ?? result
  const status = claim.verification_status || result?.status || 'unverified'
  const flags: { label: string; text?: string; reason: string; href?: string }[] = []
  if (status !== 'supported') {
    for (const item of details?.assertion_checks || []) {
      if (item.relation !== 'supports') {
        flags.push({ label: item.relation === 'contradicts' ? '与证据冲突' : '待核对子句',
          text: item.text, reason: item.reason })
      }
    }
    for (const item of details?.location_checks || []) {
      if (item.relation === 'supports') continue
      const match = /^L([1-9]\d*)$/.exec(item.location_id)
      const index = match ? Number(match[1]) - 1 : -1
      const linked = claim.evidence_links?.[index]?.evidence_id === item.evidence_id
        && claim.evidence_ids.includes(item.evidence_id)
      flags.push({ label: linked ? `核对引用 ${index + 1}` : '待核对位置', reason: item.reason,
        text: item.excerpt, href: linked ? `#claim-evidence:${encodeURIComponent(claim.claim_id)}:${index}` : undefined })
    }
    for (const item of details?.evidence_checks || []) {
      if (item.relation === 'supports') continue
      const index = claim.evidence_ids.indexOf(item.evidence_id)
      if (index >= 0) flags.push({ label: `核对来源 ${index + 1}`, reason: item.reason })
    }
  }
  return { status, reason: claim.reason || result?.reason, flags }
}

export type ReadingCell = 'method' | 'setting' | 'result' | 'limitation'
export type Pointer = Pick<ClaimEvidenceLink, 'asset_id' | 'locator' | 'document_version' | 'document_id' | 'knowledge_base_id' | 'chunk_id' | 'text_span'>
export type Passage = Pointer & { quote_id: string; excerpt: string }
export type SourceComparison = { evidence_id: string; cells: Partial<Record<ReadingCell, Passage>> }
export interface SectionBrief {
  id: string
  title: string
  question: string
  queries: string[]
  coverage: string
  reason: string
  basis: string
  evidence_ids: string[]
  sources: number
  retrieved: number
  cited: number
  claims: number
  supported: number
}

export interface DraftExcerpt {
  identity: string
  text: string
  status: string
  reason: string
  sources: { evidence_id: string; quote_id?: string; excerpt: string; version?: number | string }[]
}
export interface RevisionRecord {
  claim_id: string
  section_id: string
  iteration: number
  action: string
  change: 'added' | 'text' | 'citation' | 'unchanged'
  signals: string[]
  candidates: { quote_id: string; evidence_id: string; origin: string; title?: string; version?: string | number; excerpt?: string }[]
  before?: DraftExcerpt
  after: DraftExcerpt
  recheck: string
  rejection?: string
}
export interface ResearchBrief {
  query: string
  writing: { title?: string; chapters?: number; target_chars?: number[]; representative_limit?: number }
  scope: 'public' | 'mixed' | 'local' | 'none'
  sources: number
  readable_sources: number
  cited_sources: number
  fragments: number
  readable_fragments: number
  body_chars: number
  levels: Record<string, number>
  sections: SectionBrief[]
  comparisons: SourceComparison[]
  selection?: { evidence_ids: string[]; sections: string[]; direct: string[]; pinned: boolean; new_methods: string[] }[]
  paper_tags: Record<string, string[]>
  year_distribution: Record<string, number>
  method_mentions: Record<string, number>
  limitations: string[]
  gaps: string[]
  task_status: string
  signals: Record<string, string[]>
  trace: { node: string; outcome: string; iteration: number; checked?: number; total?: number; unsupported?: number; new_evidence?: number; missing?: number }[]
  revisions: RevisionRecord[]
  omitted_revisions: number
  analysis_searches: number
  review_searches: number
}

export interface ScienceResearchData {
  researchBrief?: ResearchBrief
  outcome?: string
  reviewVerdict?: string
  stopReason?: string
  papers?: Paper[]
  evidenceLedger?: Record<string, Paper>
  claims?: Claim[]
  claimVerification?: ClaimVerification
  manualReview?: { applied: boolean; targets: ManualTarget[] }
  evidenceAssessment?: { sufficient?: boolean; missing_questions?: string[]; required_evidence?: unknown; [key: string]: unknown }
  hypotheses?: { id?: string; hypothesis?: string; statement?: string; status?: string; reason?: string; [key: string]: unknown }[]
}

interface ManualTarget {
  claim_id: string
  status: string
  verification_status?: string
  citations_changed: boolean
}

/** Checkpoints include private notes, original text and audit history. Never copy those into chat messages. */
function readManualReview(raw?: Record<string, unknown>): ScienceResearchData['manualReview'] {
  if (!Array.isArray(raw?.targets)) return undefined
  const targets = raw.targets.flatMap(row => {
    if (typeof row?.claim_id !== 'string' || !row.claim_id) return []
    return [{
      claim_id: row.claim_id,
      status: typeof row.status === 'string' ? row.status : 'baseline_unconfirmed',
      verification_status: typeof row.verification_status === 'string' ? row.verification_status : undefined,
      citations_changed: row.citations_changed === true,
    }]
  })
  return targets.length ? { applied: raw.applied === true, targets } : undefined
}

/** Text edits, support for the selected claims and the report verdict are independent. */
export function manualReviewProgress(data?: ScienceResearchData | null) {
  if (!data?.manualReview?.targets?.length) return undefined
  const claims = new Map(data.claims?.map(claim => [claim.claim_id, claim]))
  const edits: Record<string, string> = {
    changed: '正文已修改', unchanged: '正文未变', empty: '正文为空', ambiguous: '目标不明确', missing: '目标段落缺失',
  }
  const targets = data.manualReview.targets.map((target, index) => {
    const claim = claims.get(target.claim_id)
    const status = claim?.verification_status || data.claimVerification?.results?.find(row => row.claim_id === target.claim_id)?.status
      || target.verification_status || 'pending'
    const label = target.status === 'unchanged' && target.citations_changed
      ? '仅更新出处' : edits[target.status] || '正文改动待确认'
    return { id: target.claim_id, number: index + 1, label, status, changed: !!claim && target.status === 'changed',
      supported: !!claim && status === 'supported' && !['ambiguous', 'missing'].includes(target.status), missing: !claim }
  })
  const changed = targets.filter(t => t.changed).length
  const supported = targets.filter(t => t.supported).length
  const passed = data.reviewVerdict === 'pass' && data.outcome === 'passed' && data.manualReview.applied
    && changed === targets.length && supported === targets.length
    && data.evidenceAssessment?.sufficient !== false && !data.evidenceAssessment?.missing_questions?.length
    && !!data.claims?.every(claim => claimReview(claim, data.claimVerification).status === 'supported')
  const verdict = passed ? '整稿审核通过' : data.reviewVerdict === 'needs_revision' ? '整稿仍需修订' : '整稿审核待确认'
  return { targets, changed, supported, passed, verdict }
}

/** Metadata is optional, so saved research from earlier versions remains readable. */
export function readScienceData(data: Record<string, any> = {}): ScienceResearchData {
  return {
    outcome: data.outcome || data.research_outcome,
    reviewVerdict: data.review_verdict,
    stopReason: data.stop_reason,
    researchBrief: data.research_brief,
    papers: data.papers,
    evidenceLedger: data.evidence_ledger,
    claims: data.claims,
    claimVerification: data.claim_verification,
    manualReview: readManualReview(data.manual_review ?? data.manual_review_request),
    evidenceAssessment: data.evidence_assessment,
    hypotheses: data.hypotheses,
  }
}

/** Stream payloads are partial; replace supplied arrays, never erase an absent ledger. */
export function mergeScienceData(previous: ScienceResearchData | undefined, payload: Record<string, any>): ScienceResearchData {
  const patch = Object.fromEntries(Object.entries(readScienceData(payload)).filter(([, value]) => value !== undefined))
  return { ...previous, ...patch }
}

/** Legacy source links lack a claim locator: allow only exact, unambiguous saved identities. */
export function resolveLocalDocumentSource(href: string, data?: ScienceResearchData | null) {
  const match = /^\/knowledge-bases\/([0-9a-f-]{36})\/documents\/([0-9a-f-]{36})\/download$/i.exec(href)
  if (!match) return undefined
  const sources = Object.values(data?.evidenceLedger || {}).filter(source =>
    source.knowledge_base_id === match[1] && source.document_id === match[2]
    && source.document_version != null && String(source.document_version).length > 0)
  if (!sources.length || new Set(sources.map(source => String(source.document_version))).size !== 1) return undefined
  return sources[0]
}

/** A table and its containing document must describe the same saved version. */
export function sourceVersionMatches(paper: Paper | undefined, pointer?: Pointer) {
  if (!paper || (['document_version', 'document_id', 'knowledge_base_id', 'chunk_id'] as const)
    .some(key => pointer?.[key] != null && String(pointer[key]) !== String(paper[key]))) return false
  // Older message snapshots may omit asset bodies. Only the authenticated
  // document viewer can fetch those. An explicitly conflicting asset is stale.
  if (!pointer?.asset_id || !paper.assets) return true
  const matches = paper.assets.filter(item => item.asset_id === pointer.asset_id)
  return matches.length === 1 && (['document_id', 'document_version'] as const).every(key =>
    matches[0][key] == null || String(matches[0][key]) === String(paper[key]))
}

/** Resolve only links belonging to the displayed report version, never another run. */
export function resolveClaimEvidence(href: string, data?: ScienceResearchData | null) {
  if (!href.startsWith('#claim-evidence:')) return undefined
  const parts = href.slice('#claim-evidence:'.length).split(':')
  if (parts.length !== 2 || !/^\d+$/.test(parts[1])) return undefined
  try {
    const claim = data?.claims?.find(row => row.claim_id === decodeURIComponent(parts[0]))
    const link = claim?.evidence_links?.[Number(parts[1])]
    const evidence = link && data?.evidenceLedger?.[link.evidence_id]
    if (!claim || !link || !evidence || !claim.evidence_ids.includes(link.evidence_id)) return undefined
    if (!sourceVersionMatches(evidence, link)) return undefined
    return { claim, link, evidence }
  } catch { return undefined }
}

/** Prefer raw state evidence over older UI snapshots that flattened bibliographic fields. */
export function checkpointDisplayState(checkpoint: Record<string, any>): Record<string, any> {
  const state = checkpoint.state_json || {}
  const ui = checkpoint.ui_state_json || {}
  const graph = ui.knowledge_graph
  return {
    ...state,
    ...ui,
    charts: ui.charts?.length ? ui.charts : state.charts || [],
    knowledge_graph: graph?.nodes?.length || graph?.edges?.length ? graph : state.knowledge_graph,
    references: state.references?.length ? state.references : ui.references || [],
    streaming_report: checkpoint.final_report || state.final_report || ui.streaming_report || '',
  }
}

export function normalizeReference(ref: Record<string, any>, index: number): API.Reference {
  return {
    ...ref,
    id: Number.isInteger(Number(ref.id)) && Number(ref.id) > 0 ? Number(ref.id) : index + 1,
    title: ref.title || ref.source_name || '来源',
    link: ref.link || ref.url || ref.source_url || '',
    content: ref.content || ref.abstract || ref.summary || '',
    source: ['local', 'knowledge'].includes(ref.source_type || ref.source) ? 'knowledge' : 'web',
  }
}

export function safeExternalUrl(url?: string): string | undefined {
  if (!url) return undefined
  try { const value = new URL(url); return ['https:', 'http:'].includes(value.protocol) ? value.href : undefined } catch { return undefined }
}

/** Relative citations belong to the local knowledge base, not a public website. */
export function findSourceHost<T extends { url: string }>(url: string | undefined, hosts: readonly T[]): T | undefined {
  const externalUrl = safeExternalUrl(url)
  if (!externalUrl) return undefined
  const hostname = new URL(externalUrl).hostname
  return hosts.find(host => hostname === host.url
    || hostname.replace(/^www\./, '') === host.url.replace(/^www\./, '')
    || (hostname.split('.').length >= 2 && hostname.replace(/^.+?\.(.+)$/, '$1') === host.url.replace(/^www\./, '')))
}
