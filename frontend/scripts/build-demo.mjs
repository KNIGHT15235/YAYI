import { build } from 'esbuild'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { dirname } from 'node:path'

const [, , source, output] = process.argv
if (!source || !output) throw new Error('Run audit/build_interview_demo.py from the project root')
const bundle = await build({
  entryPoints: ['src/demo/interview.tsx'], tsconfig: 'tsconfig.app.json', outfile: 'interview.js',
  format: 'iife', bundle: true, write: false, minify: true, legalComments: 'inline',
  define: { 'process.env.NODE_ENV': '"production"' }, jsx: 'automatic', target: 'es2020',
})
const asset = ext => bundle.outputFiles.find(f => f.path.endsWith(ext)).text
const script = asset('.js').replace(/<\/script/gi, '<\\/script')
const style = asset('.css').replace(/<\/style/gi, '<\\/style')
const data = JSON.stringify(JSON.parse(await readFile(source, 'utf8'))).replaceAll('<', '\\u003c')
const licenses = await Promise.all(['react', 'react-dom', 'scheduler'].map(async name =>
  name + '\n' + await readFile('node_modules/' + name + '/LICENSE', 'utf8')))
const document = [
  '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
  '<meta name="viewport" content="width=device-width,initial-scale=1">',
  '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; img-src data:; connect-src \'none\'; base-uri \'none\'; form-action \'none\'">',
  '<title>雅意 · 科研工作台 | 离线演示</title><style>' + style + '</style></head>',
  '<body class="yd-page"><div id="root"></div><noscript>请在启用 JavaScript 的浏览器中打开。</noscript>',
  '<script type="application/json" id="yy-data">' + data + '</script>',
  '<script>' + script + '</script></body></html>',
  '<!--\n' + licenses.join('\n') + '\n-->',
].join('\n')
await mkdir(dirname(output), {recursive: true})
await writeFile(output, document, 'utf8')
console.log('Offline demo written to', output)
