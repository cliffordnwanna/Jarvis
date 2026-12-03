// Fire-and-forget report of how a voice attempt went (POST /voice/event). Never blocks, never throws, never carries speech or text.
// Neither the worker (asleep = no logs) nor the host's log retention keeps history, so this is what lets "sometimes it fails" be tied to
// idle time and to a deploy.
export type VoiceOutcome = 'listening' | 'waking_shown' | 'retry_shown' | 'failed' | 'ended'

export interface VoiceReport {
  outcome: VoiceOutcome
  seconds_to_listening?: number
  reason?: string
  room?: string
}

/** The body that is sent: only known fields, strings cut to the server's limits, the build id added. Exported for tests. */
export function buildVoiceReport(r: VoiceReport, build: string): Record<string, unknown> {
  const out: Record<string, unknown> = { outcome: r.outcome, build: build.slice(0, 40) }
  if (typeof r.seconds_to_listening === 'number' && Number.isFinite(r.seconds_to_listening) && r.seconds_to_listening >= 0) out.seconds_to_listening = Math.round(r.seconds_to_listening * 10) / 10
  if (r.reason) out.reason = r.reason.slice(0, 120)
  if (r.room) out.room = r.room.slice(0, 120)
  return out
}

export function reportVoice(baseUrl: string, accessToken: string | undefined, r: VoiceReport): void {
  if (!accessToken) return
  try {
    void fetch(`${baseUrl}/voice/event`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${accessToken}` },
      // Vercel's system variable, when "Automatically expose System Environment Variables" is on for the project; 'dev' means it is not.
      body: JSON.stringify(buildVoiceReport(r, (process.env.NEXT_PUBLIC_VERCEL_GIT_COMMIT_SHA || 'dev').slice(0, 7))),
      keepalive: true,
    }).catch(() => {})
  } catch {
    // reporting must never affect the call
  }
}
