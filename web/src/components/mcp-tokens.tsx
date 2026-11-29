import { useState, type FormEvent } from "react"
import { Check, Copy, Loader2, Plus, Trash2 } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { useCreateToken, useDeleteToken, useTokens, type NewApiToken } from "@/lib/api"
import { ago } from "@/lib/format"

const connectCommand = (token: string) =>
  `claude mcp add --transport http ytiq ${window.location.origin}/mcp --header "Authorization: Bearer ${token}"`

/** Tokens that let Claude reach ytiq over MCP. A new token is shown once, inside the command to paste. */
export function McpTokens() {
  const { data: tokens = [] } = useTokens()
  const create = useCreateToken()
  const remove = useDeleteToken()
  const [name, setName] = useState("")
  const [created, setCreated] = useState<NewApiToken | null>(null)

  const submit = (e: FormEvent) => {
    e.preventDefault()
    create.mutate(name.trim() || "Claude", {
      onSuccess: (t) => {
        setCreated(t)
        setName("")
      },
    })
  }

  return (
    <div className="flex flex-col gap-4">
      {created && (
        <div className="flex flex-col gap-2 rounded-xl border bg-muted/40 p-3">
          <p className="text-sm font-medium">Run this in a terminal to connect Claude Code</p>
          <CopyBlock text={connectCommand(created.token)} />
          <p className="text-xs text-muted-foreground">The token is only shown now. If you lose it, make a new one and delete this one.</p>
        </div>
      )}

      <form onSubmit={submit} className="flex gap-2">
        <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Name, like Laptop" aria-label="Token name" className="max-w-64" />
        <Button type="submit" variant="outline" disabled={create.isPending}>
          {create.isPending ? <Loader2 className="animate-spin" /> : <Plus />}
          New token
        </Button>
      </form>

      {tokens.length > 0 && (
        <ul className="flex flex-col divide-y rounded-lg border">
          {tokens.map((t) => (
            <li key={t.id} className="flex items-center gap-3 px-3 py-2 text-sm">
              <span className="min-w-0 flex-1">
                <span className="font-medium">{t.name}</span>{" "}
                <code className="text-xs text-muted-foreground">{t.prefix}…</code>
              </span>
              <span className="text-xs text-muted-foreground">{t.last_used_at ? `Used ${ago(t.last_used_at)}` : "Never used"}</span>
              <Button
                size="icon-xs"
                variant="ghost"
                aria-label={`Delete ${t.name}`}
                disabled={remove.isPending}
                onClick={() => {
                  remove.mutate(t.id)
                  if (created?.id === t.id) setCreated(null)
                }}
              >
                <Trash2 />
              </Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function CopyBlock({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    await navigator.clipboard.writeText(text)
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1500)
  }
  return (
    <div className="flex items-start gap-2">
      <code className="min-w-0 flex-1 rounded-lg bg-background p-2 text-xs break-all ring-1 ring-foreground/10">{text}</code>
      <Button size="icon-sm" variant="outline" aria-label="Copy command" onClick={copy}>
        {copied ? <Check /> : <Copy />}
      </Button>
    </div>
  )
}
