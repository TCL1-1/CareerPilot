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
  meta?: {
    steps: number
    latency_ms: number
    first_token_ms: number | null
    tokens: number
    saved_tokens?: number
    folded_tools?: number
    summarized_turns?: number
  }
}

export interface MemoryItem {
  id: number
  mem_type: 'preference' | 'profile' | 'episodic'
  key_topic: string
  content: string
  importance: number
  status: string
  updated_at: string
}
