// 极简 HTML → 假 DOM 构建器。
//
// 只服务一件事：把 index.html 的骨架装进测试用的假 DOM，让 app.js 的启动流程
// 能被真实跑一遍（视图容器、按钮 id、模板这些都在骨架里）。
// 不做容错，认不出的写法直接抛错——那是 index.html 写错了，应该当场发现。

const VOID_TAGS = new Set(["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"]);
const RAW_TEXT_TAGS = new Set(["script", "style"]);

function parseAttributes(text) {
  const attributes = [];
  const pattern = /([\w:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    attributes.push({
      name: match[1],
      value: match[2] ?? match[3] ?? match[4] ?? "",
    });
  }
  return attributes;
}

function decodeEntities(text) {
  return text
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&");
}

/** 把一段 HTML 挂到 document.body 上。 */
export function buildDOMFromHTML(html, document) {
  const source = String(html)
    .replace(/<!doctype[^>]*>/gi, "")
    .replace(/<!--[\s\S]*?-->/g, "");

  const stack = [document.body];
  const tagPattern = /<(\/?)([a-zA-Z][\w:-]*)((?:"[^"]*"|'[^']*'|[^>])*?)(\/?)>/g;
  let cursor = 0;
  let match;

  const pushText = (raw) => {
    const text = decodeEntities(raw);
    if (!text.trim()) return;
    stack[stack.length - 1].append(document.createTextNode(text));
  };

  while ((match = tagPattern.exec(source)) !== null) {
    const [full, closing, name, attributeText, selfClosing] = match;
    const before = source.slice(cursor, match.index);
    if (before) pushText(before);
    cursor = match.index + full.length;

    const tag = name.toLowerCase();
    if (closing) {
      // 关掉最近的一个同名元素。
      for (let index = stack.length - 1; index > 0; index -= 1) {
        if (stack[index].tagName.toLowerCase() === tag) {
          stack.length = index;
          break;
        }
      }
      continue;
    }

    const node = document.createElement(tag);
    for (const attribute of parseAttributes(attributeText)) {
      if (attribute.name === "hidden") node.hidden = true;
      else node.setAttribute(attribute.name, attribute.value);
    }
    stack[stack.length - 1].append(node);

    if (VOID_TAGS.has(tag) || selfClosing) continue;
    if (RAW_TEXT_TAGS.has(tag)) {
      const end = source.toLowerCase().indexOf(`</${tag}`, cursor);
      cursor = end < 0 ? source.length : end;
      tagPattern.lastIndex = cursor;
      continue;
    }
    stack.push(node);
  }

  return document.body;
}
