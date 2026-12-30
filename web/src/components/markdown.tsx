import "katex/dist/katex.min.css"
import "./code.css"
import { memo, useRef } from "react"
import Markdown, { type Components } from "react-markdown"
import rehypeHighlight from "rehype-highlight"
import rehypeKatex from "rehype-katex"
import remarkGfm from "remark-gfm"
import remarkMath from "remark-math"
import { formulas } from "../lib/math"
import { CopyButton } from "./common"

function CodeBlock({ children }: { children?: React.ReactNode }) {
  const pre = useRef<HTMLPreElement>(null)
  const className = (children as { props?: { className?: string } } | null)?.props?.className ?? ""
  return (
    <div className="bg-card my-3 overflow-hidden rounded-lg border">
      <div className="text-muted-foreground flex items-center justify-between border-b py-0.5 pr-1 pl-3 text-xs">
        {/language-(\S+)/.exec(className)?.[1] ?? "text"}
        <CopyButton variant="ghost" className="h-7 text-xs" text={() => pre.current?.textContent ?? ""} />
      </div>
      <pre ref={pre} className="overflow-x-auto p-3 font-mono text-[0.8rem] leading-relaxed">
        {children}
      </pre>
    </div>
  )
}

const link = (href: string | undefined, children: React.ReactNode) => (
  <a href={href} target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-2">
    {children}
  </a>
)
const components: Components = {
  a: ({ href, children }) => link(href, children),
  // A picture from the web would tell its server about you, and doesn't work offline.
  img: ({ src, alt }) => link(typeof src === "string" ? src : undefined, alt || "Picture"),
  pre: CodeBlock,
  code: ({ className, children }) => <code className={className ?? "bg-muted rounded px-1 py-0.5 font-mono text-[0.85em]"}>{children}</code>,
  // A single line break stays one, as chat models expect.
  p: ({ children }) => <p className="my-3 whitespace-pre-line first:mt-0 last:mb-0">{children}</p>,
  ul: ({ children }) => <ul className="my-3 list-disc space-y-1 pl-6">{children}</ul>,
  ol: ({ children, start }) => <ol start={start} className="my-3 list-decimal space-y-1 pl-6">{children}</ol>,
  blockquote: ({ children }) => <blockquote className="text-muted-foreground my-3 border-l-2 pl-4">{children}</blockquote>,
  hr: () => <hr className="my-5" />,
  h1: ({ children }) => <h2 className="mt-6 mb-2 text-xl font-semibold first:mt-0">{children}</h2>,
  h2: ({ children }) => <h3 className="mt-6 mb-2 text-lg font-semibold first:mt-0">{children}</h3>,
  h3: ({ children }) => <h4 className="mt-5 mb-2 text-base font-semibold first:mt-0">{children}</h4>,
  h4: ({ children }) => <h5 className="mt-4 mb-1 font-semibold first:mt-0">{children}</h5>,
  table: ({ children }) => (
    <div className="my-3 overflow-x-auto rounded-lg border">
      <table className="w-full text-left">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="bg-muted">{children}</thead>,
  th: ({ children, style }) => <th style={style} className="border-b px-3 py-1.5 font-medium">{children}</th>,
  td: ({ children, style }) => <td style={style} className="border-b px-3 py-1.5 align-top [tr:last-child>&]:border-b-0">{children}</td>,
}

/** Text as the model wrote it. HTML in it is shown as text, never as HTML. ``more``: other ways to show some of it; it has to stay the same object. */
export const Reply = memo(function Reply({ text, more, change = (text) => text }: { text: string; more?: Components; change?: (text: string) => string }) {
  return (
    <div className="text-[0.925rem] leading-relaxed break-words">
      <Markdown remarkPlugins={[remarkGfm, [remarkMath, { singleDollarTextMath: false }]]} rehypePlugins={[[rehypeKatex, { strict: false }], [rehypeHighlight, { plainText: ["text", "txt"] }]]} components={more ? { ...components, ...more } : components}>
        {change(formulas(text))}
      </Markdown>
    </div>
  )
})
