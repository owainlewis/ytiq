import { useState, type FormEvent } from "react"
import { Loader2, LogIn } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { FullPage, FullPageCard } from "@/components/full-page"
import { useLogin } from "@/lib/api"

/** Shown whenever nobody is signed in. `hasUsers` is false on a fresh install with no account yet. */
export function LoginPage({ hasUsers }: { hasUsers: boolean }) {
  const login = useLogin()
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")

  const submit = (e: FormEvent) => {
    e.preventDefault()
    login.mutate({ email, password })
  }

  return (
    <FullPage>
      <FullPageCard>
        <form onSubmit={submit} className="flex flex-col gap-5">
          <div className="flex flex-col gap-2">
            <h1 className="text-xl font-semibold tracking-tight">Sign in</h1>
            {hasUsers ? (
              <p className="text-sm text-muted-foreground">Use the email and password for your ytiq account.</p>
            ) : (
              <p className="text-sm text-muted-foreground">
                There's no account yet. In a terminal, run <code className="rounded bg-muted px-1 py-0.5">ytiq user add you@example.com</code>, then sign in here.
              </p>
            )}
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="email">Email</Label>
            <Input id="email" type="email" autoComplete="username" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="password">Password</Label>
            <Input
              id="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          {login.error && (
            <p role="alert" className="text-sm text-destructive">
              {login.error.message}
            </p>
          )}
          <Button type="submit" disabled={login.isPending}>
            {login.isPending ? <Loader2 className="animate-spin" /> : <LogIn />}
            Sign in
          </Button>
        </form>
      </FullPageCard>
    </FullPage>
  )
}
