import { useEffect, useRef, useState, type ReactNode } from 'react'
import { claimReview, type Claim, type DraftExcerpt, type Pointer, type ReadingCell, type ResearchBrief,
  type RevisionRecord, type ScienceResearchData } from '@/api/research-types'
import {
  boardStatus, citationMismatch, claimSourceIds, coverageNames, exportStudy, fieldNames, levelNames, revisionNames,
  passageMatches, scopeNames, selectedPassage, selectPapers, signalNames, sourceLocation, statusName, stopNames,
} from './board-model'
import './research-board.css'

type Props = {
  data: ScienceResearchData
  brief: ResearchBrief
  report?: string
  replay?: boolean
  reviews?: { total: number; supported: number; checked: number }[]
}
type Page = 'overview' | 'papers' | 'audit' | 'article'
type SelectSource = (id: string, quote?: string, pointer?: Pointer) => void
const fields = Object.keys(fieldNames) as ReadingCell[]
const routes: Record<string, string> = {
  initial: '初检', supplement: '补检', retrieve: '需要补检', degraded: '保留缺口', reanalyze: '复核冲突',
  revise: '局部修订', updated: '更新稿件', retry: '重试核验', warning: '带提示交付', stop: '停止',
  unchanged: '保留原稿', unavailable: '检索不可用', pass: '通过',
}
const actions: Record<string, string> = {
  relocate: '核对引用位置', conflict: '复核实验条件', narrow: '收窄结论范围',
  manual: '落实复核意见', coverage: '补充遗漏要求', substantiate: '补足依据', retry: '重试核验',
}
const rejected: Record<string, string> = {
  lost_location: '不能用整段材料替代已发现错误的精确引用。', invalid_edit: '新内容或引用未通过校验。',
  missing_edit: '写作端未返回本段修改。', ambiguous_edit: '返回了重复编号或错误章节。',
  repeated_draft: '修改会退回之前的问题版本。', writer_unavailable: '修订服务未完成。',
  unchanged: '正文和引用均未变化。', duplicate_body: '与已有段落重复。',
}
const paths = {
  layers: 'M12 3 2 8l10 5 10-5-10-5Zm-10 9 10 5 10-5M2 16l10 5 10-5',
  book: 'M3 5q5-2 9 1 4-3 9-1v15q-5-2-9 1-4-3-9-1ZM12 6v15',
  check: 'M4 5h16v14H4zM8 12l3 3 5-6',
  report: 'M5 3h10l4 4v14H5zM9 12h6m-6 4h6m-6-8h3',
  download: 'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  right: 'M5 12h14m-5-5 5 5-5 5',
  x: 'M5 5l14 14M5 19 19 5',
  arrow: 'M8 5l7 7-7 7',
  ok: 'M4 12l5 5L20 6',
  warn: 'M12 3 2 21h20ZM12 10v4m0 3v.1',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0zm-2 5 6 6',
  dot: 'M12 4a8 8 0 1 1 0 16 8 8 0 1 1 0-16zm0 4v4l3 2',
}
export function Icon({ name, size = 17 }: { name: keyof typeof paths; size?: number }) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]} /></svg>
}

export function Sheet({ title, onClose, children }: {title: string; onClose: () => void; children: ReactNode}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [])
  return <dialog className="yb-sheet" ref={ref} aria-label={title} onCancel={onClose}
    onClick={event => { if (event.target === ref.current) onClose() }}>
    <div><header><strong>{title}</strong><button className="yb-quiet" aria-label="关闭" onClick={onClose}><Icon name="x" /></button></header>
      <div className="yb-sheet-content">{children}</div></div>
  </dialog>
}

function MarkedText({ text, excerpt, index }: { text: string; excerpt?: string; index: number }) {
  if (index < 0 || !excerpt) return <>{text}</>
  return <>{text.slice(0, index)}<mark>{excerpt}</mark>{text.slice(index + excerpt.length)}</>
}

function SourceSheet({ data, id, quote, pointer, onClose }: {
  data: ScienceResearchData; id: string; quote?: string; pointer?: Pointer; onClose: () => void
}) {
  const paper = data.evidenceLedger?.[id]
  const passage = selectedPassage(paper, quote, pointer)
  const where = paper && sourceLocation(paper, pointer)
  return <Sheet title="原文与出处" onClose={onClose}>
    {paper && passage ? <>
      <span className="yb-micro">{levelNames[paper.evidence_level || ''] || '材料'} {paper.year}
        {where && ' · ' + where}</span>
      <h2>{paper.title}</h2>
      {quote && passage.index < 0 && <><blockquote>{quote}</blockquote>
        <p className="yb-caption">当前材料无法唯一定位此摘录，已保留记录并关闭高亮。</p></>}
      <div className="yb-raw"><MarkedText text={passage.text || '没有保存可读原文。'} excerpt={quote} index={passage.index} /></div>
      <div className="yb-caption">显示本轮取得的文献材料。高亮对应所选摘录，支持性另由审核判断。</div>
    </> : <p>当前报告没有保存对应版本的材料。</p>}
  </Sheet>
}

function Tag({ children, tone = '' }: {children: ReactNode; tone?: string}) {
  return <span className={'yb-tag ' + tone}>{children}</span>
}

function Verdict({ status }: {status: string}) {
  const good = status === 'supported'
  return <Tag tone={good ? 'good' : 'warn'}>{statusName[status] || '待确认'}</Tag>
}

function Metrics({ data, brief }: Props) {
  const status = boardStatus(data, brief)
  const entries = [
    ['去重文献', brief.sources, brief.fragments + ' 条材料记录'],
    ['可读文献', brief.readable_sources, brief.cited_sources + ' 篇已引用'],
    ['声明获支持', status.supported + ' / ' + status.count, (data.claimVerification?.checked ?? 0) + ' 条完成核验'],
    ['定向修订', brief.revisions.filter(r => r.change !== 'unchanged').length,
      (brief.analysis_searches + brief.review_searches) + ' 轮补充检索'],
  ]
  return <div className="yb-metrics">{entries.map(([name, value, detail]) =>
    <div key={name}><span>{name}</span><strong>{value}</strong><small>{detail}</small></div>)}</div>
}

function Flow({ brief }: {brief: ResearchBrief}) {
  const nodes: Record<string, string> = { retrieval: '检索', analysis: '分析', review: '审核', revision: '修订' }
  return <div className="yb-flow">{brief.trace.map((event, i) => (
    <div className="yb-event" key={i}>
      <span className="yb-index">{String(i + 1).padStart(2, '0')}</span>
      <span>{nodes[event.node] || event.node}</span>
      <b>{routes[event.outcome] || event.outcome}</b>
      {event.new_evidence != null && <small>新增 {event.new_evidence} 条材料</small>}
      {event.missing != null && <small>{event.missing} 项缺口</small>}
      {event.total != null && <small>已核 {event.checked}/{event.total} · {event.unsupported} 条待处理</small>}
    </div>
  ))}</div>
}

function Overview({ data, brief, reviews, nav }: Props & {nav: (page: Page, value?: string) => void}) {
  const active = brief.revisions.filter(r => r.change !== 'unchanged')
  const first = active[0]
  const counts = reviews || brief.trace.filter(t => t.node === 'review' && t.total != null)
    .map(t => ({total: t.total!, checked: t.checked || 0, supported: t.total! - (t.unsupported || 0)}))
  return <>
    <Metrics data={data} brief={brief} />
    <div className="yb-columns">
      <div className="yb-stack">
        <section className="yb-card">
          <div className="yb-heading"><h3>章节与取材</h3><span className="yb-caption">按章节查看原文</span></div>
          {brief.sections.map((s, i) =>
            <button key={s.id} className="yb-section" onClick={() => nav('papers', s.id)}>
              <span className="yb-num">{String(i+1).padStart(2, '0')}</span>
              <span className="yb-grow"><b>{s.title}</b><span className="yb-question">{s.question}</span>
                <span className="yb-caption">命中 {s.retrieved} 篇 · 取材 {s.sources} 篇 · 引用 {s.cited} 篇 · 支持 {s.supported}/{s.claims} 条</span>
              </span>
              <Tag tone={s.coverage === 'sufficient' ? 'good' : s.coverage === 'unassessed' ? '' : 'warn'}>{coverageNames[s.coverage]}</Tag>
              <Icon name="arrow" size={14} />
            </button>)}
          <p className="yb-caption yb-footnote">取材按章统计写作时提供的文献，末章可综合前文出处。</p>
        </section>
        {!!brief.trace.length && <section className="yb-card"><h3>处理记录</h3><Flow brief={brief} /></section>}
      </div>
      <div className="yb-stack">
        <section className="yb-card yb-feature">
          <div className="yb-heading"><h3>审核与修订</h3><Icon name="check" size={21} /></div>
          {counts.length > 0 ? <div className="yb-review-count">
            {counts.length > 1 && <><div><small>首次支持</small><b>{counts[0].supported}<i> / {counts[0].total}</i></b></div><Icon name="right" size={22} /></>}
            <div><small>{counts.length > 1 ? active.length ? '复审支持' : '重试后支持' : '本次支持'}</small>
              <b>{counts[counts.length - 1].supported}<i> / {counts[counts.length - 1].total}</i></b></div>
          </div> : <p>正在等待首次审核。</p>}
          {first ? <div className="yb-highlight">
            <b>{actions[first.action] || '第一处修改'}</b><p>{first.before?.reason || first.after.text}</p>
            {first.change === 'citation' && first.after.sources[0]?.excerpt && <q>{first.after.sources[0].excerpt}</q>}
          </div> : <p>尚无已提交的修订。{data.stopReason && stopNames[data.stopReason]}</p>}
          <button className="yb-primary" onClick={() => nav('audit')}>{first ? '对照修改前后' : '查看审核记录'} <Icon name="right" /></button>
        </section>
        <section className="yb-card">
          <div className="yb-heading"><h3>文献中的方法</h3><span className="yb-caption">篇</span></div>
          {Object.entries(brief.method_mentions).slice(0, 6).map(([name, count]) =>
            <button className="yb-bar" key={name} onClick={() => nav('papers', 'tag:' + name)}>
              <span>{name}</span><span><i style={{width: (count / Math.max(1, brief.sources) * 100) + '%'}} /></span><b>{count}</b>
            </button>)}
          <p className="yb-caption">按标题和已读片段统计，一篇可提及多种方法。点击条形查看来源。</p>
        </section>
      </div>
    </div>
  </>
}

type WithSource = Props & { source: SelectSource }

function Papers({ data, brief, filter, setFilter, source }: WithSource & {
  filter: string; setFilter: (next: string) => void
}) {
  const [query, setQuery] = useState('')
  const rows = selectPapers(data, brief, query, filter)
  const selected = brief.sections.find(s => s.id === filter)
  const years = Object.entries(brief.year_distribution).sort(([a], [b]) => a.localeCompare(b))
  const first = [['all', '全部文献'], ['cited', '已引用'], ['unused', '未引用']]
  if (brief.selection?.length) first.splice(1, 0, ['selected', '代表文献'])
  const hasCells = brief.comparisons.length > 0
  return <section className="yb-card">
    <div className="yb-heading">
      <div><h3>跨文献对照 <small>{rows.length} / {brief.sources} 篇</small></h3></div>
      <label className="yb-search"><Icon name="search" /><input type="search" aria-label="搜索文献" placeholder="搜索标题、方法、年份或 DOI"
        value={query} onChange={e => setQuery(e.target.value)} /></label>
    </div>
    <div className="yb-filters">
      {first.map(([key, label]) => <button key={key} aria-pressed={filter === key} onClick={() => setFilter(key)}>{label}</button>)}
      <select aria-label="按章节、年份或关键词选择" value={first.some(([k]) => k === filter) ? '' : filter}
        onChange={e => setFilter(e.target.value || 'all')}>
        <option value="">按章节、年份或方法</option>
        <optgroup label="章节写作材料">{brief.sections.map(s => <option key={s.id} value={s.id}>{s.title}</option>)}</optgroup>
        {years.length > 0 && <optgroup label="年份">{years.map(([k, n]) =>
          <option key={k} value={'year:' + k}>{k} · {n} 篇</option>)}</optgroup>}
        <optgroup label="方法关键词">{Object.keys(brief.method_mentions).map(k => <option key={k} value={'tag:' + k}>{k}</option>)}</optgroup>
      </select>
    </div>
    {selected && <div className="yb-insight">
      <b>{selected.question}</b> {selected.reason}
      {!!selected.queries?.length && <p>检索词 {selected.queries.join(' / ')}</p>}
    </div>}
    {rows.length > 0 ? <>
      <p className="yb-caption">{hasCells ? '点击摘录查看上下文。空白项表示本次未提取到对应摘录。' : '本轮没有可对照的摘录，可逐篇查看已有材料。'}</p>
      <div className="yb-scroll"><table className={'yb-table ' + (hasCells ? 'yb-table-wide' : '')}>
        <thead><tr><th>文献与年份</th>{hasCells && fields.map(k => <th key={k}>{fieldNames[k]}</th>)}</tr></thead>
        <tbody>{rows.map(({paper, index, ids, tags, used, entries, representative}) => <tr key={index}>
          <th scope="row">
            <span className="yb-micro">{'[' + (index + 1) + '] '}{paper.year || '年份未知'} {used ? '已引用' : '未引用'}</span>
            <b>{paper.title}</b>
            {representative && <details className="yb-choice">
              <summary>代表文献 · 查看选取依据</summary>
              <span>{representative.pinned ? '保留已获支持的出处。' : ''}
                {representative.sections.length ? '匹配章节 ' + brief.sections.filter(s => representative.sections.includes(s.id))
                  .map(s => s.title).join('、') : '补充可读材料'}
                {!!representative.new_methods.length && '。增加关键词 ' + representative.new_methods.join('、')}</span>
            </details>}
            {!!tags.length && <p className="yb-caption">{tags.join(' · ')}</p>}
            <div className="yb-source-list">
              {ids.map((eid, j) => <button className="yb-link" key={eid} onClick={() => source(eid)}>
                {levelNames[data.evidenceLedger?.[eid]?.evidence_level || ''] || '查看材料'}{ids.length > 1 ? ' ' + (j + 1) : ''}</button>)}
            </div>
          </th>
          {hasCells && fields.map(k => {
            const matches = entries.filter(e => e.cells[k])
            return <td key={k} data-field={fieldNames[k]}>{matches.length ? matches.map(e =>
              <button className="yb-cell" key={e.evidence_id} onClick={() => source(e.evidence_id, e.cells[k]?.excerpt, e.cells[k])}>
                {entries.length > 1 && <span className="yb-caption">片段 {ids.indexOf(e.evidence_id) + 1} · </span>}
                {e.cells[k]?.excerpt}</button>) : <span className="yb-muted">未提取</span>}</td>
          })}
        </tr>)}</tbody>
      </table></div>
    </> : <div className="yb-empty">{brief.sources ? <>筛选范围内没有文献。 <button className="yb-link"
      onClick={() => { setQuery(''); setFilter('all') }}>查看全部</button></> : '当前还没有检索结果。'}</div>}
  </section>
}

function Draft({ draft, data, label, recheck }: {
  draft?: DraftExcerpt; data: ScienceResearchData; label: string; recheck?: string
}) {
  return <div className={'yb-snapshot ' + (recheck ? 'after' : 'before')}>
    <div className="yb-heading"><b>{label}</b>{draft && <Verdict status={recheck || draft.status} />}</div>
    {draft ? <>
      <p className="yb-claim">{draft.text}</p>
      {draft.sources.map((item, i) => <div key={i}>
        <span className="yb-caption">{data.evidenceLedger?.[item.evidence_id]?.title || '引用 ' + (i + 1)}
          {item.version != null && ' · v' + item.version}</span>
        <blockquote>{item.excerpt || '仅保存了材料编号'}</blockquote>
      </div>)}
      {draft.reason && <p className="yb-reason">{draft.reason}</p>}
    </> : <p>这一项在上版中没有对应正文。</p>}
  </div>
}

const origins: Record<string, string> = { same_evidence: '原片段的其他位置', chapter: '同章材料', corpus: '其他已取材料' }

function Alternatives({ item }: {item: RevisionRecord}) {
  if (!item.candidates.some(c => c.excerpt)) return null
  return <details className="yb-options">
    <summary>查看当轮候选摘录 · {item.candidates.length} 条</summary>
    <p className="yb-caption">按问题子句、方法名称和实验条件寻找原文位置。候选只供修订参考，选用后还要重新审核。</p>
    {item.candidates.map(c => {
      const used = item.change !== 'unchanged' && item.after.sources.some(s =>
        s.evidence_id === c.evidence_id && s.quote_id === c.quote_id)
      return <div className="yb-option" key={c.quote_id}>
        <div className="yb-heading"><b>{c.title}</b>
          <Tag tone={used ? 'good' : ''}>{used ? '修订采用' : origins[c.origin] || '其他材料'}</Tag></div>
        <p>{c.excerpt}</p>
      </div>
    })}
  </details>
}

function Revision({ data, brief, item }: Props & {item: RevisionRecord}) {
  const chapter = brief.sections.find(s => s.id === item.section_id)
  return <div>
    <div className="yb-heading"><h3>{actions[item.action] || '定向修订'}</h3>
      <span className="yb-caption">{chapter?.title} · {revisionNames[item.change]}</span></div>
    <div className="yb-pills">
      {item.signals.map(signal => <Tag key={signal}>{signalNames[signal] || signal}</Tag>)}
      {item.candidates.length > 0 && <span className="yb-caption">向写作端提供 {item.candidates.length} 条候选摘录，改后重新核验</span>}
    </div>
    <div className="yb-pair">
      <Draft draft={item.before} data={data} label="修改前" />
      <Draft draft={item.after} data={data} label={item.change === 'unchanged' ? '保留稿' : '修改后'} recheck={item.recheck} />
    </div>
    <Alternatives item={item} key={item.claim_id + item.iteration} />
    {item.rejection && <p className="yb-insight">{rejected[item.rejection] || '修改未通过校验，保留原稿。'}</p>}
    <p className="yb-caption yb-footnote">{item.change === 'citation' ? '正文未改动。请比较两段引用原文。' : ''}
      此处保留当轮记录，当前版本的原文入口见下方逐条核验。</p>
  </div>
}

function Citations({ claim, data, source, replay }: {claim: Claim} & WithSource) {
  const cited = new Set(claim.evidence_ids)
  const linked = new Set(claim.evidence_links?.map(link => link.evidence_id))
  return <div className="yb-citations">
    {claim.evidence_links?.map((link, i) => {
      const eid = link.evidence_id
      if (!cited.has(eid)) return null
      if (!passageMatches(data.evidenceLedger?.[eid], link, link.quote)) {
        return <p className="yb-caption" key={i}>所引材料或摘录与当前版本不符，请重新核对来源。</p>
      }
      const quote = link.quote || link.selected_row_text
      return <div key={i}>
        <button className="yb-evidence" onClick={() => source(eid, quote, link)}>
          <span className="yb-micro"><Icon name="book" size={14} />{data.evidenceLedger?.[eid]?.title || '来源 ' + (i + 1)}</span>
          {quote && <span>{quote}</span>}
        </button>
        {!replay && data.evidenceLedger?.[eid]?.document_id && <a className="yb-link"
          href={'#claim-evidence:' + encodeURIComponent(claim.claim_id) + ':' + i}>定位文档原文</a>}
      </div>
    })}
    {claim.evidence_ids.filter(id => !linked.has(id)).map(id =>
      <button key={id} className="yb-evidence" onClick={() => source(id)}><Icon name="book" />
        {data.evidenceLedger?.[id]?.title || '查看材料'}</button>)}
    {!cited.size && <span className="yb-caption">本条没有关联来源。</span>}
  </div>
}

const relations: Record<string, string> = { supports: '支持', contradicts: '冲突', insufficient: '不足', unreadable: '不可读' }
function ClaimRow({ claim, index, ...props }: {claim: Claim; index: number} & WithSource) {
  const { data, brief } = props
  const review = claimReview(claim, data.claimVerification)
  const status = review.status === 'supported' && citationMismatch(claim, data) ? 'unverified' : review.status
  const details = status !== 'pending' ? claim.review_details ?? data.claimVerification?.results?.find(r => r.claim_id === claim.claim_id) : undefined
  const subchecks = [...(details?.assertion_checks || []).map(x => ({...x, subject: '子句', value: x.text})),
    ...(details?.location_checks || []).map(x => ({...x, subject: '引用位置', value: x.excerpt}))]
  return <details className="yb-item">
    <summary><span className="yb-num">{String(index + 1).padStart(2, '0')}</span>
      <span className="yb-grow">{claim.claim_text}</span><Verdict status={status} /><Icon name="arrow" size={14} /></summary>
    <div className="yb-item-content">
      <div className="yb-pills">{(brief.signals[claim.claim_id] || []).map(s => <Tag key={s}>{signalNames[s] || s}</Tag>)}
        <span className="yb-caption">标记用于提示风险，判定来自逐条核验。</span></div>
      {review.reason && <p>{review.reason}</p>}
      {subchecks.map((part, i) => <p key={i} className="yb-checkline">
        <b>{part.subject} · {relations[part.relation]}</b> {part.value} {part.reason}</p>)}
      <Citations {...props} claim={claim} />
    </div>
  </details>
}

function Audit(props: WithSource) {
  const { data, brief } = props
  const [choice, choose] = useState(0)
  const [issuesOnly, showIssues] = useState(false)
  const selected = brief.revisions[choice] || brief.revisions[0]
  const claims = data.claims || []
  const shown = claims.map((claim, index) => ({claim, index})).filter(({claim}) =>
    !issuesOnly || claim.verification_status !== 'supported' || citationMismatch(claim, data))
  return <div className="yb-stack">
    {selected && <section className="yb-card">
      <div className="yb-audit">
        <div className="yb-changes">
          <h3>修订记录 <small>{brief.revisions.length}</small></h3>
          {brief.revisions.map((event, i) => <button aria-pressed={event === selected} key={i}
            onClick={() => choose(i)}><span className="yb-micro">第 {event.iteration} 轮 {revisionNames[event.change]}</span>
            <b>{event.before?.text || event.after.text}</b></button>)}
          {!!brief.omitted_revisions && <small>较早的 {brief.omitted_revisions} 项记录已省略</small>}
        </div>
        <Revision {...props} item={selected} />
      </div>
    </section>}
    <section className="yb-card">
      <div className="yb-heading"><h3>当前稿逐条核验 <small>{shown.length} / {claims.length}</small></h3>
        <label className="yb-checkbox"><input type="checkbox" checked={issuesOnly} onChange={e => showIssues(e.target.checked)} />只看待处理</label></div>
      {shown.map(({claim,index}) => <ClaimRow key={claim.claim_id} claim={claim} index={index} {...props} />)}
      {!shown.length && <p className="yb-caption">{claims.length ? '当前没有待处理声明。整稿仍需通过任务覆盖检查。' : '尚未生成可核验的声明。'}</p>}
    </section>
  </div>
}

function Article(props: WithSource) {
  const { data, brief, report } = props
  const target = brief.writing.target_chars
  return <section className="yb-card yb-article">
    <div className="yb-heading"><h3>综述正文</h3><span className="yb-caption">{brief.body_chars} 字符
      {target && ' · 目标约 ' + target.join('–') + ' 字'} · 展开段落查看依据</span></div>
    {brief.sections.map((s, i) => {
      const claims = data.claims?.filter(c => c.section_id === s.id) || []
      return <div key={s.id}>
        <h2><span className="yb-num">{String(i + 1).padStart(2, '0')}</span> {s.title}</h2>
        {!claims.length && <p className="yb-caption">本章暂无可展示的正文。</p>}
        {claims.map(claim => <details className="yb-paragraph" key={claim.claim_id}>
          <summary>{claim.claim_text}
            <span className="yb-ref">{claimSourceIds(claim, data).map(k => '[' + k + ']').join(' ') || '暂无出处'}</span>
            {claim.verification_status !== 'supported' ? <Verdict status={claim.verification_status || 'pending'} />
              : citationMismatch(claim, data) && <Verdict status="unverified" />}
          </summary>
          <Citations {...props} claim={claim} />
        </details>)}
      </div>
    })}
    {!!brief.limitations.length && <><h3>材料局限</h3>
      {brief.limitations.map((value, i) => <p key={i}>{value}</p>)}</>}
    {!!data.papers?.length && <><h3>纳入文献</h3>{data.papers.map((paper, i) =>
      <p key={i} className="yb-cite">[{i + 1}] {paper.title} {paper.year} {paper.doi}</p>)}</>}
    {!data.claims?.length && report && <div className="yb-raw">{report}</div>}
  </section>
}

function download(data: ScienceResearchData, brief: ResearchBrief, replay: boolean) {
  const file = new Blob([exportStudy(data, brief, replay)], {type: 'text/markdown;charset=utf-8'})
  const url = URL.createObjectURL(file)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = (replay ? '雅意-模拟回放-' : '雅意-') + boardStatus(data, brief).title + '.md'
  anchor.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 10000)
}

const tabs = [
  ['overview', '研究概览', 'layers'], ['papers', '文献对照', 'book'],
  ['audit', '审核与修订', 'check'], ['article', '综述正文', 'report'],
] as const

export default function ResearchBoard(props: Props) {
  const { data, brief, replay } = props
  const [page, select] = useState<Page>('overview')
  const [filter, setFilter] = useState('all')
  const [visible, open] = useState<{id: string; quote?: string; pointer?: Pointer}>()
  const source: SelectSource = (id, quote, pointer) => open({id, quote, pointer})
  const status = boardStatus(data, brief)
  const navRef = useRef<HTMLElement>(null)
  function nav(next: Page, value?: string) {
    if (next === 'papers') setFilter(value || 'all')
    select(next)
    if ((navRef.current?.getBoundingClientRect().top || 0) < 0) navRef.current?.scrollIntoView({block: 'start'})
  }
  const stop = data.stopReason && stopNames[data.stopReason]
  const alert = !status.verified && (!status.waiting || brief.gaps.length > 0)
  return <div className="yb-root">
    <div className="yb-hero">
      <div className="yb-heading"><span className="yb-micro">{scopeNames[brief.scope]} / {brief.sections.length} 章
        {brief.writing.representative_limit && ' / 正文最多 ' + brief.writing.representative_limit + ' 篇代表文献'}</span>
        <Tag tone={status.verified ? 'good' : status.waiting ? '' : 'warn'}><Icon name={status.verified ? 'ok' : status.waiting ? 'dot' : 'warn'} size={14} />{status.title}</Tag></div>
      <h1>{brief.writing.title || brief.query || '科研工作台'}</h1>
      {brief.writing.title && <p className="yb-query">{brief.query}</p>}
    </div>
    {alert && <div className="yb-notice" role="status"><Icon name="warn" /><div>
      <strong>{brief.gaps.length ? '尚未回答的问题' : status.title}</strong>
      {brief.gaps.map((gap, i) => <p key={i}>{gap}</p>)}
      {stop && <p>{stop}</p>}
      {!stop && !brief.gaps.length && <p>声明支持与请求覆盖尚未同时确认，请核对后使用。</p>}
    </div></div>}
    <nav className="yb-nav" ref={navRef} aria-label="研究结果">
      <div>{tabs.map(([id, label, icon]) => <button key={id} aria-current={page === id ? 'page' : undefined} onClick={() => nav(id)}>
        <Icon name={icon} />{label}</button>)}</div>
      {!!data.claims?.length && <button className="yb-export" onClick={() => download(data, brief, !!replay)}>
        <Icon name="download" size={16} />导出记录</button>}
    </nav>
    {page === 'overview' && <Overview {...props} nav={nav} />}
    {page === 'papers' && <Papers {...props} source={source} filter={filter} setFilter={setFilter} />}
    {page === 'audit' && <Audit {...props} source={source} />}
    {page === 'article' && <Article {...props} source={source} />}
    {visible && <SourceSheet data={data} {...visible} onClose={() => open(undefined)} />}
  </div>
}
