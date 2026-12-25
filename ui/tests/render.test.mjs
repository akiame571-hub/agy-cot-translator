import assert from "node:assert/strict";
import test from "node:test";
import { parseMarkdown, renderMarkdown } from "../src/render.ts";

function plain(part) {
  return typeof part === "string" ? part : part.children.map(plain).join("");
}

test("headings, paragraphs, emphasis and code are structured, including Chinese", () => {
  const parts = parseMarkdown("# 标题\n## 次级\n### 细节\n\n一段 **加粗 `x`**\n换行\n\n末段");
  assert.deepEqual(parts.map(p => p.tag), ["h1", "h2", "h3", "p", "p"]);
  assert.equal(parts[3].children[1].tag, "strong");
  assert.equal(parts[3].children[1].children[1].tag, "code");
  assert.equal(plain(parts[3]), "一段 加粗 x\n换行");
});

test("numbered lists, bullets and quote runs do not swallow adjacent blocks", () => {
  const parts = parseMarkdown("1. a\n2. b\n* c\n- d\n> hello\n> **there**\nlast");
  assert.deepEqual(parts.map(p => p.tag), ["ol", "ul", "blockquote", "p"]);
  assert.deepEqual(parts[0].children.map(plain), ["a", "b"]);
  assert.deepEqual(parts[1].children.map(plain), ["c", "d"]);
  assert.equal(plain(parts[2]), "hello\nthere");
});

test("fences have a language and keep code and whitespace literal", () => {
  const [figure, after] = parseMarkdown("```py\r\n  x = '$a$'\r\n**x**\r\n```\r\nnext");
  assert.equal(figure.tag, "figure");
  const [label, pre] = figure.children;
  assert.equal(plain(label), "py");
  assert.equal(pre.tag, "pre");
  assert.equal(pre.children[0].tag, "code");
  assert.equal(plain(pre), "  x = '$a$'\n**x**");
  assert.equal(plain(after), "next");
});

test("an unfinished streaming fence preserves all text through EOF", () => {
  const [, code] = parseMarkdown("before\n```\n# text\n> literal\n");
  assert.equal(plain(code.children[1]), "# text\n> literal\n");
});

test("inline and display math preserve TeX without interpreting tags or code", () => {
  const parts = parseMarkdown("A $x^2$ and \\(y < z\\) `$$code$$`\n\n$$\n- 2x\n+ 1\n$$\n\\[\\frac{a}{b}\\]");
  assert.deepEqual(parts[0].children.filter(x => x.className === "math-inline").map(plain), ["x^2", "y < z"]);
  assert.equal(parts[0].children.at(-1).tag, "code");
  assert.deepEqual(parts.slice(1).map(p => p.className), ["math-block", "math-block"]);
  assert.deepEqual(parts.slice(1).map(plain), ["- 2x\n+ 1", "\\frac{a}{b}"]);
});

test("untrusted HTML, language labels and URL schemes only reach text nodes", t => {
  const tags = [];
  const text = [];
  const parent = () => ({ append() {} });
  t.after(() => { delete globalThis.document; });
  globalThis.document = {
    createDocumentFragment: parent,
    createElement(tag) { tags.push(tag); return parent(); },
    createTextNode(value) { text.push(value); return {}; },
  };
  renderMarkdown("<img onerror=alert(1)> [x](javascript:bad) ![](data:text/html,xx)\n\n" +
    "```<script>\n</code><svg onload=bad>\n```\n$$<iframe>$$");
  assert.deepEqual(tags, ["p", "figure", "figcaption", "pre", "code", "div"]);
  assert.match(text.join(""), /javascript:bad.*data:text\/html.*<script>.*<svg onload=bad>.*<iframe>/);
});
