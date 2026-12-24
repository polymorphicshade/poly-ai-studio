import { useEffect, useState } from "react"
import { AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "./ui/alert-dialog"
import { Button } from "./ui/button"
import { Input } from "./ui/input"

type Question = { title: string; description?: string; action?: string; destructive?: boolean; input?: { value: string; placeholder?: string; password?: boolean } }
type Open = Question & { answer: (value: string | null) => void }

let show: (question: Open) => void = () => {}

/** Ask before doing something. */
export const confirm = (question: Omit<Question, "input">) => new Promise<boolean>((resolve) => show({ ...question, answer: (v) => resolve(v !== null) }))

/** Ask for a line of text; null when cancelled. */
export const ask = (question: Omit<Question, "input"> & { value?: string; placeholder?: string; password?: boolean }) =>
  new Promise<string | null>((resolve) => show({ ...question, input: { value: question.value ?? "", placeholder: question.placeholder, password: question.password }, answer: (v) => resolve(v?.trim() || null) }))

/** Shows what confirm() and ask() ask. Rendered once, at the root. */
export function Dialogs() {
  const [question, setQuestion] = useState<Open | null>(null)
  const [open, setOpen] = useState(false)
  const [text, setText] = useState("")
  useEffect(() => {
    show = (q) => {
      setQuestion(q)
      setText(q.input?.value ?? "")
      setOpen(true)
    }
  }, [])
  const close = (answer: string | null) => {
    setOpen(false)
    question?.answer(answer)
  }
  return (
    <AlertDialog open={open} onOpenChange={(o) => !o && close(null)}>
      <AlertDialogContent onOpenAutoFocus={(e) => question?.input && e.preventDefault()}>
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault()
            if (!question?.input || text.trim()) close(text)
          }}
        >
          <AlertDialogHeader>
            <AlertDialogTitle>{question?.title}</AlertDialogTitle>
            <AlertDialogDescription className={question?.description ? undefined : "sr-only"}>{question?.description ?? question?.title}</AlertDialogDescription>
          </AlertDialogHeader>
          {question?.input && <Input autoFocus aria-label={question.title} type={question.input.password ? "password" : "text"} value={text} placeholder={question.input.placeholder} onChange={(e) => setText(e.target.value)} onFocus={(e) => e.target.select()} />}
          <AlertDialogFooter>
            <AlertDialogCancel type="button">Cancel</AlertDialogCancel>
            <Button type="submit" variant={question?.destructive ? "destructive" : "default"} disabled={!!question?.input && !text.trim()}>
              {question?.action ?? "OK"}
            </Button>
          </AlertDialogFooter>
        </form>
      </AlertDialogContent>
    </AlertDialog>
  )
}
