/** Code spans and blocks, in which nothing is a formula. An unfinished block counts: it is still being written. */
const CODE = /(^|\n)[ \t]*(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:\n[ \t]*\2[`~]*[ \t]*(?=\n|$)|$)|(`+)(?!`)[\s\S]*?[^`]\3(?!`)/g

const ALONE = /^([ \t]*)(?:\$\$([^$]+?)\$\$|\\\[([\s\S]+?)\\\])[ \t]*([.,;:]?)[ \t]*$/gm
const INLINE = /\$\$([^$]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)/g
// Not prices or paths: nothing like "$5 and $10" or "$HOME/$USER".
const DOLLAR = /(?<![\w$\\])\$(?=[^\s$])((?:\\.|[^\\$`\n])+)(?<!\s)\$(?![\w$])/g

/**
 * Models write formulas as \(x\), \[x\], $x$ and $$x$$. This turns all of them into the $$ form, the only one the
 * Markdown parser is told about: with a line for each $$ when the formula is on its own, which displays it large.
 */
export const formulas = (text: string) => outsideCode(text, convert)

/** Changes a text, but not the code in it. */
export function outsideCode(text: string, change: (part: string) => string): string {
  let out = ""
  let at = 0
  for (const m of text.matchAll(CODE)) {
    out += change(text.slice(at, m.index)) + m[0]
    at = m.index + m[0].length
  }
  return out + change(text.slice(at))
}

/** A formula on lines of its own. Its lines keep the indent, so that it stays in the list item it is in. */
function block(_: string, indent: string, dollars: string | undefined, brackets: string | undefined, end: string) {
  const lines = (dollars ?? brackets ?? "").trim().split("\n").map((line) => line.trim())
  return ["$$", ...lines, "$$", ...(end ? [end] : [])].map((line) => indent + line).join("\n")
}

function convert(text: string): string {
  return text
    .replace(ALONE, block)
    .split(/(^[ \t]*\$\$\n[\s\S]*?\n[ \t]*\$\$$)/m)
    .map((part, i) => (i % 2 ? part : part.replace(INLINE, (_, a, b, c) => `$$${(a ?? b ?? c).trim()}$$`).replace(DOLLAR, (_, a) => `$$${a}$$`)))
    .join("")
}
