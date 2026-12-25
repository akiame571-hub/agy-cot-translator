type Tag = "h1" | "h2" | "h3" | "p" | "blockquote" | "ol" | "ul" | "li" | "strong"
  | "figure" | "figcaption" | "pre" | "code" | "span" | "div";
type Part = string | { tag: Tag; children: Part[]; className?: string };

function element(tag: Tag, children: Part[], className?: string): Part {
  return { tag, children, className };
}

// Delimiters are scanned left to right so a code span consumes its contents
// literally. Links, images and raw HTML have no special interpretation.
function inline(text: string): Part[] {
  const parts: Part[] = [];
  const token = /`([^`\n]+)`|\*\*(.+?)\*\*|\\\((.+?)\\\)|(?<![\\$])\$([^$\n]+?)\$(?!\$)/g;
  let start = 0;
  for (const match of text.matchAll(token)) {
    if (match.index > start) parts.push(text.slice(start, match.index));
    const [, code, bold, parens, dollar] = match;
    if (code !== undefined) parts.push(element("code", [code]));
    else if (bold !== undefined) parts.push(element("strong", inline(bold)));
    else parts.push(element("span", [parens ?? dollar], "math-inline"));
    start = match.index + match[0].length;
  }
  if (start < text.length) parts.push(text.slice(start));
  return parts;
}

function paragraphs(text: string): Part[] {
  const parts: Part[] = [];
  const pattern = /`[^`\n]*`|\$\$([\s\S]*?)\$\$|\\\[([\s\S]*?)\\\]/g;
  let start = 0;
  for (const match of text.matchAll(pattern)) {
    if (match[0].startsWith("`")) continue;
    const before = text.slice(start, match.index).trim();
    if (before) parts.push(element("p", inline(before)));
    parts.push(element("div", [(match[1] ?? match[2]).trim()], "math-block"));
    start = match.index + match[0].length;
  }
  const tail = text.slice(start).trim();
  if (tail) parts.push(element("p", inline(tail)));
  return parts;
}

const fence = /^\s*```(.*)$/;
const heading = /^(#{1,3})\s+(.+)$/;
const item = /^\s*([-*+]|\d+[.)])\s+(.+)$/;
const quote = /^\s*>\s?/;

export function parseMarkdown(source: string): Part[] {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const parts: Part[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i++];
    if (!line.trim()) continue;
    const open = fence.exec(line);
    const title = heading.exec(line);
    const first = item.exec(line);
    if (open) {
      const code = [];
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) code.push(lines[i++]);
      if (i < lines.length) i++;
      parts.push(element("figure", [
        element("figcaption", [open[1].trim() || "代码"]),
        element("pre", [element("code", [code.join("\n")])]),
      ]));
    } else if (title) {
      const tag = (["h1", "h2", "h3"] as const)[title[1].length - 1];
      parts.push(element(tag, inline(title[2])));
    } else if (first) {
      const numbered = /^\d/.test(first[1]);
      const children = [element("li", inline(first[2]))];
      while (i < lines.length) {
        const next = item.exec(lines[i]);
        if (!next || /^\d/.test(next[1]) !== numbered) break;
        children.push(element("li", inline(next[2])));
        i++;
      }
      parts.push(element(numbered ? "ol" : "ul", children));
    } else if (quote.test(line)) {
      const group = [line.replace(quote, "")];
      while (i < lines.length && quote.test(lines[i])) group.push(lines[i++].replace(quote, ""));
      parts.push(element("blockquote", paragraphs(group.join("\n"))));
    } else {
      const group = [line];
      const start = line.trim();
      const close = start === "$$" ? "$$" : start === "\\[" ? "\\]" : null;
      if (close) {
        while (i < lines.length && lines[i].trim() !== close && !fence.test(lines[i])) {
          group.push(lines[i++]);
        }
        if (lines[i]?.trim() === close) group.push(lines[i++]);
      } else {
        while (i < lines.length && lines[i].trim() && !fence.test(lines[i]) &&
          !heading.test(lines[i]) && !item.test(lines[i]) && !quote.test(lines[i])) {
          group.push(lines[i++]);
        }
      }
      parts.push(...paragraphs(group.join("\n")));
    }
  }
  return parts;
}

function toNode(part: Part): Node {
  if (typeof part === "string") return document.createTextNode(part);
  const node = document.createElement(part.tag);
  if (part.className) node.className = part.className;
  for (const child of part.children) node.append(toNode(child));
  return node;
}

export function renderMarkdown(source: string): DocumentFragment {
  const fragment = document.createDocumentFragment();
  for (const part of parseMarkdown(source)) fragment.append(toNode(part));
  return fragment;
}
