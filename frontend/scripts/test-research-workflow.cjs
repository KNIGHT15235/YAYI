// Offline behavioral checks of the actual TypeScript helpers used by the UI.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const Module = require('node:module')
const ts = require('typescript')
const root = path.resolve(__dirname, '..')
function load(relative) {
  const filename = path.join(root, relative)
  const code = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText
  const loaded = new Module(filename, module)
  loaded.filename = filename
  loaded.paths = Module._nodeModulePaths(path.dirname(filename))
  const nativeRequire = loaded.require.bind(loaded)
  loaded.require = id => id === '@/api/research-types' ? load('src/api/research-types.ts') : nativeRequire(id)
  loaded._compile(code, filename)
  return loaded.exports
}
let count = 0
function test(name, run) { run(); count += 1; console.log(`PASS ${name}`) }
const { ResearchStreamScope } = load('src/utils/research-stream.ts')
const { locatorWindow } = load('src/utils/document-locator.ts')

test('large locator lists initially show four without losing source data', () => {
  const locators = Object.freeze(Array.from({ length: 52 }, (_, index) => Object.freeze({ page: index + 1, bbox: [1, 2, 3, 4] })))
  const collapsed = locatorWindow(locators)
  assert.equal(collapsed.total, 52)
  assert.equal(collapsed.visible.length, 4)
  assert.equal(collapsed.hidden, 48)
  assert.equal(collapsed.visible[0], locators[0])
  assert.equal(locators.length, 52)
  assert.deepEqual(locators[51].bbox, [1, 2, 3, 4])
})

test('expand and collapse restore all exact locator objects in source order', () => {
  const locators = Array.from({ length: 52 }, (_, index) => ({ page: index + 1, row_index: index }))
  const expanded = locatorWindow(locators, true)
  assert.equal(expanded.visible, locators)
  assert.equal(expanded.hidden, 0)
  assert.equal(expanded.visible[51], locators[51])
  assert.deepEqual(locatorWindow(locators, false).visible, locators.slice(0, 4))
})

test('empty and short locator lists do not require an expand control', () => {
  assert.deepEqual(locatorWindow(undefined), { visible: [], total: 0, hidden: 0 })
  assert.deepEqual(locatorWindow([]), { visible: [], total: 0, hidden: 0 })
  assert.equal(locatorWindow([{ page: 1 }, { page: 2 }]).hidden, 0)
})

test('new session aborts and rejects old SSE', () => {
  const scope = new ResearchStreamScope()
  const old = scope.begin('A'); const current = scope.begin('B')
  assert.equal(old.controller.signal.aborted, true)
  assert.equal(scope.accepts(old, 'A'), false)
  assert.equal(scope.accepts(current, 'B'), true)
  assert.equal(scope.accepts(current, 'A'), false)
})
test('reconnecting rejects previous connection generation', () => {
  const scope = new ResearchStreamScope()
  const old = scope.begin('A'); const current = scope.begin('A')
  assert.equal(scope.accepts(old), false)
  assert.equal(scope.accepts(current), true)
  scope.close(); assert.equal(scope.accepts(current), false)
})
const { upsertResearchStep, completeSupplementarySearch, revisionPresentation, reviewPresentation, withQualityReviewNotice, restoredStepStatus, acceptedResumeCheckpoint, checkpointKnowledgeBase, checkpointSearchSelection } = load('src/pages/chat/shared.ts')

test('durable supplementary search to Analysis transition closes only that running step', () => {
  const searching = { type: 'searching', status: 'completed', subtitle: '已检索' }
  const supplement = { type: 're_researching', status: 'running', subtitle: '执行 re_researching...', stats: { resultsCount: 20 } }
  const unrelated = { type: 'reviewing', status: 'running', subtitle: '审核中' }
  const next = completeSupplementarySearch([searching, supplement, unrelated], 'analyzing')
  assert.equal(next[0], searching)
  assert.equal(next[1].status, 'completed')
  assert.equal(next[1].subtitle, '')
  assert.equal(next[1].stats, supplement.stats)
  assert.equal(next[2], unrelated)
  assert.equal(supplement.status, 'running')
})

test('supplementary transition does not invent progress or erase paused or failed states', () => {
  const running = [{ type: 're_researching', status: 'running' }]
  for (const phase of [undefined, 'searching', 're_researching', 'writing', 'completed']) {
    assert.equal(completeSupplementarySearch(running, phase), running)
  }
  for (const status of ['paused', 'failed', 'completed', 'pending']) {
    const previous = [{ type: 're_researching', status, subtitle: '保留原因' }]
    assert.equal(completeSupplementarySearch(previous, 'analyzing'), previous)
  }
  const noSupplement = [{ type: 'analyzing', status: 'running' }]
  assert.equal(completeSupplementarySearch(noSupplement, 'analyzing'), noSupplement)
})

test('old connection Analysis event cannot complete the current supplementary step', () => {
  const scope = new ResearchStreamScope()
  const old = scope.begin('A')
  const current = scope.begin('A')
  const previous = [{ type: 're_researching', status: 'running' }]
  const apply = ticket => scope.accepts(ticket, 'A') ? completeSupplementarySearch(previous, 'analyzing') : previous
  assert.equal(apply(old), previous)
  assert.equal(apply(current)[0].status, 'completed')
  scope.begin('B')
  assert.equal(apply(current), previous)
})

test('new accepted phase restarts an existing step without changing unrelated history', () => {
  for (const status of ['paused', 'failed', 'completed']) {
    const history = { type: 'planning', status: 'completed' }
    const previous = { type: 'revising', status, subtitle: '已暂停', stats: { wordCount: 100 } }
    const next = upsertResearchStep([history, previous], { type: 'revising', status: 'running', subtitle: '执行 revising...' })
    assert.equal(next.length, 2)
    assert.equal(next[0], history)
    assert.equal(next[1].status, 'running')
    assert.equal(next[1].subtitle, '执行 revising...')
    assert.equal(next[1].stats, previous.stats)
    assert.equal(previous.status, status)
    assert.equal(previous.subtitle, '已暂停')
  }
})

test('step progress replaces obsolete pause text and new steps append once', () => {
  const previous = [{ type: 'revising', status: 'paused', subtitle: '已暂停并保存检查点' }]
  const running = upsertResearchStep(previous, { type: 'revising', status: 'running', subtitle: '' })
  assert.equal(running[0].subtitle, '')
  const reviewing = { type: 'reviewing', status: 'running', subtitle: '审核中' }
  assert.deepEqual(upsertResearchStep(running, reviewing), [...running, reviewing])
})

test('stale connection cannot restart a paused research step', () => {
  const scope = new ResearchStreamScope()
  const old = scope.begin('A')
  const current = scope.begin('B')
  const previous = [{ type: 'revising', status: 'paused', subtitle: '已暂停' }]
  const update = (ticket, session) => scope.accepts(ticket, session)
    ? upsertResearchStep(previous, { type: 'revising', status: 'running', subtitle: '' }) : previous
  assert.equal(update(old, 'A'), previous)
  assert.equal(update(current, 'A'), previous)
  assert.equal(update(current, 'B')[0].status, 'running')
})

test('revision counts distinguish missing telemetry from a confirmed zero', () => {
  for (const unknown of [undefined, null, '3', -1, 1.5, NaN, Infinity]) {
    assert.equal(revisionPresentation(unknown), '📝 修订阶段结束，等待复核')
    assert.doesNotMatch(revisionPresentation(unknown), /0 处/)
  }
  assert.match(revisionPresentation(0), /共 0 处修改/)
  assert.match(revisionPresentation(3), /共 3 处修改/)
})

test('accepted resume updates execution without fabricating quality or mutating saved result', () => {
  const checkpoint = { session_id: 'A', status: 'failed', error_message: 'old failure', state_json: { review_verdict: 'not_reviewed' } }
  const next = acceptedResumeCheckpoint(checkpoint, 'A')
  assert.equal(next.status, 'running')
  assert.equal(next.error_message, null)
  assert.equal(next.state_json.review_verdict, 'not_reviewed')
  assert.equal(checkpoint.status, 'failed')
})

test('resume confirmation cannot mark another session running', () => {
  const checkpoint = { session_id: 'B', status: 'paused' }
  assert.equal(acceptedResumeCheckpoint(checkpoint, 'A'), checkpoint)
  assert.equal(acceptedResumeCheckpoint(null, 'A'), null)
})

test('restored knowledge selector requires current session and server-bound local identity', () => {
  const checkpoint = { session_id: 'A', state_json: { search_local: true, kb_name: 'owned', knowledge_base_id: 'kb-id' } }
  assert.deepEqual(checkpointKnowledgeBase(checkpoint, 'A'), { name: 'owned', id: 'kb-id' })
  assert.equal(checkpointKnowledgeBase(checkpoint, 'B'), null)
  assert.equal(checkpointKnowledgeBase({ ...checkpoint, state_json: { search_local: true, kb_name: 'unbound' } }, 'A'), null)
  assert.equal(checkpointKnowledgeBase({ ...checkpoint, state_json: { ...checkpoint.state_json, search_local: false } }, 'A'), null)
})

test('switching from local A to nonlocal B clears inherited knowledge selection', () => {
  const b = { session_id: 'B', state_json: { search_local: false, search_web: false, kb_name: 'obsolete' } }
  assert.deepEqual(checkpointSearchSelection(b, 'B'), { modes: [], knowledgeBase: null })
  assert.deepEqual(checkpointSearchSelection({ ...b, state_json: { search_local: false, search_web: true } }, 'B'),
    { modes: ['web'], knowledgeBase: null })
  assert.equal(checkpointSearchSelection(b, 'A'), null)
})

test('new research and preupload sessions both persist deepsearch classification', () => {
  const filename = path.join(root, 'src/pages/chat/newchat.tsx')
  const source = ts.createSourceFile(filename, fs.readFileSync(filename, 'utf8'), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  let creates = 0
  function visit(node) {
    if (ts.isCallExpression(node) && node.expression.getText(source) === 'api.session.createSession') {
      creates += 1
      const argument = node.arguments[0]
      assert.ok(ts.isObjectLiteralExpression(argument))
      const type = argument.properties.find(property => property.name?.getText(source) === 'session_type')
      assert.equal(type?.initializer?.text, 'deepsearch')
    }
    ts.forEachChild(node, visit)
  }
  visit(source)
  assert.equal(creates, 2)
})

test('completed task does not turn failed or pending stages green', () => {
  assert.equal(restoredStepStatus({ type: 'analyzing', status: 'failed' }, { status: 'completed' }), 'failed')
  assert.equal(restoredStepStatus({ type: 'writing', status: 'pending' }, { status: 'completed' }), 'pending')
  assert.equal(restoredStepStatus({ type: 'writing' }, { status: 'completed' }), 'pending')
})
test('legacy provider failures override incorrect completed telemetry', () => {
  assert.equal(restoredStepStatus({ type: 'analyzing', status: 'completed' }, { status: 'completed', state_json: { stop_reason: 'analysis_unavailable' } }), 'failed')
  assert.equal(restoredStepStatus({ type: 'reviewing', status: 'completed' }, { status: 'completed', state_json: { stop_reason: 'review_unavailable' } }), 'failed')
})
test('paused and failed checkpoints restore active step status', () => {
  assert.equal(restoredStepStatus({ type: 'writing', status: 'running' }, { status: 'paused' }), 'paused')
  assert.equal(restoredStepStatus({ type: 'writing', status: 'running' }, { status: 'failed' }), 'failed')
})
test('numeric score does not imply approval', () => {
  assert.equal(reviewPresentation({ quality_score: 9, quality_review_status: 'confirmed' }).passed, false)
  assert.equal(reviewPresentation({ quality_score: 9, review_verdict: 'needs_revision' }).passed, false)
})
test('confirmed but failed report has warning', () => {
  assert.match(withQualityReviewNotice('report', { quality_score: 9, quality_review_status: 'confirmed', review_verdict: 'needs_revision' }), /审核未通过/)
})
test('unconfirmed and approved results differ', () => {
  assert.match(withQualityReviewNotice('report', { quality_score: null, quality_review_status: 'unconfirmed' }), /待确认/)
  assert.equal(withQualityReviewNotice('report', { quality_score: 9, review_verdict: 'pass', outcome: 'passed' }), 'report')
})
test('server quality summary is not duplicated', () => {
  const report = '<!-- research-quality-summary --> report'
  assert.equal(withQualityReviewNotice(report, { quality_score: null }), report)
})
const { resolveClaimEvidence, mergeScienceData, resolveLocalDocumentSource, claimReview, readScienceData, manualReviewProgress } = load('src/api/research-types.ts')
test('manual review keeps edit and support counts independent without saving checkpoint baselines', () => {
  const claims = [{ claim_id: 'b', verification_status: 'supported' }, { claim_id: 'a', verification_status: 'insufficient' }]
  const targets = [
    { claim_id: 'a', status: 'changed', verification_status: 'insufficient', baseline_text: 'private', baseline_hash: 'secret' },
    { claim_id: 'b', status: 'unchanged', verification_status: 'supported', citations_changed: true },
  ]
  const before = readScienceData({ claims, outcome: 'completed_with_warnings', review_verdict: 'unconfirmed',
    manual_review_request: { notes: 'private', targets, applied: false, revision_events: ['secret'] } })
  assert.doesNotMatch(JSON.stringify(before), /private|secret|notes|baseline|revision_events/)
  const progress = manualReviewProgress(before)
  assert.equal(progress.changed, 1)
  assert.equal(progress.supported, 1)
  assert.equal(progress.targets[0].label, '正文已修改')
  assert.equal(progress.targets[1].id, 'b')
  assert.equal(progress.targets[1].label, '仅更新出处')
  assert.equal(progress.verdict, '整稿审核待确认')
  assert.equal(manualReviewProgress(mergeScienceData(before, { content: 'draft' })).changed, 1)
  assert.equal(manualReviewProgress(readScienceData({ claims })), undefined)
})
test('manual revision events replace stale approval and distinguish a full report failure', () => {
  const manual_review = { applied: true, targets: [{ claim_id: 'a', status: 'changed', verification_status: 'supported' }] }
  const claims = [{ claim_id: 'a', verification_status: 'supported' }]
  const passed = readScienceData({ claims, manual_review, outcome: 'passed', review_verdict: 'pass' })
  assert.equal(manualReviewProgress(passed).verdict, '整稿审核通过')
  const stale = mergeScienceData(passed, { claims: [...claims, { claim_id: 'b', verification_status: 'unverified' }] })
  assert.equal(manualReviewProgress(stale).passed, false)
  assert.equal(manualReviewProgress(mergeScienceData(passed, { evidence_assessment: { sufficient: false } })).passed, false)
  const pending = mergeScienceData(passed, { claims: [{ claim_id: 'a', verification_status: 'pending' }] })
  assert.equal(manualReviewProgress(pending).supported, 0)
  assert.equal(manualReviewProgress(pending).passed, false)
  const failed = mergeScienceData(pending, { claims, manual_review, outcome: 'completed_with_warnings', review_verdict: 'needs_revision' })
  assert.equal(manualReviewProgress(failed).supported, 1)
  assert.equal(manualReviewProgress(failed).verdict, '整稿仍需修订')
  const missing = manualReviewProgress(mergeScienceData(passed, { claims: [] }))
  assert.equal(missing.targets[0].missing, true)
  assert.equal(missing.passed, false)
})
test('flags exact selected line and unsupported clause, preserving version scope', () => {
  const claim = { claim_id: 'c:a', verification_status: 'insufficient', evidence_ids: ['e'],
    evidence_links: [{ evidence_id: 'e' }], review_details: {
      assertion_checks: [{ relation: 'supports' }, { relation: 'insufficient', text: 'universally best', reason: 'scope' }],
      location_checks: [{ relation: 'insufficient', location_id: 'L1', evidence_id: 'e', excerpt: 'B=90', reason: 'wrong row' }]
    } }
  const { flags } = claimReview(claim)
  assert.equal(flags.length, 2)
  assert.equal(flags[0].text, 'universally best')
  assert.equal(resolveClaimEvidence(flags[1].href, {claims: [claim], evidenceLedger: { e: { title: 'Paper' } }}).claim, claim)
  assert.equal(claimReview({...claim, evidence_links: [{ evidence_id: 'different' }]}).flags[1].href, undefined)
})
test('pending revision supersedes saved verdict even when claim id was preserved', () => {
  const current = { claim_id: 'c', verification_status: 'pending', reason: 'review in progress' }
  const result = claimReview(current, { results: [{ claim_id: 'c', status: 'supported', reason: 'obsolete' }] })
  assert.deepEqual(result, { status: 'pending', reason: 'review in progress', flags: [] })
  assert.equal(claimReview({claim_id: 'legacy'}, {results: [{claim_id: 'legacy',status: 'supported'}]}).status, 'supported')
})
const data = { claims: [{ claim_id: 'claim:a', claim_text: 'result', evidence_ids: ['ev1'], evidence_links: [{ evidence_id: 'ev1', asset_id: 'table1', document_version: 1, quote: '91' }] }], evidenceLedger: { ev1: { title: 'Paper', document_version: 1 } } }

test('report_draft claims synchronize with the same resumed message evidence snapshot', () => {
  const before = { evidenceLedger: data.evidenceLedger, claims: [] }
  const after = mergeScienceData(before, { content: '[source](#claim-evidence:claim%3Aa:0)', claims: data.claims })
  assert.equal(resolveClaimEvidence('#claim-evidence:claim%3Aa:0', after).link.asset_id, 'table1')
  assert.equal(after.evidenceLedger, before.evidenceLedger)
  assert.equal(before.claims.length, 0)
})

test('revision replaces claim identities without borrowing claims from another report', () => {
  const after = mergeScienceData(data, { claims: [{ ...data.claims[0], claim_id: 'claim:revised' }] })
  assert.equal(resolveClaimEvidence('#claim-evidence:claim%3Aa:0', after), undefined)
  assert.ok(resolveClaimEvidence('#claim-evidence:claim%3Arevised:0', after))
  assert.ok(resolveClaimEvidence('#claim-evidence:claim%3Aa:0', data))
  assert.equal(resolveClaimEvidence('#claim-evidence:claim%3Aa:0', mergeScienceData(data, { claims: [] })), undefined)
})

test('legacy local source links resolve only saved, versioned report identities', () => {
  const kb = '11111111-1111-1111-1111-111111111111', doc = '22222222-2222-2222-2222-222222222222'
  const href = `/knowledge-bases/${kb}/documents/${doc}/download`
  const source = { title: 'owned', knowledge_base_id: kb, document_id: doc, document_version: 'v1' }
  const snapshot = { evidenceLedger: { ev1: source } }
  assert.equal(resolveLocalDocumentSource(href, snapshot), source)
  for (const unsafe of [href + '?token=secret', href + '#page=1', 'https://example.com' + href, '//example.com' + href,
    href.replace(doc, '33333333-3333-3333-3333-333333333333')]) assert.equal(resolveLocalDocumentSource(unsafe, snapshot), undefined)
  assert.equal(resolveLocalDocumentSource(href, { evidenceLedger: {} }), undefined)
  assert.equal(resolveLocalDocumentSource(href, { evidenceLedger: { ev1: { ...source, document_version: undefined } } }), undefined)
  assert.equal(resolveLocalDocumentSource(href, { evidenceLedger: { ev1: source, ev2: { ...source, document_version: 'v2' } } }), undefined)
})
test('citation is scoped to displayed report snapshot', () => {
  const resolved = resolveClaimEvidence('#claim-evidence:claim%3Aa:0', data)
  assert.equal(resolved.link.asset_id, 'table1')
  assert.equal(resolved.link.document_version, 1)
  assert.equal(resolveClaimEvidence('#claim-evidence:claim%3Aa:0', { claims: [], evidenceLedger: {} }), undefined)
})
test('unknown, malformed, and unbound links are rejected', () => {
  for (const href of ['https://example.com', '#claim-evidence:%ZZ:0', '#claim-evidence:claim%3Aa:-1', '#claim-evidence:claim%3Aa:9']) assert.equal(resolveClaimEvidence(href, data), undefined)
  assert.equal(resolveClaimEvidence('#claim-evidence:claim%3Aa:0', { ...data, claims: [{ ...data.claims[0], evidence_ids: [] }] }), undefined)
})

const { boardStatus, selectPapers, selectedPassage, claimSourceIds, exportStudy } =
  load('src/pages/chat/component/research-detail/board-model.ts')
const study = {
  query: '请比较结果', writing: { title: '方法综述' }, scope: 'local', task_status: 'confirmed',
  gaps: [], limitations: ['受样本限制'], sources: 2, revisions: [],
  sections: [{ id: 's1', title: '实验', evidence_ids: ['a2'] }],
  paper_tags: { one: ['Transformer'], two: ['CNN'] }, comparisons: [
    { evidence_id: 'a1', cells: { method: { excerpt: '方法一', document_version: 1 } } },
    { evidence_id: 'a2', cells: { result: { excerpt: '正确引用', document_version: 2 } } },
  ],
}
const review = {
  researchBrief: study, reviewVerdict: 'pass', outcome: 'passed', evidenceAssessment: { sufficient: true },
  claimVerification: { total: 1, checked: 1, supported: 1 },
  claims: [{ claim_id: 'c', section_id: 's1', claim_text: '按同一条件比较。', verification_status: 'supported',
    evidence_ids: ['a2'], evidence_links: [{ evidence_id: 'a2', document_version: 2, quote: '正确引用' }] }],
  papers: [{ title: '模型 A', source_id: 'one', evidence_ids: ['a1', 'a2'], year: 2024 },
    { title: '模型 B', source_id: 'two', evidence_ids: ['b'], year: 2025 }],
  evidenceLedger: { a1: { title: '模型 A', document_version: 1 },
    a2: { title: '模型 A', document_version: 2, content: '正确引用', document_id: 'private-doc-uuid' },
    b: { title: '模型 B' } },
}

test('research brief survives resume and incremental updates without old claims overriding edits', () => {
  const restored = readScienceData({ research_brief: study, claims: review.claims })
  const next = mergeScienceData(restored, { claims: [] })
  assert.equal(next.researchBrief, study)
  assert.deepEqual(next.claims, [])
  assert.equal(mergeScienceData(restored, { research_brief: { ...study, sources: 3 } }).researchBrief.sources, 3)
})
test('board requires final scope, complete checks and a supported draft', () => {
  assert.equal(boardStatus(review, study).verified, true)
  for (const patch of [{ reviewVerdict: 'unconfirmed' }, { outcome: 'pending' }, { claims: [] },
    { claimVerification: { total: 1, checked: 0 } }, { evidenceAssessment: { sufficient: false } },
    { claims: [{...review.claims[0], verification_status: 'pending'}] }, { evidenceLedger: {} }]) {
    assert.equal(boardStatus({ ...review, ...patch }, study).verified, false)
  }
  assert.equal(boardStatus(review, { ...study, gaps: ['缺少跨区结果'] }).title, '任务有缺口')
  assert.equal(boardStatus(review, { ...study, task_status: 'unconfirmed' }).verified, false)
})
test('filters group fragments by paper and retain only material actually supplied to a chapter', () => {
  const match = (term, f) => selectPapers(review, study, term, f)
  assert.deepEqual(match('', 'cited').map(r => r.index), [0])
  assert.deepEqual(match('', 'unused').map(r => r.index), [1])
  assert.equal(match('transformer', 'year:2024').length, 1)
  assert.equal(match('不匹配', 'tag:Transformer').length, 0)
  assert.equal(match('', 'tag:CNN')[0].paper.title, '模型 B')
  assert.deepEqual(match('', 's1')[0].ids, ['a2'])
  assert.deepEqual(match('', 's1')[0].entries.map(r => r.evidence_id), ['a2'])
  assert.deepEqual(claimSourceIds({ evidence_ids: ['a1', 'a2'] }, review), [1])
})
test('original text highlighting distinguishes repeated rows and Python Unicode offsets', () => {
  const source = { title: '中文', content: '🎯数值 1\n数值 1', document_version: 1 }
  assert.equal(selectedPassage(source, '数值 1').index, -1)
  assert.equal(selectedPassage(source, '数值 1', { text_span: { start: 6, end: 10 } }).index, 7)
  assert.equal(selectedPassage(source, '数值 1', { text_span: [0, 4] }).index, -1)
  assert.equal(selectedPassage(source, '数值 1', { document_version: 2 }), undefined)
  assert.equal(selectedPassage({ ...source, assets: [{asset_id: 'row', content: '表中记录'}] },
    '记录', {asset_id: 'row'}).index, 2)
})
test('changed document versions cannot be opened as the old claim or shown as confirmed', () => {
  const stale = { ...review, evidenceLedger: { a2: { title: '模型 A', document_version: 3 } } }
  assert.equal(resolveClaimEvidence('#claim-evidence:c:0', stale), undefined)
  assert.equal(boardStatus(stale, study).verified, false)
  assert.equal(selectPapers(stale, study, '', 's1')[0].entries[0].cells.result, undefined)
  assert.ok(!exportStudy(stale, study, true).includes('正确引用'))
})
test('export retains scope warnings and before/after quotes without private paths or injected markup', () => {
  const changes = [{ change: 'citation', recheck: 'supported',
    before: { text: '保留的正文', reason: '指错位置', sources: [{ excerpt: '旧摘录' }] },
    after: { text: '保留的正文', sources: [{ excerpt: '正确引用' }] } }]
  const md = exportStudy(review, { ...study, query: '<img src=x> [bad](javascript:test)', gaps: ['缺少跨区结果'], revisions: changes }, true)
  for (const text of ['离线教学回放', '任务有缺口', '缺少跨区结果', '正确引用', '旧摘录', '指错位置', '〔1〕']) assert.ok(md.includes(text))
  for (const text of ['<img', '[bad](', 'private-doc-uuid', '#claim-evidence:', '整稿通过']) assert.ok(!md.includes(text))
  assert.ok(!exportStudy(review, study, false).includes('离线教学回放'))
})
test('representative filter keeps the selected document set separate from retrieved sources', () => {
  const limited = { ...study, writing: { representative_limit: 1 }, selection: [{ evidence_ids: ['a2'] }], cited_sources: 2 }
  assert.deepEqual(selectPapers(review, limited, '', 'selected').map(r => r.paper.title), ['模型 A'])
  assert.equal(boardStatus(review, limited).verified, false)
})
test('a reused version number cannot move a citation to a different paper, library or fragment', () => {
  for (const field of ['document_id', 'knowledge_base_id', 'chunk_id']) {
    const claim = review.claims[0]
    const source = { ...review, claims: [{...claim, evidence_links: [{...claim.evidence_links[0], [field]: 'earlier'}]}] }
    assert.equal(resolveClaimEvidence('#claim-evidence:c:0', source), undefined)
    assert.equal(boardStatus(source, study).verified, false)
  }
})
test('matrix identity belongs to the cited paper and the selected fragment', () => {
  for (const field of ['document_id', 'knowledge_base_id', 'chunk_id']) {
    const changed = {...study, comparisons: [{ evidence_id: 'a2', cells: {
      result: { excerpt: '正确引用', document_version: 2, [field]: 'other' },
    } }]}
    assert.equal(selectPapers(review, changed, '', 's1')[0].entries[0].cells.result, undefined)
  }
})
test('reused asset ids do not bind an earlier document version to a later table', () => {
  const row = {...review.evidenceLedger.a2, assets: [{asset_id: 'A', document_version: 3, content: '正确引用'}]}
  const first = review.claims[0]
  const link = {...first.evidence_links[0], asset_id: 'A'}
  const mixed = {...review, evidenceLedger: {a2: row}, claims: [{...first, evidence_links: [link]}]}
  assert.equal(resolveClaimEvidence('#claim-evidence:c:0', mixed), undefined)
  assert.equal(selectedPassage(row, link.quote, link), undefined)
  assert.equal(boardStatus(mixed, study).verified, false)
  const section = exportStudy(mixed, study, false).split('## 文献对照')[0]
  assert.ok(!section.includes(link.quote) && section.includes('引用待核对'))
})
test('stale spans prevent a passing status and do not export unrelated quotes', () => {
  const first = review.claims[0]
  const link = {...first.evidence_links[0], text_span: {start: 1, end: 5}}
  const stale = {...review, claims: [{...first, evidence_links: [link]}]}
  assert.equal(boardStatus(stale, study).verified, false)
  assert.ok(!exportStudy(stale, study, false).split('## 文献对照')[0].includes(link.quote))
  const changed = {...review, evidenceLedger: {a2: {...review.evidenceLedger.a2, content: '其他摘录'}}}
  assert.equal(selectPapers(changed, study, '', 's1')[0].entries[0].cells.result, undefined)
})
test('export separates paper excerpts and locates an asset on its own page', () => {
  const a2 = {...review.evidenceLedger.a2, locator: {page: 1},
    assets: [{asset_id: 'A', document_version: 2, content: '正确引用', locator: {page: 12}}]}
  const first = review.claims[0]
  const link = {...first.evidence_links[0], asset_id: 'A'}
  const source = {...review, evidenceLedger: {a2}, claims: [{...first, evidence_links: [link]}]}
  const md = exportStudy(source, study, false)
  assert.ok(md.split('## 文献对照')[0].includes('第 12 页 · 版本 2'))
  assert.ok(md.includes('**结果**　正确引用（第 1 页 · 版本 2）'))
  assert.ok(!md.includes('private-doc-uuid'))
})
test('unavailable review retains all pending warnings on export', () => {
  const pending = { ...review, claims: [{...review.claims[0], verification_status: 'unverified'}],
    outcome: 'completed_with_warnings', stopReason: 'review_unavailable' }
  const md = exportStudy(pending, study, true)
  for (const text of ['审核未完成', '未核验', '0/1', '重试']) assert.ok(md.includes(text))
})
// Optional build-to-client contract check. Exercise the real snapshot instead
// of just the handcrafted objects used to probe individual edge cases.
if (process.argv[2]) test('generated HTML replays pass, coverage gap and outage through the production view model', () => {
  const html = fs.readFileSync(process.argv[2], 'utf8')
  assert.ok(html.includes("connect-src 'none'") && !/<script[^>]*\ssrc=/i.test(html))
  const {records, exercises} = JSON.parse(html.split('id="yy-data">')[1].split('</script>')[0])
  assert.deepEqual(records.map(record => record.scenario), ['repaired', 'gap', 'unavailable'])
  const titles = ['整稿通过', '任务有缺口', '审核未完成']
  records.forEach((record, i) => {
    const snapshot = readScienceData(record)
    const brief = snapshot.researchBrief
    const verdict = boardStatus(snapshot, brief)
    assert.equal(verdict.title, titles[i])
    assert.equal(verdict.supported, i === 2 ? 0 : 6)
    const cells = selectPapers(snapshot, brief, '', brief.sections[1].id).flatMap(r => r.entries)
    const result = cells.find(c => c.cells.result?.excerpt.includes('84%'))
    assert.ok(result)
    const row = snapshot.evidenceLedger[result.evidence_id]
    const cell = result.cells.result
    const passage = selectedPassage(row, cell.excerpt, cell)
    assert.ok(passage.index >= 0 && passage.text.includes('80%'))
    const exported = exportStudy(snapshot, brief, true)
    assert.ok(exported.includes(titles[i]) && exported.includes('第 6 页 · 版本 1'))
    assert.ok(!exported.includes('synthetic-remote-sensing') && !exported.includes('fixture-trial'))
    if (!i) assert.ok(exported.includes('纠正引用') && exported.includes('修改正文'))
    if (i === 1) assert.ok(exported.includes(brief.gaps[0]))
  })
  if (exercises.length) {
    assert.equal(exercises.length, 3)
    for (const {rows, suggestion, target, trap} of exercises) {
      const [i, j] = target
      assert.notEqual(rows[i].cells[j].value, rows[trap[0]].cells[trap[1]].value)
      assert.ok(suggestion.rows.includes(rows[i].name))
      rows.forEach(row => row.cells.forEach(cell =>
        assert.equal(row.excerpt.slice(cell.start, cell.end), cell.value)))
    }
  }
})
console.log(`${count} frontend workflow checks passed`)
