import { Label } from "@/components/ui/label"
import { KeyField } from "@/components/key-field"
import { SupadataKeyGuide, YouTubeKeyGuide } from "@/components/key-guides"
import { McpTokens } from "@/components/mcp-tokens"
import { PageBody, PageHeader, SectionLabel } from "@/components/page"
import { useSettings } from "@/lib/api"

export function SettingsPage() {
  const { data: settings } = useSettings()

  return (
    <>
      <PageHeader title="Settings" description="API keys and Claude connections. Keys are stored in ytiq's database." />
      <PageBody className="flex max-w-xl flex-col gap-10">
        <section className="flex flex-col gap-3">
          <SectionLabel>YouTube</SectionLabel>
          <Label>YouTube API key</Label>
          <KeyField name="youtube_api_key" state={settings?.youtube_api_key} placeholder="AIza…" />
          <details className="text-sm">
            <summary className="cursor-pointer text-muted-foreground">How to get one</summary>
            <div className="mt-3">
              <YouTubeKeyGuide />
            </div>
          </details>
        </section>

        <section className="flex flex-col gap-3">
          <SectionLabel>Claude</SectionLabel>
          <p className="text-sm text-muted-foreground">
            Claude reads ytiq over MCP: outliers, title patterns, thumbnails and boards. Make a token for each computer you use
            Claude on.
          </p>
          <McpTokens />
        </section>

        <section className="flex flex-col gap-2">
          <SectionLabel>Transcripts</SectionLabel>
          <Label>Supadata key</Label>
          <SupadataKeyGuide />
          <KeyField name="supadata_api_key" state={settings?.supadata_api_key} placeholder="sd_…" />
        </section>
      </PageBody>
    </>
  )
}
