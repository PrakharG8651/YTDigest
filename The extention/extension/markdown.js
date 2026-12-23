// Safe lightweight Markdown renderer with clickable [MM:SS] timestamp pills.

function escapeHtml(raw) {
  return String(raw || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function timestampToSeconds(label) {
  const clean = String(label || "").replace(/[\[\]]/g, "").trim();
  const parts = clean.split(":").map((p) => Number(p));
  if (parts.some((n) => Number.isNaN(n))) return 0;
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  return 0;
}

function renderInline(text) {
  let html = escapeHtml(text);

  // Inline code first so timestamps inside code remain untouched.
  const codeTokens = [];
  html = html.replace(/`([^`]+)`/g, (_m, code) => {
    const idx = codeTokens.push(`<code>${code}</code>`) - 1;
    return `@@CODE_${idx}@@`;
  });

  // Bold & italic
  html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/\*([^*\n]+)\*/g, "<em>$1</em>");

  // Clickable YouTube timestamp pills: [04:12] or [1:02:15]
  html = html.replace(/\[(\d{1,2}:\d{2}(?::\d{2})?)\]/g, (_m, label) => {
    const secs = timestampToSeconds(label);
    return `<button type="button" class="ts-pill" data-seek-seconds="${secs}" title="Jump video to ${label}">${label}</button>`;
  });

  // Restore inline code
  html = html.replace(/@@CODE_(\d+)@@/g, (_m, idx) => codeTokens[Number(idx)] || "");
  return html;
}

export function renderMarkdown(source) {
  const text = String(source || "").replace(/\r\n/g, "\n");
  if (!text.trim()) return "";

  const codeBlocks = [];
  const withPlaceholders = text.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_m, lang, code) => {
    const safeLang = escapeHtml(lang || "code");
    const safeCode = escapeHtml(code.replace(/\n$/, ""));
    const idx =
      codeBlocks.push(
        `<pre class="md-pre"><div class="md-code-lang">${safeLang}</div><code>${safeCode}</code></pre>`
      ) - 1;
    return `\n@@BLOCK_${idx}@@\n`;
  });

  const lines = withPlaceholders.split("\n");
  const out = [];
  let inUl = false;
  let inOl = false;

  const closeLists = () => {
    if (inUl) {
      out.push("</ul>");
      inUl = false;
    }
    if (inOl) {
      out.push("</ol>");
      inOl = false;
    }
  };

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) {
      closeLists();
      continue;
    }

    const blockMatch = line.match(/^@@BLOCK_(\d+)@@$/);
    if (blockMatch) {
      closeLists();
      out.push(codeBlocks[Number(blockMatch[1])] || "");
      continue;
    }

    const headingMatch = line.match(/^(#{1,3})\s+(.+)$/);
    if (headingMatch) {
      closeLists();
      const level = Math.min(4, headingMatch[1].length + 1);
      out.push(`<h${level} class="md-h">${renderInline(headingMatch[2])}</h${level}>`);
      continue;
    }

    if (/^[-*]\s+/.test(line)) {
      if (inOl) {
        out.push("</ol>");
        inOl = false;
      }
      if (!inUl) {
        out.push('<ul class="md-list">');
        inUl = true;
      }
      out.push(`<li>${renderInline(line.replace(/^[-*]\s+/, ""))}</li>`);
      continue;
    }

    if (/^\d+\.\s+/.test(line)) {
      if (inUl) {
        out.push("</ul>");
        inUl = false;
      }
      if (!inOl) {
        out.push('<ol class="md-list">');
        inOl = true;
      }
      out.push(`<li>${renderInline(line.replace(/^\d+\.\s+/, ""))}</li>`);
      continue;
    }

    if (line.startsWith(">")) {
      closeLists();
      out.push(`<blockquote class="md-quote">${renderInline(line.replace(/^>\s?/, ""))}</blockquote>`);
      continue;
    }

    closeLists();
    out.push(`<p class="md-p">${renderInline(line)}</p>`);
  }

  closeLists();
  return out.join("");
}
