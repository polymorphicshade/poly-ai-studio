import { expect, test } from "vitest"
import { formulas } from "./math"

test.each([
  ["inline, both ways", "so $a+b$ and \\(c\\).", "so $$a+b$$ and $$c$$."],
  ["prices and paths stay", "from $5 to $10, in $HOME/$USER", "from $5 to $10, in $HOME/$USER"],
  ["on its own line", "See:\n\\[ x^2 \\]\nok", "See:\n$$\nx^2\n$$\nok"],
  ["on its own line with dollars", "$$x$$", "$$\nx\n$$"],
  ["already on several lines", "$$\nx\ny\n$$", "$$\nx\ny\n$$"],
  ["in a list item", "- a\n  \\[\n  x\n  \\]", "- a\n  $$\n  x\n  $$"],
  ["in a sentence", "a \\[x\\] b", "a $$x$$ b"],
  ["inline code stays", "`$a$` and ``\\(b`c\\)`` but $d$", "`$a$` and ``\\(b`c\\)`` but $$d$$"],
  ["code blocks stay", "```sh\necho $a$ \\(b\\)\n```\n$c$", "```sh\necho $a$ \\(b\\)\n```\n$$c$$"],
  ["an unfinished code block stays", "```\n$a$", "```\n$a$"],
  ["an unfinished formula stays", "so \\(a", "so \\(a"],
])("%s", (_, text, expected) => expect(formulas(text)).toBe(expected))
