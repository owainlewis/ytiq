import type { ReactNode } from "react"

/** The ytiq mark and name, above a centered card. Used by pages shown outside the app shell: login and setup. */
export function FullPage({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-svh flex-col items-center bg-muted/30 px-4 py-10 md:py-16">
      <div className="mb-8 flex items-center gap-2">
        <div className="flex size-8 items-center justify-center rounded-lg bg-primary text-primary-foreground">
          <svg viewBox="0 0 24 24" className="size-4 fill-current" aria-hidden>
            <path d="M8 5.5v13l10.5-6.5z" />
          </svg>
        </div>
        <span className="text-lg font-semibold tracking-tight">ytiq</span>
      </div>
      {children}
    </div>
  )
}

export function FullPageCard({ children }: { children: ReactNode }) {
  return <div className="w-full max-w-lg rounded-2xl bg-card p-6 shadow-sm ring-1 ring-foreground/10 md:p-8">{children}</div>
}
