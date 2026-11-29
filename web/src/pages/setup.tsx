import { useState, type ReactNode } from "react"
import { ArrowRight, Check, KeyRound, Users } from "lucide-react"
import { useNavigate } from "react-router"

import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { AddChannelForm } from "@/components/add-channel-form"
import { FullPage, FullPageCard } from "@/components/full-page"
import { KeyField } from "@/components/key-field"
import { YouTubeKeyGuide } from "@/components/key-guides"
import { ChannelAvatar } from "@/components/video-card"
import { useChannels, useSettings } from "@/lib/api"
import { compact } from "@/lib/format"
import { cn } from "@/lib/utils"

const STEPS = ["Connect YouTube", "Add channels"]

/** First-run setup. Two steps, each one screen, then straight into the feed. */
export function SetupPage() {
  const { data: settings } = useSettings()
  const [step, setStep] = useState(0)

  return (
    <FullPage>
      <ol className="mb-6 flex items-center gap-2 text-xs">
        {STEPS.map((label, i) => (
          <li key={label} className="flex items-center gap-2">
            {i > 0 && <span className="h-px w-6 bg-border" />}
            <span
              className={cn(
                "flex items-center gap-1.5 rounded-full px-2.5 py-1",
                i === step ? "bg-background font-medium shadow-sm ring-1 ring-foreground/10" : "text-muted-foreground",
              )}
            >
              <span
                className={cn(
                  "flex size-4 items-center justify-center rounded-full text-[10px]",
                  i < step ? "bg-primary text-primary-foreground" : i === step ? "bg-foreground text-background" : "bg-muted",
                )}
              >
                {i < step ? <Check className="size-2.5" /> : i + 1}
              </span>
              <span className="hidden sm:inline">{label}</span>
            </span>
          </li>
        ))}
      </ol>

      <FullPageCard>
        {step === 0 && (
          <Step
            icon={<KeyRound className="size-5" />}
            title="Connect YouTube"
            description="ytiq reads public video stats with your own free YouTube API key. It takes about two minutes, and the key stays in your ytiq database."
          >
            <YouTubeKeyGuide />
            <div className="flex flex-col gap-2">
              <Label>Your YouTube API key</Label>
              <KeyField name="youtube_api_key" state={settings?.youtube_api_key} placeholder="AIza…" onSaved={() => setStep(1)} />
            </div>
            <p className="text-xs text-muted-foreground">
              Free: 10,000 units a day. Refreshing a channel costs about 3, so you can track hundreds.
            </p>
            {settings?.youtube_api_key.set && (
              <Button className="self-end" onClick={() => setStep(1)}>
                Continue <ArrowRight />
              </Button>
            )}
          </Step>
        )}

        {step === 1 && <ChannelsStep onBack={() => setStep(0)} />}
      </FullPageCard>
    </FullPage>
  )
}

function ChannelsStep({ onBack }: { onBack: () => void }) {
  const { data: channels = [] } = useChannels()
  const navigate = useNavigate()

  return (
    <Step
      icon={<Users className="size-5" />}
      title="Add the creators in your niche"
      description="Paste an @handle, a channel link, or any video link. Start with 3 to 5. ytiq pulls their last 50 videos and finds the outliers."
    >
      <AddChannelForm autoFocus />
      {channels.length > 0 && (
        <ul className="flex flex-col divide-y rounded-lg border">
          {channels.map((c) => (
            <li key={c.id} className="flex items-center gap-3 px-3 py-2 text-sm">
              <ChannelAvatar channelId={c.id} name={c.title} className="size-7" />
              <span className="min-w-0 flex-1 truncate font-medium">{c.title}</span>
              <span className="text-xs text-muted-foreground tabular-nums">{compact(c.subscriber_count)} subs</span>
              <Check className="size-4 text-emerald-600 dark:text-emerald-400" />
            </li>
          ))}
        </ul>
      )}
      <div className="flex items-center justify-between">
        <Button variant="ghost" onClick={onBack}>
          Back
        </Button>
        <Button onClick={() => navigate("/", { replace: true })} disabled={channels.length === 0}>
          Open my feed <ArrowRight />
        </Button>
      </div>
    </Step>
  )
}

function Step({
  icon,
  title,
  description,
  children,
}: {
  icon: ReactNode
  title: string
  description: string
  children: ReactNode
}) {
  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-col gap-2">
        <div className="flex size-10 items-center justify-center rounded-xl bg-muted">{icon}</div>
        <h1 className="mt-2 text-xl font-semibold tracking-tight">{title}</h1>
        <p className="text-sm text-muted-foreground">{description}</p>
      </div>
      {children}
    </div>
  )
}
