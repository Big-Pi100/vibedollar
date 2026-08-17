// ═══ vibedollar 社交内容渲染器（复制自 full-render-v2.cjs，品牌/路径已改造）═══
// 优化版：og:image注入 | 封面标题精简+视觉锚点 | 双数据格式 | 灵活模式
// 用法：node full-render-v2.cjs <slug> [date] [mode] [--fallback]
//   mode: "standard" (默认,多论文融合) | "deep" (单论文深解)
//   --fallback: 使用旧版按 <h2> 切分（不依赖 Pretext + Playwright 测量）
const { chromium } = require("playwright-core");
const fs = require("fs");
const path = require("path");

// ── Pretext 混合分页引擎 ──
const { smartPaginateWithPretext } = require('../common/smart-paginate-pretext');

const SLUG = process.argv[2] || "world-cup-probability-math";
const DATE = process.argv[3] || "2026-07-13";
const MODE = process.argv[4] || "standard"; // "standard" | "deep"
const BLOG_DIR = process.argv[5] || `E:/WorkBuddy/2026-07-22-12-51-59/social-pipeline/published/${SLUG}/index.html`;
const BLOG = BLOG_DIR;
// 目录名只用日期（去掉 -NN 序号），slug 已保证唯一
const DATE_ONLY = DATE.replace(/-\d{2}$/, '');
const ARTICLE_ROOT = `E:/WorkBuddy/2026-07-22-12-51-59/social-pipeline/output/${DATE_ONLY}--${SLUG}`;
const OUT = `${ARTICLE_ROOT}/social-posts`;
const ZHIHU = `${ARTICLE_ROOT}/images`;
const ZHIHU_DIR = `${ARTICLE_ROOT}`;
const ARTICLE_DIR = `E:/WorkBuddy/2026-07-22-12-51-59/social-pipeline/published/${SLUG}`;  // 封面复制目标
const EXEC = "C:/Users/Lenovo/AppData/Local/ms-playwright/chromium-1208/chrome-win64/chrome.exe";
const C = { paper: "#faf9ff", ink: "#1a1a2e", muted: "#888099", accent: "#7c3aed" };

const IS_FALLBACK = process.argv.includes('--fallback') || process.env.PAGINATE_MODE === 'legacy';
if (IS_FALLBACK) {
  console.log("  ⚠️ 回退模式: 使用旧版按 <h2> 切分");
}

let html = fs.readFileSync(BLOG, "utf8");

// 提取信息
const title = (html.match(/<h1[^>]*>([^<]+)<\/h1>/) || ["", "案例深解"])[1].trim();
const desc = (html.match(/name="description"\s+content="([^"]+)"/) || ["", ""])[1];
const firstChart = (html.match(/<figure class="chart-wrap">[\s\S]*?<svg[\s\S]*?<\/svg>[\s\S]*?<\/figure>/) || [""])[0];
const chartSVG = (firstChart.match(/<svg[\s\S]*?<\/svg>/) || [""])[0];

// ── 工具函数 ──

// 生成精简封面标题（≤15字，保留核心冲突数字）
function shortTitle(t) {
  // 优先保留数字+对比结构，如 "涨18% 跌20%" 或 "5个行为"
  const digits = t.match(/[\d]+%?/g);
  let st = t;
  if (st.length > 30) {
    // 截断到30字，尽量在标点/空格处断开
    const trimmed = st.slice(0, 30);
    const lastBreak = Math.max(trimmed.lastIndexOf("："), trimmed.lastIndexOf("？"), trimmed.lastIndexOf("？"), trimmed.lastIndexOf(" "), trimmed.lastIndexOf("，"));
    st = lastBreak > 5 ? trimmed.slice(0, lastBreak) : trimmed;
  }
  return st.replace(/[：？，。！]/g, " ").trim();
}

// 从描述中提取核心数字（用于封面视觉锚点）
function extractKeyNumber(d) {
  const matches = d.match(/[\d]+%?/g);
  if (!matches || matches.length === 0) return null;
  // 取最短的数字（通常是核心对比值）
  return matches.sort((a, b) => a.length - b.length)[0];
}

// ── 1. 封面 ──
async function renderCover(b) {
  const st = shortTitle(title);
  const kn = extractKeyNumber(desc);
  const showBigNumber = MODE === "deep" && kn ? `<div style="font-size:96px;font-weight:700;color:${C.accent};margin-bottom:8px;line-height:1">${kn}</div>` : "";
  const coverHtml = `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{margin:0;padding:0;box-sizing:border-box}
body{width:1080px;height:1440px;background:${C.paper};font-family:"Noto Serif SC","Songti SC","SimSun",serif;padding:72px 64px;display:flex;flex-direction:column;position:relative;overflow:hidden}
.bar{height:6px;background:linear-gradient(90deg,${C.accent},#ff9a8a);border-radius:3px;margin-bottom:40px;width:140px}
.brand{font-family:-apple-system,"Inter",sans-serif;font-size:13px;color:${C.accent};letter-spacing:2px;text-transform:uppercase;margin-bottom:28px}
.brand::before{content:"✦ "}
h1{font-size:64px;font-weight:500;line-height:1.12;color:${C.ink};margin-bottom:14px;letter-spacing:.02em}
.kn{text-align:center;margin:12px 0}${kn?'':''}
.sub{font-size:28px;color:${C.muted};margin-bottom:32px;font-style:italic}
.cbox{flex:1;display:flex;align-items:center;justify-content:center;background:#fff;border-radius:14px;margin-bottom:20px;padding:12px;box-shadow:0 4px 20px rgba(26,26,46,.06)}
.cbox svg{max-width:100%;height:auto}
.lead{font-size:22px;color:rgba(26,26,46,.7);line-height:1.5}
.bottom{position:absolute;left:64px;right:64px;bottom:44px;display:flex;justify-content:space-between;font-family:-apple-system,"Inter",sans-serif;font-size:15px;letter-spacing:.12em;color:${C.muted};border-top:1px solid rgba(26,26,46,.12);padding-top:16px}
</style></head><body><div class="bar"></div>
<div class="brand">vibedollar · 案例深解 · ${DATE.slice(0,7)}</div>
<h1>${st}</h1>
${showBigNumber ? `<div class="kn">${showBigNumber}</div>` : ""}
<p class="sub">${desc ? desc.slice(0,50) + '...' : '案例深解'}</p>
<div class="cbox">${chartSVG || '<p style="color:#ccc">数据图</p>'}</div>
<p class="lead">${desc ? desc.slice(0,80) : '点击查看全文'}</p>
<div class="bottom"><span>${SLUG.replace(/-/g,' · ')}</span><span>${DATE}</span></div>
</body></html>`;
  fs.writeFileSync(path.join(OUT, "card-01-cover.html"), coverHtml);
  const p = await b.newPage({ viewport: { width: 1080, height: 1440 } });
  await p.setContent(coverHtml, { waitUntil: "commit", timeout: 10000 }).catch(() => {});
  await p.waitForTimeout(2000);
  await p.screenshot({ path: path.join(OUT, "card-01-cover.png") });
  console.log(`✅ 封面 card-01-cover.png (${Math.round(fs.statSync(path.join(OUT, "card-01-cover.png")).size/1024)}KB)`);
  await p.close();
}

// ── 1b. XHS 锚点封面（并行，不干扰原封面） ──
function detectCoverType(t, d) {
  const hasDigits = /\d+%/.test(t + (d||''));
  const hasConflict = /警惕|陷阱|真相|残酷|争议|曝光/.test(t);
  const hasEmotion = /崩溃|心碎|扎心|震惊|哭了/.test(t);
  if (hasDigits) return "number";
  if (hasConflict) return "conflict";
  if (hasEmotion) return "emotion";
  return "conflict"; // default
}

function extractSupportText(t, d) {
  // 从title或desc提取支持行（第二层文字）
  const parts = (d || t).split(/[。！？；]/).filter(s => s.trim().length > 10);
  return parts.length > 0 ? parts[0].slice(0,40) : "深度案例深解";
}

const COVER_COLORS = {
  number:  { main: "#1a1a2e", accent: "#7c3aed", bg: "#faf9ff", sub: "#888099" },
  conflict:{ main: "#1a1a2e", accent: "#e74c3c", bg: "#fef9f8", sub: "#888099" },
  emotion: { main: "#2d1b69", accent: "#ff6b9d", bg: "#fdf5f8", sub: "#999" }
};

async function renderCoverXhs(b) {
  const st = shortTitle(title);
  const kn = extractKeyNumber(desc);
  const type = detectCoverType(st, desc);
  const cc = COVER_COLORS[type];
  const support = extractSupportText(st, desc);
  
  // 锚点：大号数字（如果有）或情绪标记
  const anchorHtml = kn
    ? `<div class="anchor-number">${kn}</div>`
    : `<div class="anchor-emoji">${type === 'conflict' ? '⚡' : type === 'emotion' ? '💔' : '📊'}</div>`;
  
  const coverHtml = `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{margin:0;padding:0;box-sizing:border-box}
body{width:1080px;height:1440px;background:${cc.bg};font-family:"Noto Serif SC","Songti SC","SimSun",serif;display:flex;flex-direction:column;position:relative;overflow:hidden}
.badge{position:absolute;top:36px;left:40px;font-family:-apple-system,sans-serif;font-size:13px;letter-spacing:2px;color:${cc.accent};text-transform:uppercase;background:${cc.accent}15;padding:6px 16px;border-radius:20px;font-weight:600}
.title-area{flex:1;display:flex;flex-direction:column;justify-content:center;padding:80px 56px 40px}
h1{font-size:72px;font-weight:700;line-height:1.15;color:${cc.main};margin-bottom:20px;letter-spacing:-.01em;max-width:95%}
.support{font-size:28px;color:${cc.sub};line-height:1.4;font-weight:400;margin-bottom:12px}
.anchor-area{display:flex;align-items:center;justify-content:center;padding:20px 56px 60px}
.anchor-number{font-size:140px;font-weight:800;color:${cc.accent};line-height:1;letter-spacing:-.04em;opacity:.85}
.anchor-emoji{font-size:100px;line-height:1;opacity:.8}
.bottom-bar{position:absolute;left:56px;right:56px;bottom:32px;display:flex;justify-content:space-between;align-items:center;border-top:1px solid ${cc.accent}30;padding-top:14px}
.brand-tag{font-family:-apple-system,sans-serif;font-size:13px;color:${cc.sub};letter-spacing:1px}
.type-tag{font-family:-apple-system,sans-serif;font-size:12px;color:${cc.accent};background:${cc.accent}12;padding:4px 12px;border-radius:12px}
</style></head><body>
<div class="badge">${type === 'number' ? '📊 数据洞察' : type === 'conflict' ? '⚡ 深度解读' : '💔 情感共鸣'}</div>
<div class="title-area">
<h1>${st}</h1>
<div class="support">${support}</div>
</div>
<div class="anchor-area">${anchorHtml}</div>
<div class="bottom-bar">
<span class="brand-tag">vibedollar · 真实案例</span>
<span class="type-tag">${SLUG.replace(/-/g,' · ')}</span>
</div>
</body></html>`;
  
  const fname = "card-01-cover-xhs";
  fs.writeFileSync(path.join(OUT, `${fname}.html`), coverHtml);
  const p = await b.newPage({ viewport: { width: 1080, height: 1440 } });
  await p.setContent(coverHtml, { waitUntil: "commit", timeout: 10000 }).catch(() => {});
  await p.waitForTimeout(2000);
  await p.screenshot({ path: path.join(OUT, `${fname}.png`) });
  const size = Math.round(fs.statSync(path.join(OUT, `${fname}.png`)).size/1024);
  console.log(`✅ ${fname}.png (${size}KB) [XHS锚点封面]`);
  await p.close();
}

// ── 2. 内容页 ──
function contentCSS(h3) {
  return `*{margin:0;padding:0;box-sizing:border-box}
body{width:1080px;height:1440px;background:${C.paper};font-family:"Noto Serif SC","Songti SC","SimSun",serif;padding:44px 56px;display:flex;flex-direction:column;overflow:hidden}
h2{font-size:52px;font-weight:600;line-height:1.3;color:${C.ink};margin-bottom:24px}
${h3?'h3{font-size:44px;font-weight:600;color:'+C.ink+';margin:24px 0 8px}':''}
p,li{font-size:38px;line-height:1.6;color:rgba(26,26,46,.82);margin-bottom:16px}
ul{margin:0 0 16px 32px;list-style:none}li{margin-bottom:12px;padding-left:8px}
li:before{content:"▸ ";color:${C.accent}}
strong{color:${C.accent}}
blockquote{border-left:3px solid ${C.accent};padding:12px 20px;background:#ffebe5;margin:16px 0;border-radius:0 8px 8px 0}
blockquote p{font-size:34px;line-height:1.5;font-style:italic;color:rgba(26,26,46,.82);margin:0}
.chart-wrap{text-align:center;margin:8px 0}.chart-wrap svg{max-width:95%;height:auto}
table{width:100%;border-collapse:collapse;margin:12px 0;font-size:32px}
th,td{border:1px solid rgba(26,26,46,.2);padding:8px 12px;text-align:left}
th{background:${C.accent};color:#fff;font-weight:600}
tr:nth-child(even){background:#fefaf8}
.article{flex:1;overflow:hidden;display:flex;flex-direction:column}
.scroll{flex:1;overflow-y:auto;padding-right:8px}`;
}

function clean(s) {
  // 仅移除内联 style 属性，保留所有 HTML 标签（SVG 图表、表格等）
  return s.replace(/ style="[^"]*"/g, "");
}

// ---------------------------------------------------------------------------
// V2 原子段转换 — 将 Blog HTML 按块级元素拆分为原子段
// ---------------------------------------------------------------------------

/**
 * 将 Blog HTML 正文按块级元素拆分为原子段数组
 * @param {string} bodyHtml - <h1> 后的正文 HTML
 * @returns {Array<{index: number, html: string, text: string, type: string}>}
 */
function htmlToAtoms(bodyHtml) {
  const blockRegex = /(<h[23][^>]*>[\s\S]*?<\/h[23]>|<p[^>]*>[\s\S]*?<\/p>|<blockquote[^>]*>[\s\S]*?<\/blockquote>|<figure[^>]*>[\s\S]*?<\/figure>|<table[\s\S]*?<\/table>|<ul[^>]*>[\s\S]*?<\/ul>)/gi;
  const matches = bodyHtml.match(blockRegex) || [];

  return matches
    .filter(html => html.trim().length > 0)
    .map((html, i) => {
      const isChart = html.startsWith("<figure");
      // chart 类型不经过 clean()，保留原始 SVG 完整
      const cleanedHtml = isChart ? html : clean(html);
      const text = cleanedHtml.replace(/<[^>]*>/g, '').trim();
      return {
        index: i,
        html: cleanedHtml,
        text: isChart ? '' : text,  // chart 无文本（Pretext 无法测量 SVG）
        type: html.startsWith("<h2") ? "heading" :
              html.startsWith("<h3") ? "heading" :
              isChart ? "chart" :
              html.startsWith("<table") ? "table" : "paragraph",
      };
    });
}

/**
 * V2 内容页 HTML 包装器（含表格样式）
 *
 * @param {Array} atoms - 完整原子段数组
 * @param {number} startIdx - 起始索引（含）
 * @param {number} endIdx - 结束索引（含）
 * @param {object} options - { viewportWidth }
 * @returns {string} 完整 HTML
 */
function v2PageWrapper(atoms, startIdx, endIdx, options = {}) {
  const slice = atoms.slice(startIdx, endIdx + 1);
  const viewportWidth = options.viewportWidth || 1080;

  const bodyContent = slice.map(a => a.html).join("\n");

  const hasH3 = bodyContent.includes("<h3");
  const h3css = hasH3 ? 'h3{font-size:44px;font-weight:600;color:' + C.ink + ';margin:24px 0 8px}' : '';

  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{width:${viewportWidth}px;background:${C.paper};font-family:"Noto Serif SC","Songti SC","SimSun",serif;padding:44px 56px}
h2{font-size:52px;font-weight:600;line-height:1.3;color:${C.ink};margin-bottom:24px}
${h3css}
p,li{font-size:38px;line-height:1.6;color:rgba(26,26,46,.82);margin-bottom:16px}
ul{margin:0 0 16px 32px;list-style:none}li{margin-bottom:12px;padding-left:8px}
li:before{content:"▸ ";color:${C.accent}}
strong{color:${C.accent}}
blockquote{border-left:3px solid ${C.accent};padding:12px 20px;background:#ffebe5;margin:16px 0;border-radius:0 8px 8px 0}
blockquote p{font-size:34px;line-height:1.5;font-style:italic;color:rgba(26,26,46,.82);margin:0}
.chart-wrap{text-align:center;margin:8px 0}.chart-wrap svg{max-width:95%;height:auto}
table{width:100%;border-collapse:collapse;margin:12px 0;font-size:32px}
th,td{border:1px solid rgba(26,26,46,.2);padding:8px 12px;text-align:left}
th{background:${C.accent};color:#fff;font-weight:600}
tr:nth-child(even){background:#fefaf8}
</style>
</head>
<body>${bodyContent}</body>
</html>`;
}

// ---------------------------------------------------------------------------
// renderContent — V2 内容页渲染
// ---------------------------------------------------------------------------
async function renderContent(b) {
  const body = (html.match(/<h1[^>]*>[\s\S]*?(?=<div class="tags"|<div class="back-link")/) || [""])[0];

  if (IS_FALLBACK) {
    // ── 旧版：按 <h2> 切分 ──
    const parts = body.split(/(?=<h2[^>]*>)/).filter(p => p.startsWith("<h2") && p.length > 50);
    for (let i = 0; i < parts.length; i++) {
      const idx = i + 2;
      const fname = `card-${String(idx).padStart(2,"0")}`;
      const cleaned = clean(parts[i]);
      const pageHtml = `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><style>${contentCSS(cleaned.includes("<h3"))}</style></head><body><div class="article"><div class="scroll">${cleaned}</div></div></body></html>`;
      fs.writeFileSync(path.join(OUT, `${fname}.html`), pageHtml);
      const p = await b.newPage({ viewport: { width: 1080, height: 1440 } });
      await p.setContent(pageHtml, { waitUntil: "commit", timeout: 10000 }).catch(() => {});
      await p.waitForTimeout(2000);
      await p.screenshot({ path: path.join(OUT, `${fname}.png`) });
      console.log(`✅ ${fname}.png (${Math.round(fs.statSync(path.join(OUT, `${fname}.png`)).size/1024)}KB)`);
      await p.close();
    }
    return parts.length;
  }

  // ── Pretext 混合分页引擎 ──
  const atoms = htmlToAtoms(body);
  const font = '38px "Noto Serif SC", "Inter", sans-serif';

  console.log(`  [Pretext] 原子段数: ${atoms.length}`);

  const pageRanges = await smartPaginateWithPretext(b, atoms, font, {
    pageWrapperHTML: v2PageWrapper,
    pipeline: 'v1v2',
    viewportWidth: 1080,
    onProgress: (pageNum, _, done, total) => {
      console.log(`  分页进度: ${pageNum} 页已确定 (${done}/${total} 段)`);
    },
  });

  console.log(`  [Pretext] 分页完成: ${pageRanges.length} 页内容`);

  // 渲染每一页
  for (let i = 0; i < pageRanges.length; i++) {
    const idx = i + 2;
    const fname = `card-${String(idx).padStart(2,"0")}`;
    const { startIdx, endIdx } = pageRanges[i];

    const pageHtml = v2PageWrapper(atoms, startIdx, endIdx, { viewportWidth: 1080 });
    // 写入 HTML
    fs.writeFileSync(path.join(OUT, `${fname}.html`), pageHtml);

    // 截图
    const p = await b.newPage({ viewport: { width: 1080, height: 1440 } });
    await p.setContent(pageHtml, { waitUntil: "commit", timeout: 10000 }).catch(() => {});
    await p.waitForTimeout(2000);
    await p.screenshot({ path: path.join(OUT, `${fname}.png`) });
    console.log(`✅ ${fname}.png (${Math.round(fs.statSync(path.join(OUT, `${fname}.png`)).size/1024)}KB) [atoms ${startIdx}..${endIdx}]`);
    await p.close();
  }

  return pageRanges.length;
}

// ── 2b. 小红书封底（沿用 V3 原版设计：金句+品牌落款）──
function extractQuoteFromHTML(htmlContent) {
  // 1. 从 <strong> 标签中找金句
  const strongs = [...htmlContent.matchAll(/<strong[^>]*>([^<]+)<\/strong>/g)];
  const candidates = strongs.map(m => m[1].trim()).filter(t => t.length >= 8 && t.length <= 80);
  if (candidates.length > 0) {
    // 选最长的
    return candidates.sort((a, b) => b.length - a.length)[0];
  }
  // 2. 从内容中取引号内容
  const quotes = [...htmlContent.matchAll(/「([^」]+)」/g)];
  if (quotes.length > 0) return quotes[quotes.length-1][1].trim();
  // 3. 从最后一句话取
  const sentences = htmlContent.replace(/<[^>]*>/g, '').split(/[。！？]/).filter(s => s.trim().length > 10);
  if (sentences.length > 0) return sentences[sentences.length-1].trim().slice(0, 60);
  return "学习，本就不该这么难";
}

async function renderEnding(b) {
  // 提取金句
  const bodyText = (html.match(/<h1[^>]*>[\s\S]*?(?=<div class="tags"|<div class="back-link")/) || [""])[0];
  const quote = extractQuoteFromHTML(bodyText);
  const displayQuote = `"${quote.replace(/"/g, '&quot;')}"`;

  // 字号自适应
  let qFontSize = 44;
  if (quote.length > 20) qFontSize = 38;
  if (quote.length > 30) qFontSize = 34;
  if (quote.length > 40) qFontSize = 30;
  if (quote.length > 50) qFontSize = 28;

  // V2 原版封底：coral-pop 配色 + 金句 + 品牌落款
  const C2 = { paper: "#faf9ff", ink: "#1a1a2e", muted: "#888099", accent: "#7c3aed" };

  const endingHtml = `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{margin:0;padding:0;box-sizing:border-box}
body{
  width:1080px;height:1440px;
  background:${C2.paper};
  font-family:"Noto Serif SC","Songti SC","SimSun","Microsoft YaHei",serif;
  display:flex;flex-direction:column;align-items:center;justify-content:center;
  padding:64px 56px;text-align:center;
  position:relative;overflow:hidden;
}
.bar{position:absolute;top:0;left:56px;right:56px;height:4px;background:linear-gradient(90deg,${C2.accent},transparent);border-radius:0 0 2px 2px}
.quote-area{position:relative;z-index:1;max-width:880px;margin-bottom:36px}
.quote{font-size:${qFontSize}px;font-weight:600;line-height:1.55;color:${C2.ink};margin-bottom:0}
.quote::before{content:open-quote;font-size:56px;color:${C2.accent};opacity:.4;display:block;margin-bottom:-8px;font-weight:700}
.quote::after{content:close-quote;font-size:56px;color:${C2.accent};opacity:.4;display:block;margin-top:-12px;font-weight:700}
.divider{width:48px;height:2px;background:${C2.accent};margin:28px auto;opacity:.5;border-radius:1px}
.brand{font-family:-apple-system,"Inter","PingFang SC",sans-serif}
.brand .name{font-size:18px;color:${C2.accent};font-weight:600;letter-spacing:.08em;margin-bottom:6px}
.brand .tagline{font-size:14px;color:${C2.muted};letter-spacing:.04em}
.brand{font-family:-apple-system,"Inter","PingFang SC",sans-serif}
.brand .name{font-size:18px;color:${C.accent};font-weight:600;letter-spacing:.08em;margin-bottom:6px}
.brand .tagline{font-size:14px;color:${C.muted};letter-spacing:.04em}
</style></head><body>
<div class="bar"></div>
<div class="quote-area">
<div class="quote">${displayQuote}</div>
</div>
<div class="divider"></div>
<div class="brand">
<div class="name">vibedollar · 真实案例库</div>
<div class="tagline">关注自己的成长</div>
</div>
</body></html>`;

  fs.writeFileSync(path.join(OUT, "card-ending.html"), endingHtml);
  const p = await b.newPage({ viewport: { width: 1080, height: 1440 } });
  await p.setContent(endingHtml, { waitUntil: "commit", timeout: 10000 }).catch(() => {});
  await p.waitForTimeout(2000);
  await p.screenshot({ path: path.join(OUT, "card-ending.png") });
  console.log(`✅ card-ending.png (封底, ${Math.round(fs.statSync(path.join(OUT, "card-ending.png")).size/1024)}KB) "${quote.slice(0,30)}..."`);
  await p.close();
}

// ── 3. 导出SVG图表为PNG ──
async function exportCharts(b) {
  const figures = [...html.matchAll(/<figure class="chart-wrap">[\s\S]*?<\/figure>/g)];
  if (figures.length === 0) { console.log("  无SVG图表，跳过"); return; }
  fs.mkdirSync(ZHIHU, { recursive: true });
  for (let i = 0; i < figures.length; i++) {
    const svgMatch = figures[i][0].match(/<svg[\s\S]*?<\/svg>/);
    if (!svgMatch) continue;
    let svg = svgMatch[0];
    const vb = svg.match(/viewBox="([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+)"/);
    if (!vb) continue;
    const vw = parseFloat(vb[3]), vh = parseFloat(vb[4]);
    svg = svg.replace(/width="[^"]*"/,'').replace(/height="[^"]*"/,'');
    svg = svg.replace('<svg','<svg xmlns="http://www.w3.org/2000/svg" width="'+Math.round(vw)+'px" height="'+Math.round(vh)+'px"');
    svg = svg.replace(/\s+(fill-)?opacity="[^"]*"/g,'');
    const page = `<html><body style="margin:0;background:#fff;">${svg}</body></html>`;
    const p = await b.newPage({ viewport: { width: Math.round(vw), height: Math.round(vh) } });
    await p.setContent(page, { waitUntil: "commit", timeout: 10000 }).catch(() => {});
    await p.waitForTimeout(1000);
    const name = `chart-${i+1}`;
    await p.screenshot({ path: path.join(ZHIHU, `${name}.png`) });
    console.log(`✅ SVG→PNG ${name}.png (${Math.round(fs.statSync(path.join(ZHIHU, `${name}.png`)).size/1024)}KB, ${Math.round(vw)}x${Math.round(vh)})`);
    await p.close();
  }
}

// ── 4. 平台封面（v2 优化版）──
async function renderCovers(b) {
  fs.mkdirSync(ZHIHU, { recursive: true });
  const st = shortTitle(title);
  const kn = extractKeyNumber(desc);

  // 4a. 微信 2.35:1 — 爆款风：浅色底 + 紫牌 + 左侧文字+右侧数据卡片
  const wh = `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{margin:0;padding:0;box-sizing:border-box}
body{width:1080px;height:460px;background:#f8f9fa;display:flex;flex-direction:column;font-family:"Noto Serif SC","Songti SC","SimSun",serif;padding:0;position:relative;overflow:hidden}
.top-bar{height:4px;background:linear-gradient(90deg,#6C63FF,#4834d4);position:absolute;top:0;left:0;right:0}
.inner{flex:1;display:flex;flex-direction:row;align-items:center;padding:36px 44px}
.left{flex:1;display:flex;flex-direction:column;justify-content:center;padding-right:16px}
.badge{display:inline-block;background:#6C63FF;color:#fff;font-size:13px;padding:3px 14px;border-radius:14px;margin-bottom:14px;align-self:flex-start;letter-spacing:.08em;font-family:"Inter",sans-serif;white-space:nowrap}
h1{font-size:38px;font-weight:600;line-height:1.25;color:#1a1a2e;margin-bottom:10px}
.sub{font-size:15px;color:#666;line-height:1.5;max-width:520px}
.right{width:200px;height:150px;background:linear-gradient(135deg,#6C63FF,#4834d4);border-radius:16px;display:flex;flex-direction:column;align-items:center;justify-content:center;color:#fff;flex-shrink:0}
.right .big{font-size:60px;font-weight:700;line-height:1;letter-spacing:.02em}
.right .label{font-size:14px;opacity:.85;margin-top:6px;letter-spacing:.06em}
.footer{position:absolute;left:44px;right:44px;bottom:16px;display:flex;justify-content:space-between;font-size:12px;color:#999;font-family:"Inter",sans-serif;letter-spacing:.06em}
</style></head><body>
<div class="top-bar"></div>
<div class="inner">
<div class="left">
<span class="badge">vibedollar · 案例深解</span>
<h1>${st}</h1>
<p class="sub">${desc ? desc.slice(0,60) + '...' : '点击查看全文'}</p>
</div>
<div class="right">${kn ? `<div class="big">${kn}</div><div class="label">核心数据</div>` : '<div style="font-size:32px;font-weight:300;opacity:.6">研读</div>'}
</div>
</div>
<div class="footer"><span>vibedollar · 真实案例学习</span><span>${DATE}</span></div>
</body></html>`;
  const wp = await b.newPage({ viewport: { width: 1080, height: 460 } });
  await wp.setContent(wh, { waitUntil: "commit", timeout: 5000 }).catch(() => {});
  await wp.waitForTimeout(1500);
  await wp.screenshot({ path: path.join(ZHIHU, "wechat-cover-2.35x1.png") });
  console.log("✅ wechat-cover-2.35x1.png (v2)");
  await wp.close();

  // 4b. 知乎 21:9 — 浅色底 + 紫 + 左文右卡
  const zh = `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{margin:0;padding:0;box-sizing:border-box}
body{width:1260px;height:540px;background:#f8f9fa;display:flex;flex-direction:row;align-items:center;font-family:"Noto Serif SC","Songti SC","SimSun",serif;padding:48px 60px;position:relative;overflow:hidden}
.top-bar{position:absolute;top:0;left:0;right:0;height:4px;background:linear-gradient(90deg,#6C63FF,#4834d4)}
.left{flex:1;display:flex;flex-direction:column;justify-content:center;padding-right:30px}
.badge{display:inline-block;background:#6C63FF;color:#fff;font-size:13px;padding:3px 14px;border-radius:14px;margin-bottom:18px;align-self:flex-start;letter-spacing:.08em;font-family:"Inter",sans-serif}
h1{font-size:40px;font-weight:600;line-height:1.25;color:#1a1a2e;margin-bottom:12px}
.desc{font-size:17px;color:#666;line-height:1.5;max-width:600px}
.right-card{width:200px;height:160px;background:linear-gradient(135deg,#6C63FF,#4834d4);border-radius:16px;display:flex;flex-direction:column;align-items:center;justify-content:center;color:#fff;flex-shrink:0}
.right-card .big{font-size:56px;font-weight:700;line-height:1}
.right-card .label{font-size:13px;opacity:.85;margin-top:6px}
.footer{position:absolute;left:60px;right:60px;bottom:20px;display:flex;justify-content:space-between;font-size:13px;color:#999;font-family:"Inter",sans-serif}
</style></head><body>
<div class="top-bar"></div>
<div class="left">
<span class="badge">vibedollar · 案例深解</span>
<h1>${st}</h1>
<p class="desc">${desc.slice(0,100)}</p>
</div>
<div class="right-card">${kn ? `<div class="big">${kn}</div><div class="label">核心数据</div>` : '<div style="font-size:28px;font-weight:300;opacity:.6">研读</div>'}
</div>
<div class="footer"><span>vibedollar · 真实案例学习</span><span>${DATE}</span></div>
</body></html>`;
  const zp = await b.newPage({ viewport: { width: 1260, height: 540 } });
  await zp.setContent(zh, { waitUntil: "commit", timeout: 5000 }).catch(() => {});
  await zp.waitForTimeout(1500);
  await zp.screenshot({ path: path.join(ZHIHU, "zhihu-cover-wide.png") });
  console.log("✅ zhihu-cover-wide.png (v2)");
  await zp.close();
}

// ── 5. 生成zhihu.md ──
function generateZhihuMD() {
  const body = (html.match(/<h1[^>]*>[\s\S]*?(?=<div class="tags"|<div class="back-link")/) || [""])[0];
  if (!body) { console.log("  zhihu.md: 无内容，跳过"); return; }
  
  let md = body
    .replace(/<span class="tag">[^<]*<\/span>/g, "")
    .replace(/<h1[^>]*>([^<]+)<\/h1>/g, "# $1\n")
    .replace(/<h2[^>]*>([^<]+)<\/h2>/g, "\n## $1\n")
    .replace(/<p[^>]*>([\s\S]*?)<\/p>/g, "$1\n\n")
    .replace(/<li[^>]*>([\s\S]*?)<\/li>/g, "- $1\n")
    .replace(/<\/?ul>/g, "").replace(/<\/?ol>/g, "")
    .replace(/<strong[^>]*>([\s\S]*?)<\/strong>/g, "**$1**")
    .replace(/<blockquote[^>]*>([\s\S]*?)<\/blockquote>/g, "> $1\n\n")
    .replace(/<br\s*\/?>/g, "\n")
    // v2：zhihu.md 中保留表格的 Markdown 近似
    .replace(/<table[\s\S]*?<\/table>/g, (t) => {
      const rows = [...t.matchAll(/<tr>[\s\S]*?<\/tr>/g)];
      if (rows.length < 2) return "";
      const header = rows[0][0].replace(/<th[^>]*>([\s\S]*?)<\/th>/g, "| $1 ");
      const sep = "| " + rows[0][0].replace(/<th[^>]*>[\s\S]*?<\/th>/g, "--- |");
      const data = rows.slice(1).map(r => r[0].replace(/<td[^>]*>([\s\S]*?)<\/td>/g, "| $1 ")).join("\n");
      return "\n" + header + "\n" + sep + "\n" + data + "\n";
    })
    .replace(/<figure class="chart-wrap">[\s\S]*?<figcaption[^>]*>([\s\S]*?)<\/figcaption>[\s\S]*?<\/figure>/g, "![图表：$1](images/chart-N.png)\n\n")
    .replace(/<[^>]*>/g, "")
    .replace(/\n{4,}/g, "\n\n")
    .replace(/[ \t]+/g, " ").trim();

  let idx = 0;
  md = md.replace(/chart-N/g, () => { idx++; return "chart-" + idx; });

  md += '\n\n---\n\n*vibedollar · 真实案例学习 · 不遗忘 · 不跑偏 · 不瞎编*\n*[keyievolution.fun](https://www.keyievolution.fun)*\n';

  const mdPath = ZHIHU_DIR + "/zhihu.md";
  fs.writeFileSync(mdPath, md, "utf8");
  console.log(`✅ zhihu.md (${md.length} chars, v2)`);
}

// ── 6. 生成 v2 增强版 HTML（存 marketing/v2/，不污染 docs/blog/）──
async function generateEnhancedHTML(b) {
  const coverSrc = path.join(ZHIHU, "wechat-cover-2.35x1.png");
  
  if (!fs.existsSync(coverSrc)) {
    console.log("  跳过增强HTML生成：封面图不存在");
    return;
  }
  
  // 复制封面到 slug 根目录（同 V3 images/ 原则）
  fs.copyFileSync(coverSrc, path.join(ZHIHU_DIR, "wechat-cover.png"));
  
  // 生成带社交标签的 HTML（写入 slug 根，匹配 V3 风格）
  const ogTags = `
<meta property="og:title" content="${title.replace(/"/g,'&quot;')}">
<meta property="og:description" content="${(desc||title).replace(/"/g,'&quot;').slice(0,200)}">
<meta property="og:image" content="https://vibedollar.net/cases/${SLUG}/wechat-cover.png">
<meta property="og:image:width" content="1080">
<meta property="og:image:height" content="460">
<meta property="og:type" content="article">
<meta property="og:url" content="https://vibedollar.net/cases/${SLUG}/">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="${title.replace(/"/g,'&quot;')}">
<meta name="twitter:description" content="${(desc||title).replace(/"/g,'&quot;').slice(0,200)}">
<meta name="twitter:image" content="https://vibedollar.net/cases/${SLUG}/wechat-cover.png">
`;
  const enhancedHTML = html.replace('</head>', ogTags + '\n</head>');
  fs.writeFileSync(path.join(ZHIHU_DIR, "index.html"), enhancedHTML, "utf8");
  console.log(`✅ 增强版 index.html + wechat-cover.png 已保存到 ${ZHIHU_DIR}/`);
}

// ── MAIN ──
(async () => {
  const startTime = Date.now();
  fs.mkdirSync(OUT, { recursive: true });
  fs.mkdirSync(ZHIHU, { recursive: true });
  const b = await chromium.launch({ executablePath: EXEC, headless: true, args: ["--no-sandbox"] });

  console.log(`══════ vibedollar 渲染器 ══════`);
  console.log(`  Slug: ${SLUG}`);
  console.log(`  Date: ${DATE}`);
  console.log(`  Mode: ${MODE}`);
  console.log(`  Blog: ${BLOG}`);
  console.log(`═════════════════════════════\n`);

  console.log("=== 1/5 小红书封面 ===");
  await renderCover(b);
  await renderCoverXhs(b);

  console.log("=== 2/5 内容页 ===");
  const n = await renderContent(b);

  console.log("=== 2b/5 小红书封底 ===");
  await renderEnding(b);

  console.log("=== 3/5 SVG导出 ===");
  await exportCharts(b);

  console.log("=== 4/5 平台封面 ===");
  await renderCovers(b);

  console.log("=== 5/5 zhihu.md + v2 增强HTML ===");
  generateZhihuMD();
  await generateEnhancedHTML(b);

  const elapsed = ((Date.now() - startTime) / 1000).toFixed(1);
  console.log(`\n全部完成 (${elapsed}s): 封面1 + 内容${n}页 + 封底 + 图表导出 + 平台封面 + 社交标签`);

  // 复制封面 + 内容页到 social-pipeline/published/{slug}/
  try {
    fs.mkdirSync(ARTICLE_DIR, { recursive: true });
    // card-01-cover.png
    const coverSrc = path.join(OUT, "card-01-cover.png");
    if (fs.existsSync(coverSrc)) fs.copyFileSync(coverSrc, path.join(ARTICLE_DIR, "card-01-cover.png"));
    // card-01-cover-xhs.png
    const coverXhsSrc = path.join(OUT, "card-01-cover-xhs.png");
    if (fs.existsSync(coverXhsSrc)) fs.copyFileSync(coverXhsSrc, path.join(ARTICLE_DIR, "card-01-cover-xhs.png"));
    // wechat-cover.png
    const wechatSrc = path.join(ZHIHU, "wechat-cover-2.35x1.png");
    if (fs.existsSync(wechatSrc)) fs.copyFileSync(wechatSrc, path.join(ARTICLE_DIR, "wechat-cover.png"));
    // zhihu-cover.png
    const zhihuSrc = path.join(ZHIHU, "zhihu-cover-wide.png");
    if (fs.existsSync(zhihuSrc)) fs.copyFileSync(zhihuSrc, path.join(ARTICLE_DIR, "zhihu-cover.png"));
    // 增强版 index.html（含 og:image / canonical）同步回 published/
    const enhancedHtml = path.join(ARTICLE_ROOT, "index.html");
    if (fs.existsSync(enhancedHtml)) fs.copyFileSync(enhancedHtml, path.join(ARTICLE_DIR, "index.html"));
    // 内容页 PNG + 封底（card-02.png ~ card-NN.png, card-ending.png）
    const outFiles = fs.readdirSync(OUT);
    for (const f of outFiles) {
      if ((/^card-\d{2}\.png$/.test(f) && !f.includes('cover')) || f === 'card-ending.png') {
        fs.copyFileSync(path.join(OUT, f), path.join(ARTICLE_DIR, f));
      }
    }
    console.log("✅ 封面 + 内容页 + 增强版 index.html + 封底已同步到 social-pipeline/published/");
  } catch(e) {
    console.log(`  ⚠️ 封面同步跳过: ${e.message}`);
  }

  await b.close();
})();
