export interface ToolStep {
  id: string
  name: string
  arguments: unknown
  ok?: boolean
  error?: string | null
  durationMs?: number
  result?: unknown
}

export interface StructuredOutput {
  type: 'job_profile' | 'match_report' | 'job_matches'
  data: Record<string, unknown>
}

export interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
  steps: ToolStep[]
  outputs: StructuredOutput[]
  pending?: boolean
  error?: string
  meta?: { steps: number; latency_ms: number; first_token_ms: number | null; tokens: number }
}
