import { useState } from 'react'
import { Icon } from '@/pages/chat/component/research-detail/research-board'

type Cell = { value: string; start: number; end: number }
type Row = {name: string; excerpt: string; offset: number; cells: Cell[]}
type Address = [number, number]
export type Exercise = {
  key: string; title: string; file: string; version: string; table: string; page: number; rank: number | null
  query: string; pages: number; label: string; scope: string; columns: string[]; rows: Row[]; unit: string
  question: string; note: string; target: Address; trap: Address
  suggestion: {action: string; rows: string[]}
}

function OriginalRow({ row, cell }: {row: Row; cell: Cell}) {
  return <div className="yd-row">
    <div className="yb-caption">本页提取文本中的字符位置 {row.offset + cell.start}–{row.offset + cell.end}，从 0 开始，右端不计</div>
    <p>{row.excerpt.slice(0, cell.start)}<mark>{row.excerpt.slice(cell.start, cell.end)}</mark>{row.excerpt.slice(cell.end)}</p>
  </div>
}

function Trial({ exercise, next, last }: {exercise: Exercise; next: () => void; last: boolean}) {
  const [address, choose] = useState<Address>()
  const [targetRow, targetCol] = exercise.target
  const [trapRow, trapCol] = exercise.trap
  const original = exercise.rows[trapRow].cells[trapCol].value
  const actual = exercise.rows[targetRow].cells[targetCol].value
  const correct = !!address && address[0] === targetRow && address[1] === targetCol
  const picked = address && exercise.rows[address[0]]
  const mismatches = address && [
    address[0] !== targetRow && '方法行',
    address[1] !== targetCol && (exercise.key === 'IAug' ? '训练数据比例' : '指标列'),
  ].filter(Boolean).join('和')
  return <div className="yb-columns yd-task">
    <section className="yb-card">
      <div className="yb-heading"><h3>待核对的说法</h3><span className="yb-tag warn">故意放入一处错引</span></div>
      <p className="yd-statement">{exercise.question} 为 <b>{original}{exercise.unit}</b>。</p>
      <p className="yb-caption">请在下表点选能回答这个问题的单元格，检查这句话是否需要改写。</p>
      <div className="yd-table-title">表 {exercise.table} 节选 · {exercise.scope}</div>
      <div className="yb-scroll"><table className="yd-measurements">
        <thead><tr><th>方法</th>{exercise.columns.map(name => <th key={name}>{name}</th>)}</tr></thead>
        <tbody>{exercise.rows.map((row, i) => <tr key={row.name}>
          <th scope="row">{row.name}</th>{row.cells.map((cell, j) => {
            const selected = address?.[0] === i && address[1] === j
            return <td key={j}><button aria-pressed={selected} aria-label={[row.name, exercise.columns[j], cell.value].join(' ')}
              className={selected ? correct ? 'right' : 'wrong' : ''} onClick={() => choose([i, j])}>{cell.value}</button></td>
          })}
        </tr>)}</tbody>
      </table></div>
      <div aria-live="polite">
        {address && picked ? <div className={'yd-verdict ' + (correct ? 'good' : '')}>
          <b><Icon name={correct ? 'ok' : 'warn'} /> {correct ? '位置正确，原说法需要更正' : '再核对' + mismatches}</b>
          {correct ? <>
            <p>{exercise.question} 为 <b>{actual}{exercise.unit}</b>。原句的 {original}{exercise.unit} 属于
              {exercise.rows[trapRow].name} 的 {exercise.columns[trapCol]}。</p><p>{exercise.note}</p>
          </> : <p>你选中的是 {picked.name} 的 {exercise.columns[address[1]]}，请按问题中的条件重新选取。</p>}
          <OriginalRow row={picked} cell={picked.cells[address[1]]} />
        </div> : <div className="yd-pending"><Icon name="check" /> 选取一个数值后，这里会展示它对应的 PDF 原文行。</div>}
      </div>
      <div className="yd-controls">
        <button className="yb-link" onClick={() => choose(undefined)}>清除选择</button>
        <button className="yd-next" onClick={next}>{last ? '返回第一题' : '下一题'}<Icon name="right" /></button>
      </div>
    </section>
    <aside className="yb-card yd-provenance">
      <span className="yb-micro"><Icon name="book" />本地原件 · 第 {exercise.page} 页 · 表 {exercise.table}</span>
      <h3>{exercise.title}</h3>
      <p className="yb-caption">{exercise.file}</p>
      <div className="yd-loc">文件指纹 <code>{exercise.version}</code></div>
      <h3>候选页怎么找到</h3>
      <p>构建时用项目的 BM25 对三篇论文的 {exercise.pages} 页文本检索。下方检索词未包含待核数字。</p>
      <code className="yd-query">{exercise.query}</code>
      <p>{exercise.rank ? '目标页在本次检索中排第 ' + exercise.rank + '。' : '检索没有召回目标页。'}排位只表示文本相关程度。</p>
      <details className="yd-explain">
        <summary>审核 Agent 提供了哪些候选行？</summary>
        <p>构建时先给错误单元格标上“定位存疑”，再由实际修订模块在本表节选中查找其他位置。只提供待核说法和错引，未提供正确答案。</p>
        <p>{exercise.suggestion.rows.length ? '候选行（按相关性排序） ' + exercise.suggestion.rows.join('、') : '没有匹配的候选行。'}</p>
        <p>候选行能帮助缩小查找范围。具体数字仍要对齐指标与实验条件，当前未进行模型复审。</p>
      </details>
      <h3>这一步能证明什么</h3>
      <p>表头和题目由人工核定。程序从 PDF 提取数字，核对文件版本、页码、原文行和字符跨度。选择题按已核定的行列判断。</p>
      <p className="yb-caption">演示没有调用模型判分。不同论文的实验条件和数值单位有差别，请勿跨表排名。</p>
    </aside>
  </div>
}

export default function TableExercises({ exercises }: {exercises: Exercise[]}) {
  const [index, select] = useState(0)
  return <div className="yb-root">
    <div className="yb-hero"><span className="yb-micro">文献精读 / 表格引用核对</span>
      <h1>论文里有这个数，能支持这句话吗？</h1>
      <p className="yb-query">从三篇建筑物变化检测论文的原表中定位数值。每题都需要同时对上方法、实验条件和指标。</p>
    </div>
    <nav className="yb-nav" aria-label="原表练习"><div>
      {exercises.map((ex, i) => <button key={ex.key} aria-current={index === i ? 'page' : undefined}
        onClick={() => select(i)}>0{i + 1} {ex.label}</button>)}</div>
    </nav>
    <Trial key={exercises[index].key} exercise={exercises[index]} last={index === exercises.length - 1}
      next={() => select((index + 1) % exercises.length)} />
  </div>
}
