// 隙间 WebUI — 消息 Markdown 渲染（无依赖，先转义再拼标签）

export function escapeHTML(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeHref(url) {
  return /^(https?:\/\/|mailto:)/i.test(url) ? url : "";
}

/** 行内：代码、链接、删除线、粗体、斜体。输入已经过 HTML 转义。 */
function renderInline(escaped) {
  const codes = [];
  let text = escaped.replace(/`([^`]+)`/g, (_, code) => {
    codes.push(code);
    return `\u0000${codes.length - 1}\u0000`;
  });
  text = text.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (match, label, href) => {
    const safe = safeHref(href);
    return safe ? `<a href="${safe}" target="_blank" rel="noopener noreferrer">${label}</a>` : match;
  });
  text = text
    .replace(/~~([^~]+)~~/g, "<del>$1</del>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>")
    .replace(/(^|[^_\w])_([^_\n]+)_/g, "$1<em>$2</em>");
  return text.replace(/\u0000(\d+)\u0000/g, (_, index) => `<code>${codes[Number(index)]}</code>`);
}

function splitTableRow(line) {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => cell.trim());
}

/**
 * 够用的 Markdown 渲染：标题、列表、引用、分隔线、表格、围栏代码、行内代码、
 * 链接、粗体、斜体、删除线。全部先转义再拼标签，不注入 HTML。
 */
export function renderMarkdown(text) {
  const lines = String(text).replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let paragraph = [];
  let i = 0;

  const flush = () => {
    if (paragraph.length === 0) return;
    const inline = renderInline(escapeHTML(paragraph.join("\n"))).replace(/\n/g, "<br>");
    out.push(`<p>${inline}</p>`);
    paragraph = [];
  };

  while (i < lines.length) {
    const line = lines[i];

    const fence = line.match(/^\s*```([\w+-]*)\s*$/);
    if (fence) {
      flush();
      const language = fence[1];
      const code = [];
      i += 1;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) {
        code.push(lines[i]);
        i += 1;
      }
      i += 1;
      out.push(
        `<pre><code${language ? ` class="language-${language}"` : ""}>${escapeHTML(code.join("\n"))}</code></pre>`
      );
      continue;
    }

    if (/^\s*$/.test(line)) {
      flush();
      i += 1;
      continue;
    }

    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      flush();
      const level = heading[1].length;
      out.push(`<h${level}>${renderInline(escapeHTML(heading[2]))}</h${level}>`);
      i += 1;
      continue;
    }

    if (/^\s*([-*_])\s*(?:\1\s*){2,}$/.test(line)) {
      flush();
      out.push("<hr>");
      i += 1;
      continue;
    }

    if (/^\s*>/.test(line)) {
      flush();
      const quote = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) {
        quote.push(lines[i].replace(/^\s*>\s?/, ""));
        i += 1;
      }
      out.push(`<blockquote>${renderMarkdown(quote.join("\n"))}</blockquote>`);
      continue;
    }

    if (
      line.includes("|") &&
      i + 1 < lines.length &&
      /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(lines[i + 1])
    ) {
      flush();
      const header = splitTableRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes("|") && !/^\s*$/.test(lines[i])) {
        rows.push(splitTableRow(lines[i]));
        i += 1;
      }
      const head = header.map((cell) => `<th>${renderInline(escapeHTML(cell))}</th>`).join("");
      const bodyRows = rows
        .map((row) => `<tr>${row.map((cell) => `<td>${renderInline(escapeHTML(cell))}</td>`).join("")}</tr>`)
        .join("");
      out.push(`<table><thead><tr>${head}</tr></thead><tbody>${bodyRows}</tbody></table>`);
      continue;
    }

    if (/^\s*(?:[-*+]|\d+[.)])\s+/.test(line)) {
      flush();
      const ordered = /^\s*\d+[.)]\s+/.test(line);
      const items = [];
      let current = null;
      while (i < lines.length) {
        const item = lines[i].match(/^\s*(?:[-*+]|\d+[.)])\s+(.*)$/);
        if (item) {
          if (current !== null) items.push(current);
          current = item[1];
          i += 1;
          continue;
        }
        if (current !== null && /^\s{2,}\S/.test(lines[i])) {
          current += `\n${lines[i].trim()}`;
          i += 1;
          continue;
        }
        break;
      }
      if (current !== null) items.push(current);
      const tag = ordered ? "ol" : "ul";
      const list = items
        .map((item) => `<li>${renderInline(escapeHTML(item)).replace(/\n/g, "<br>")}</li>`)
        .join("");
      out.push(`<${tag}>${list}</${tag}>`);
      continue;
    }

    paragraph.push(line);
    i += 1;
  }

  flush();
  return out.join("");
}

