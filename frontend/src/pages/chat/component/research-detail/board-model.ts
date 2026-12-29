import { sourceVersionMatches, type Claim, type Paper, type Pointer, type ResearchBrief, type ScienceResearchData } from '@/api/research-types'

export const statusName: Record<string, string> = {
  pending: '待核验', supported: '已支持', insufficient: '证据不足', contradicted: '与证据冲突',
  unverified: '未核验', superseded: '已被替换', unchanged: '未修改',
}
export const revisionNames = { citation: '纠正引用', text: '修改正文', added: '补写缺口', unchanged: '保留原稿' }
export const signalNames: Record<string, string> = {
  number: '含数值', scope: '范围表述', compound: '多子句', multiple: '多来源', uncited: '缺少来源', location: '定位存疑',
}
export const fieldNames = { method: '方法', setting: '实验设置', result: '结果', limitation: '适用边界' }
export const coverageNames: Record<string, string> = {
  sufficient: '取材充分', partial: '部分覆盖', missing: '仍缺材料', unassessed: '待确认',
}
export const scopeNames = { mixed: '本地库与公开文献', local: '仅所选文献库', public: '公开学术文献', none: '未启用检索' }
export const levelNames: Record<string, string> = {
  local_text: '本地片段', full_text: '正文', abstract: '摘要', metadata: '仅题录',
}
export const stopNames: Record<string, string> = {
  review_budget_exhausted: '修订额度已用完，保留仍未解决的问题。',
  review_unavailable: '审核重试后仍未获得有效判定，原文保留待核。',
  no_progress: '没有新证据或有效改动，已停止重复修订。',
  no_readable_evidence: '只有题录或没有可读材料，已停止写作。',
  analysis_unavailable: '分析未完成，未继续生成新内容。',
}

/** Python spans count Unicode code points. JavaScript slice() uses UTF-16 units.
 * Never highlight the first occurrence of a repeated line by guessing. */
export function selectedPassage(paper: Paper | undefined, excerpt?: string, pointer?: Pointer) {
  if (!paper || !sourceVersionMatches(paper, pointer)) return undefined
  const asset = pointer?.asset_id ? paper.assets?.find(item => item.asset_id === pointer.asset_id) : undefined
  if (pointer?.asset_id && !asset) return undefined
  const text = pointer?.asset_id ? (asset?.content || '') : (paper.content || paper.abstract || '')
  const span = pointer?.text_span
  const missing = { text, index: -1 }
  if (!excerpt) return missing
  if (span) {
    const [start, end] = Array.isArray(span) ? span : [span.start, span.end]
    const points = Array.from(text)
    if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end > points.length || start >= end ||
      points.slice(start, end).join('') !== excerpt) return missing
    return { text, index: points.slice(0, start).join('').length }
  }
  const index = text.indexOf(excerpt)
  return index !== -1 && text.lastIndexOf(excerpt) === index ? { text, index } : missing
}

/** Never combine a saved label or excerpt with unrelated replacement text. */
export function passageMatches(paper: Paper | undefined, pointer: Pointer, excerpt?: string) {
  const reading = selectedPassage(paper, excerpt, pointer)
  if (!reading) return false
  if (!excerpt) return true
  // Unindexed repeated quotes are displayable but cannot be highlighted by guessing.
  return pointer.text_span ? reading.index >= 0 : reading.text.includes(excerpt)
}

export function sourceLocation(paper: Paper, pointer?: Pointer) {
  const asset = pointer?.asset_id ? paper.assets?.find(a => a.asset_id === pointer.asset_id) : undefined
  const page = pointer?.locator?.page ?? (asset ? asset.locator?.page : paper.locator?.page)
  return [page != null && '第 ' + page + ' 页', paper.document_version != null && '版本 ' + paper.document_version]
    .filter(Boolean).join(' · ')
}

export function citationMismatch(claim: Claim, data: ScienceResearchData) {
  return !claim.evidence_ids?.length || claim.evidence_ids.some(id => !data.evidenceLedger?.[id])
    || !!claim.evidence_links?.some(link => !claim.evidence_ids.includes(link.evidence_id)
      || !passageMatches(data.evidenceLedger?.[link.evidence_id], link, link.quote))
}

export function boardStatus(data: ScienceResearchData, brief: ResearchBrief) {
  const n = data.claims?.length || 0
  const checked = (data.claims || []).filter(c => c.verification_status === 'supported' && !citationMismatch(c, data)).length
  const valid = n > 0 && checked === n && data.reviewVerdict === 'pass' && data.outcome === 'passed'
    && data.claimVerification?.total === n && data.claimVerification.checked === n && data.claimVerification.supported === n
    && data.evidenceAssessment?.sufficient === true && !data.evidenceAssessment?.missing_questions?.length
    && (!brief.writing.representative_limit || brief.cited_sources <= brief.writing.representative_limit)
    && !brief.gaps.length && brief.task_status === 'confirmed'
  const waiting = !data.outcome || data.outcome === 'pending'
  const title = valid ? '整稿通过' : waiting ? '研究进行中'
    : data.stopReason === 'review_unavailable' ? '审核未完成'
      : brief.gaps.length ? '任务有缺口' : '待复核'
  return { verified: valid, count: n, supported: checked, title, waiting }
}

export function paperEvidence(paper: Paper): string[] {
  return paper.evidence_ids?.length ? paper.evidence_ids : paper.evidence_id ? [paper.evidence_id] : []
}

export function selectPapers(data: ScienceResearchData, brief: ResearchBrief, query: string, filter: string) {
  const term = query.trim().toLocaleLowerCase()
  const cited = new Set(data.claims?.flatMap(c => c.evidence_ids))
  const chapter = brief.sections.find(s => s.id === filter)
  const visible = new Set(chapter?.evidence_ids || [])
  return (data.papers || []).map((paper, index) => {
    const ids = paperEvidence(paper).filter(id => !chapter || visible.has(id))
    const tags = brief.paper_tags[paper.source_id || ''] || []
    const used = paperEvidence(paper).some(eid => cited.has(eid))
    const representative = brief.selection?.find(item => item.evidence_ids.some(id => ids.includes(id)))
    const entries = brief.comparisons.filter(item => ids.includes(item.evidence_id)).map(item => ({
      ...item, cells: Object.fromEntries(Object.entries(item.cells).filter(([, cell]) =>
        passageMatches(data.evidenceLedger?.[item.evidence_id], cell, cell.excerpt))) as typeof item.cells,
    }))
    return { paper, index, ids, tags, used, entries, representative }
  }).filter(({ paper, ids, tags, used, representative }) => {
    const matches = filter === 'all' || (filter === 'selected' && !!representative) || (filter === 'cited' && used) || (filter === 'unused' && !used)
      || (filter.startsWith('year:') && String(paper.year) === filter.slice(5))
      || (filter.startsWith('tag:') && tags.includes(filter.slice(4)))
      || ids.some(eid => visible.has(eid))
    return matches && (!term || [paper.title, paper.year, paper.doi, ...tags].join(' ').toLocaleLowerCase().includes(term))
  })
}

export function claimSourceIds(claim: Claim, data: ScienceResearchData) {
  return (data.papers || []).flatMap((paper, i) =>
    paperEvidence(paper).some(eid => claim.evidence_ids.includes(eid)) ? [i + 1] : [])
}

// Exports are self-contained. A private in-app locator is not a portable URL.
function plain(s: unknown) {
  return String(s || '').replace(/\s+/g, ' ').replace(/[<>&]/g, x => x === '<' ? '&lt;' : x === '>' ? '&gt;' : '&amp;')
    .replace(/[\\*_~|[\]#]/g, '\\$&')
}

export function exportStudy(data: ScienceResearchData, brief: ResearchBrief, replay: boolean) {
  const status = boardStatus(data, brief)
  const lines = ['# ' + plain(brief.writing.title || brief.query), '']
  if (replay) lines.push('> 离线教学回放。文献、数字与模型回复均为合成示例，不能作为科研结论或评测指标。', '')
  lines.push('**' + status.title + '**　' + status.supported + '/' + status.count + ' 条声明获支持。' +
    scopeNames[brief.scope] + '，共 ' + brief.sources + ' 篇去重文献。', '', plain(brief.query), '')
  if (data.stopReason && stopNames[data.stopReason]) lines.push('> ' + stopNames[data.stopReason], '')
  for (const issue of [...brief.gaps, ...brief.limitations]) lines.push('> ' + plain(issue), '')
  for (const section of brief.sections) {
    lines.push('## ' + plain(section.title), '')
    for (const claim of (data.claims || []).filter(c => c.section_id === section.id)) {
      const refs = claimSourceIds(claim, data).map(i => '〔' + i + '〕').join('')
      const verdict = claim.verification_status || 'pending'
      if (verdict !== 'supported') lines.push('> **' + (statusName[verdict] || '待复核') + '**　' + plain(claim.reason), '')
      if (citationMismatch(claim, data)) lines.push('> **引用待核对**　缺失或不匹配的原文已省略。', '')
      lines.push(plain(claim.claim_text) + refs, '')
      for (const link of claim.evidence_links || []) {
        const row = data.evidenceLedger?.[link.evidence_id]
        if (!row || !claim.evidence_ids.includes(link.evidence_id) || !passageMatches(row, link, link.quote)) continue
        const text = link.quote || link.selected_row_text
        const where = sourceLocation(row, link)
        if (text || where) lines.push('> 《' + plain(row.title) + '》' + plain(where) + '　' + plain(text), '')
      }
    }
  }
  const comparisons = selectPapers(data, brief, '', 'all').flatMap(({entries, index}) =>
    entries.filter(entry => Object.keys(entry.cells).length).map(entry => ({...entry, index})))
  if (comparisons.length) {
    lines.push('## 文献对照', '', '每组摘录取自一个片段。跨论文实验条件可能不同，不能直接排名。', '')
    for (const {evidence_id, cells, index} of comparisons) {
      const paper = data.evidenceLedger?.[evidence_id]
      if (!paper) continue
      lines.push('### 〔' + (index + 1) + '〕' + plain(paper.title), '')
      for (const key of Object.keys(fieldNames) as (keyof typeof fieldNames)[]) {
        const cell = cells[key]
        if (!cell) continue
        const where = sourceLocation(paper, cell)
        lines.push('- **' + fieldNames[key] + '**　' + plain(cell.excerpt) + (where ? '（' + plain(where) + '）' : ''))
      }
      lines.push('')
    }
  }
  lines.push('## 纳入文献', '')
  data.papers?.forEach((p, i) => lines.push((i + 1) + '. ' + plain(p.title) + '　' + plain(p.year) +
    (p.doi ? '　DOI ' + plain(p.doi) : '') + '　' + (levelNames[p.evidence_level || ''] || '材料类型待确认')))
  lines.push('', '## 修订记录', '', '以下仅用于复盘，旧稿中的表述不代表最终结论。', '')
  if (brief.omitted_revisions) lines.push('已省略较早的 ' + brief.omitted_revisions + ' 项记录。', '')
  if (!brief.revisions.length) lines.push('没有正文或引文修订。')
  brief.revisions.forEach(event => {
    lines.push('- ' + revisionNames[event.change] + ' · ' + (statusName[event.recheck] || '待复核'))
    if (event.before) {
      lines.push('  - 修改前　' + plain(event.before.text), '  - 初始问题　' + plain(event.before.reason))
      for (const item of event.before.sources) if (item.excerpt) lines.push('  - 原引文　' + plain(item.excerpt))
    }
    lines.push('  - 处理后　' + plain(event.after.text))
    for (const item of event.after.sources) if (item.excerpt) lines.push('  - 处理后引文　' + plain(item.excerpt))
    lines.push('')
  })
  return lines.join('\n')
}
