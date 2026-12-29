/** A static viewer of real graph outputs. No network or application credentials. */
import { useState } from 'react'
import { createRoot } from 'react-dom/client'
import { readScienceData } from '@/api/research-types'
import ResearchBoard, { Icon, Sheet } from '@/pages/chat/component/research-detail/research-board'
import TableExercises, { type Exercise } from './table-exercises'
import './interview.css'

interface Recording {
  scenario: 'repaired' | 'gap' | 'unavailable'
  reviews: { checked: number; total: number; supported: number }[]
  final_report: string
}
const names = { repaired: '修订通过', gap: '材料不足', unavailable: '审核失效' }
const { records, exercises }: { records: Recording[]; exercises: Exercise[] } =
  JSON.parse(document.getElementById('yy-data')!.textContent!)
export default function Demo() {
  const [index, choose] = useState(0)
  const [help, showHelp] = useState(false)
  const real = index === records.length
  const record = records[real ? 0 : index]
  const data = readScienceData(record)
  return <>
    <header className="yd-head">
      <div className="yd-bar">
        <div className="yd-logo">
          <svg width="36" height="36" viewBox="0 0 36 36" fill="none" aria-hidden="true">
            <rect width="36" height="36" rx="10" fill="#0f615b" />
            <path d="M8 9.8q6-.6 10 3.5 4-4.1 10-3.5v14q-6-.6-10 3.2-4-3.8-10-3.2Zm10 4V27" stroke="#fff" strokeWidth="1.65" strokeLinejoin="round" />
            <path d="M11 14q2.3.2 4 1.6M11 18q2.3.2 4 1.6M21 15.6q1.7-1.4 4-1.6M21 19.6q1.7-1.4 4-1.6" stroke="#afdcd0" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
          <strong>雅意</strong><span>科研工作台</span>
        </div>
        <div className="yd-tabs" role="group" aria-label="演示场景">
          {records.map(({scenario}, i) => <button key={scenario} onClick={() => choose(i)} aria-pressed={index === i}>{names[scenario]}</button>)}
          {!!exercises.length && <button onClick={() => choose(records.length)} aria-pressed={real}>原表练习</button>}
        </div>
        <button className="yd-help" onClick={() => showHelp(true)}><Icon name="book" size={16} />演示说明</button>
      </div>
    </header>
    <main className="yd-main">
      {real ? <>
        <div className="yd-disclosure real"><b><i />真实论文节选</b> 本地提取 · 人工设题 · 规则核对</div>
        <TableExercises exercises={exercises} />
      </> : <>
        <div className="yd-disclosure"><b><i />离线回放</b> 合成文献与模拟模型回复，仅作流程演示</div>
        <ResearchBoard key={record.scenario} data={data} brief={data.researchBrief!} replay
          reviews={record.reviews} report={record.final_report} />
      </>}
      <footer>雅意 · AI Scientist <span>{real ? '论文原表定位练习，不用于衡量模型效果' : '固定样例，不代表真实研究结论或模型性能'}</span></footer>
    </main>
    {help && <Sheet title="如何演示这次研究" onClose={() => showHelp(false)}>
      <h2>同一个问题，三种交付结果</h2>
      <p>前三项回放本地程序运行时产生的三份结果。检索服务和模型回答由固定样例提供。调度、引用校验、修订记录与停止条件由雅意实际代码执行。切换场景只读取本文件中的结果。</p>
      <ol>
        <li><b>修订通过</b> 从“研究概览”点第二章“实验对照”打开文献，观察同一份材料里的 80% 和 84%。再点“审核与修订”，分别看一次引用纠错和一次正文改写。</li>
        <li><b>材料不足</b> 对比获支持的声明数和页面顶部的提示。即使现有句子都能找到依据，缺少跨区记录仍会影响整稿交付。</li>
        <li><b>审核失效</b> 查看逐条核验结果。模拟审核端连续返回无效结果，系统用完重试机会后保留未核验状态。</li>
      </ol>
      {!!exercises.length && <p><b>原表练习</b> 另有三道来自本地真实 PDF 的题目。点选单元格，即可看到它在原文里的位置和选错的原因。题目和列的含义经过人工核对。</p>}
      <p>“导出记录”生成 Markdown 文件，包含段落、出处、文献对照、未解决事项和修订摘要。样例中的数字不适合作为简历上的模型效果指标。</p>
    </Sheet>}
  </>
}

createRoot(document.getElementById('root')!).render(<Demo />)
