// ════════════════════════════════════════════════════════════════════════════════
// smart-paginate-pretext.js — Pretext + Playwright 混合分页引擎（方案 B）
//
// 用法:
//   const { smartPaginateWithPretext } = require('./smart-paginate-pretext');
//
// 核心思路:
//   Phase 1: Pretext prepare() 一次性测量所有段落的字形宽度
//   Phase 2: 对每页线性累加段落，用 CSS 补偿公式预估 scrollHeight 找到预测边界
//   Phase 3: Playwright 1 次 setContent + evaluate('scrollHeight') 验证
//           如果溢出，最多回退一段再验证 1 次
//
// 降级机制:
//   - 环境变量 PAGINATE_MODE=legacy 时跳过 Pretext 预判（调用方处理）
//   - Pretext 任何异常自动降级到逐段 Playwright 验证（由调用方控制）
// ════════════════════════════════════════════════════════════════════════════════

// @chenglou/pretext 是 ESM 包，需要通过动态 import 加载
let _pretextReady = false;
let _prepare = null;
let _layout = null;

async function ensurePretext() {
  if (_pretextReady) return true;
  try {
    // Node.js 没有 OffscreenCanvas，安装 @napi-rs/canvas 提供 polyfill
    if (typeof globalThis.OffscreenCanvas === 'undefined') {
      const nc = await import('@napi-rs/canvas');
      globalThis.OffscreenCanvas = class OffscreenCanvasPolyfill {
        constructor(w, h) { this._c = nc.createCanvas(w, h); }
        getContext(type) { return this._c.getContext(type); }
      };
    }

    // 动态 import ESM 包（此时 OffscreenCanvas 已可用）
    const pretext = await import('@chenglou/pretext');
    _prepare = pretext.prepare;
    _layout = pretext.layout;
    _pretextReady = true;
    return true;
  } catch (e) {
    console.error('[smart-paginate-pretext] ⚠️ @chenglou/pretext 加载失败:', e.message);
    console.error('[smart-paginate-pretext]   安装: npm install @chenglou/pretext');
    return false;
  }
}

// ----------------------------------------------------------------------------
// CSS 盒模型补偿参数
// 修改样式时需同步更新此处的常量
// ----------------------------------------------------------------------------
const CSS = {
  bodyPaddingTop: 44,
  bodyPaddingBottom: 44,
  paragraphPaddingTop: 38,   // .body-text padding-top
  brMargin: 8,               // br { margin: 0 0 8px }
  contentWidth: 968,         // 1080 - 56 - 56 (padding left/right)
  lineHeight: 60.8,          // 38px * 1.6
  viewportHeight: 1440,
};

// V3 特有：装饰线 + 页码区在 body 外单独占据空间
const V3_DECORATIVE_LINE = 20;
const V3_PAGE_NUMBER_AREA = 36;

/**
 * 计算可用高度
 * @param {'v3'|'v1v2'} pipeline - 管线类型
 * @returns {number} 可用高度 (px)
 */
function getUsableHeight(pipeline) {
  let usable = CSS.viewportHeight
    - CSS.bodyPaddingTop
    - CSS.bodyPaddingBottom;
  if (pipeline === 'v3') {
    usable -= V3_DECORATIVE_LINE;
    usable -= V3_PAGE_NUMBER_AREA;
  }
  return usable;
}

/**
 * CSS 盒模型补偿公式：将 Pretext 纯文本高度转为预估的 scrollHeight
 *
 * @param {number} pretextHeight  - Pretext layout 返回的文字高度
 * @param {number} paragraphCount - 本页包含的段落数
 * @param {number} brCount        - 所有段落中 <br> 总个数
 * @param {object} [css]          - 可选的 CSS 参数覆盖
 * @returns {number} 预估的 body scrollHeight
 */
function estimateScrollHeight(pretextHeight, paragraphCount, brCount, css = {}) {
  const pt = css.bodyPaddingTop ?? CSS.bodyPaddingTop;
  const pb = css.bodyPaddingBottom ?? CSS.bodyPaddingBottom;
  const pp = css.paragraphPaddingTop ?? CSS.paragraphPaddingTop;
  const bm = css.brMargin ?? CSS.brMargin;

  return pt
    + pp * paragraphCount
    + pretextHeight
    + bm * brCount
    + pb;
}

/**
 * 统计一段 HTML 中 <br> 的数量
 * @param {string} html
 * @returns {number}
 */
function countBreaks(html) {
  return (html.match(/<br\s*\/?>/gi) || []).length;
}

/**
 * 从 chart 原子段的 SVG viewBox 提取高度
 * @param {{ html: string }} atom - chart 原子段
 * @returns {number} 预估高度（px），默认 300（安全值）
 */
function getChartHeight(atom) {
  const svgMatch = atom.html.match(/viewBox="[\d.]+ [\d.]+ ([\d.]+) ([\d.]+)"/);
  if (svgMatch) {
    const chartHeight = parseFloat(svgMatch[2]); // viewBox 高度
    // 加上 chart-wrap 的 CSS 边距（margin: 8px 0 → 上下共 16px）
    return chartHeight + 16;
  }
  return 300; // 默认高度（安全值）
}

/**
 * Phase 1: 一次性 Prepare 所有原子段
 * 返回 Pretext handles 数组，与 atoms 一一对应
 *
 * @param {Array<{text?: string}>} atoms - 原子段数组
 * @param {string} font - CSS font 字符串，如 '38px "Noto Serif SC", "Inter", sans-serif'
 * @returns {Array<object|null>} handles 数组（prepare 失败的元素为 null）
 */
function prepareAtoms(atoms, font) {
  if (!_prepare) {
    // Pretext 不可用，返回全部 null
    return atoms.map(() => null);
  }
  return atoms.map(atom => {
    try {
      const text = atom.text || '';
      if (!text) return null;
      return _prepare(text, font);
    } catch (err) {
      console.warn(`  [Pretext] prepare 失败 (idx=${atom.index}): ${err.message}`);
      return null;
    }
  });
}

// ----------------------------------------------------------------------------
// measureHeight — 在 Playwright 中渲染 HTML 并返回 scrollHeight
// 复用同一 page 实例（性能优化）
// ----------------------------------------------------------------------------
async function measureHeight(page, html) {
  await page.setContent(html, { waitUntil: 'commit', timeout: 8000 }).catch(() => {});
  await page.waitForTimeout(100); // 等待字体/布局稳定
  return await page.evaluate(() => document.body.scrollHeight);
}

// ----------------------------------------------------------------------------
// smartPaginateWithPretext — Pretext 预判 + Playwright 验证
// ----------------------------------------------------------------------------
//
// 参数:
//   browser    - Playwright Browser 实例（用于验证阶段）
//   atoms      - 原子段数组 [{ index, html, text, type }]
//   font       - CSS font 字符串，如 '38px "Noto Serif SC", "Inter", sans-serif'
//   options    - {
//                  pageWrapperHTML: (atoms, startIdx, endIdx, opts) => 完整 HTML 字符串
//                  onProgress:      (pageNum, _, done, total) => void
//                  viewportWidth:   number, 默认 1080
//                  pipeline:        'v3' | 'v1v2', 默认 'v3'
//                  cssParams:       CSS 参数覆盖（用于自定义样式管线）
//                }
//
// 返回:
//   [ { startIdx, endIdx, pretextHeight?, measuredHeight?, overflow? }, ... ]
//
// 降级:
//   如果 Pretext 不可用或 prepare 全部失败，降级为纯 Playwright 线性验证
// ----------------------------------------------------------------------------
async function smartPaginateWithPretext(browser, atoms, font, options = {}) {
  const {
    pageWrapperHTML,
    onProgress = null,
    viewportWidth = 1080,
    pipeline = 'v3',
    cssParams = {},
  } = options;

  const usableHeight = getUsableHeight(pipeline);
  const mergedCSS = { ...CSS, ...cssParams };

  // ── Phase 0: 确保 Pretext 已加载 ──
  await ensurePretext();

  // ── Phase 1: 一次性 Prepare ──
  console.log('  [Pretext] 开始测量所有段落文字...');
  const handles = prepareAtoms(atoms, font, mergedCSS);
  const hasPretext = handles.some(h => h !== null);
  console.log(`  [Pretext] 完成 ${handles.length} 段文字测量 (${hasPretext ? 'Pretext 可用' : '降级到纯 Playwright'})`);

  const pages = [];
  let startIdx = 0;

  // 复用 page 实例（性能优化）
  const page = await browser.newPage({ viewport: { width: viewportWidth, height: 1440 } });

  try {
    // ── Phase 2+3: 逐页预判 + 验证 ──
    while (startIdx < atoms.length) {
      let endIdx = startIdx;
      let accumulatedPretextHeight = 0;
      let accumulatedBrCount = 0;

      if (hasPretext) {
        // Phase 2: Pretext 线性预判（纯 CPU，无 DOM）
        while (endIdx < atoms.length) {
          const atom = atoms[endIdx];

          // chart 类型的原子段用 SVG viewBox 高度替代 Pretext 文本测量
          if (atom.type === 'chart') {
            const chartH = getChartHeight(atom);
            const paragraphCount = endIdx - startIdx + 1;
            const estimated = estimateScrollHeight(
              accumulatedPretextHeight + chartH,
              paragraphCount,
              accumulatedBrCount,
              mergedCSS,
            );
            if (estimated <= usableHeight) {
              accumulatedPretextHeight += chartH;
              endIdx++;
            } else {
              break; // 图表独占一页
            }
            continue; // 跳过 Pretext layout
          }

          // 非文本原子段（图表已处理），Pretext 无法测量
          if (atom.type === 'table' || atom.type === 'image') {
            if (endIdx === startIdx) {
              // 非文本元素只能独占一页
              break;
            } else {
              // 之前的文本已经够一页了
              break;
            }
          }

          const handle = handles[endIdx];
          if (!handle) {
            // 该段 Pretext 准备失败，走 Playwright 验证流程
            break;
          }

          const atomText = atom.text || '';
          const atomBrCount = countBreaks(atom.html || '');

          try {
            const result = _layout(handle, mergedCSS.contentWidth, mergedCSS.lineHeight);

            const paragraphCount = endIdx - startIdx + 1;
            const estimatedHeight = estimateScrollHeight(
              accumulatedPretextHeight + result.height,
              paragraphCount,
              accumulatedBrCount + atomBrCount,
              mergedCSS,
            );

            if (estimatedHeight <= usableHeight) {
              // 装得下，继续累加
              accumulatedPretextHeight += result.height;
              accumulatedBrCount += atomBrCount;
              endIdx++;
            } else {
              // 装不下了，回退一段
              endIdx--;
              break;
            }
          } catch (layoutErr) {
            console.warn(`  [Pretext] layout 失败 (idx=${endIdx}): ${layoutErr.message}`);
            break;
          }
        }
      }

      // 边界保护: endIdx 至少等于 startIdx
      if (endIdx < startIdx) {
        endIdx = startIdx;
      }

      // Phase 3: Playwright 验证（1 次测量）
      const html = pageWrapperHTML(atoms, startIdx, endIdx, options);
      let scrollHeight = await measureHeight(page, html);

      // 如果溢出，回退一段并重新验证（最多一次回退）
      if (scrollHeight > usableHeight && endIdx > startIdx) {
        console.log(`  [Pretext] ⚠️ 预测偏差，回退一段 (page ${pages.length + 1})`);
        endIdx--;
        const fallbackHtml = pageWrapperHTML(atoms, startIdx, endIdx, options);
        scrollHeight = await measureHeight(page, fallbackHtml);
      }

      // 处理极端情况：一个原子段就溢出
      if (scrollHeight > usableHeight && endIdx === startIdx) {
        const atom = atoms[startIdx];
        if (atom.type === 'paragraph' || atom.type === 'text' || !atom.type) {
          // 对长文本段落，按句号分割
          const subAtoms = splitAtom(atom);
          atoms.splice(startIdx, 1, ...subAtoms);
          // 重新处理当前页（需要重新 prepare handles）
          // 对于新插入的子段，标记为需要重新 prepare
          continue;
        }
        // 不可分割的原子段（图表等）→ 独占一页，标记 overflow
        pages.push({ startIdx, endIdx: startIdx, overflow: true, measuredHeight: scrollHeight });
        startIdx++;
      } else {
        pages.push({
          startIdx,
          endIdx,
          pretextHeight: accumulatedPretextHeight || undefined,
          measuredHeight: scrollHeight,
        });
        startIdx = endIdx + 1;
      }

      if (onProgress) {
        onProgress(pages.length, null, startIdx, atoms.length);
      }
    }
  } finally {
    await page.close();
  }

  return pages;
}

// ----------------------------------------------------------------------------
// splitAtom — 当段落一整段就溢出一页时，按句号/逗号分割
// ----------------------------------------------------------------------------
function splitAtom(atom) {
  const text = atom.text || '';
  if (!text) return [atom];

  // 按句号/问号/感叹号/分号分割
  const sentences = text.match(/[^。！？；\n]+[。！？；\n]?/g) || [text];

  const result = [];
  for (const s of sentences) {
    if (!s.trim()) continue;
    if (s.length > 100) {
      // 按逗号进一步分割
      const parts = s.split(/(?<=[，、])/);
      for (const p of parts) {
        if (p.trim()) {
          result.push({
            ...atom,
            index: -1,
            html: p.trim(),
            text: p.trim(),
          });
        }
      }
    } else {
      result.push({
        ...atom,
        index: -1,
        html: s.trim(),
        text: s.trim(),
      });
    }
  }
  return result;
}

// ----------------------------------------------------------------------------
// getPageHTML — 根据原子段范围和 wrapper 生成完整 HTML
// ----------------------------------------------------------------------------
function getPageHTML(atoms, startIdx, endIdx, wrapperFn, options) {
  const slice = atoms.slice(startIdx, endIdx + 1);
  return wrapperFn(slice, startIdx, endIdx, options);
}

module.exports = {
  smartPaginateWithPretext,
  prepareAtoms,
  estimateScrollHeight,
  countBreaks,
  getChartHeight,
  splitAtom,
  getPageHTML,
  getUsableHeight,
  CSS,
};
