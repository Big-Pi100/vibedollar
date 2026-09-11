/** 比较改造前/后的计算样式快照：忽略 class 字段（改造本身就会改 class），只比标签+id+计算值。 */
const fs = require('fs');
const path = require('path');

const before = JSON.parse(fs.readFileSync(path.join(__dirname, process.argv[2]), 'utf-8'));
const after = JSON.parse(fs.readFileSync(path.join(__dirname, process.argv[3]), 'utf-8'));

function parse(line) {
  const i = line.indexOf('|');
  const j = line.indexOf('|', i + 1);
  const k = line.indexOf('|', j + 1);
  return { tag: line.slice(0, i), id: line.slice(i + 1, j), vals: line.slice(k + 1) };
}

let totalDiff = 0;
for (const b of before) {
  const a = after.find((x) => x.url === b.url);
  if (!a) { console.log('MISSING after: ' + b.url); continue; }
  const bl = b.lines.map(parse);
  const al = a.lines.map(parse);
  const diffs = [];
  const n = Math.min(bl.length, al.length);
  for (let i = 0; i < n; i++) {
    if (bl[i].tag !== al[i].tag || bl[i].id !== al[i].id) {
      diffs.push(`  [${i}] 结构错位: ${bl[i].tag}#${bl[i].id} -> ${al[i].tag}#${al[i].id}`);
      break;
    }
    if (bl[i].vals !== al[i].vals) diffs.push(`  [${i}] ${bl[i].tag}#${bl[i].id}\n      前: ${bl[i].vals}\n      后: ${al[i].vals}`);
  }
  const countNote = bl.length === al.length ? '' : ` (元素数 ${bl.length} -> ${al.length})`;
  console.log(`${diffs.length === 0 && bl.length === al.length ? 'OK  ' : 'DIFF'} ${b.url}${countNote} 违规 ${b.violations.length}->${a.violations.length}`);
  diffs.slice(0, 6).forEach((d) => console.log(d));
  totalDiff += diffs.length;
}
console.log(totalDiff === 0 ? '\n结论: 计算样式逐元素一致' : `\n结论: ${totalDiff} 处差异`);
