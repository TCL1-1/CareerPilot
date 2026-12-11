export type AgentMode = 'react' | 'auto' | 'plan' | 'supervisor' | 'langgraph'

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

export interface PendingApproval {
  checkpoint_id: string
  tool_call_id: string
  name: string
  arguments: unknown
  pending_calls: { id: string; name: string; arguments: unknown }[]
  resolved?: 'approved' | 'rejected'
}

export interface PlanStepItem {
  id: number
  title: string
  tools: string[]
  status: 'pending' | 'running' | 'done'
}

export interface ExecutionPlan {
  goal: string
  steps: PlanStepItem[]
}

export interface HandoffItem {
  from: string
  to: string
  title?: string
  task: string
  parallel?: boolean
  reason?: string
}

export interface ReflectionInfo {
  grounded: boolean
  issues: string[]
  revised: boolean
}

export interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
  steps: ToolStep[]
  outputs: StructuredOutput[]
  approval?: PendingApproval | null
  plan?: ExecutionPlan | null
  handoffs?: HandoffItem[]
  reflection?: ReflectionInfo | null
  pending?: boolean
  error?: string
  meta?: {
    trace_id?: string
    mode?: string
    paused?: boolean
    checkpoint_id?: string | null
    steps: number
    latency_ms: number
    first_token_ms: number | null
    tokens: number
    saved_tokens?: number
    folded_tools?: number
    summarized_turns?: number
    cost_cny?: number
  }
}

export interface TraceSpan {
  span_id: string
  name: string
  kind: 'llm' | 'tool' | 'rag' | 'context' | 'memory' | 'agent'
  offset_ms: number
  duration_ms: number
  status: string
  error?: string | null
  input_preview?: string
  output_preview?: string
  meta?: Record<string, unknown>
}

export interface TraceItem {
  trace_id: string
  session_id: string
  model: string
  prompt_version: string
  user_message: string
  status: string
  steps: number
  prompt_tokens: number
  completion_tokens: number
  cache_hit_tokens: number
  saved_tokens: number
  cost_cny: number
  latency_ms: number
  first_token_ms: number | null
  created_at: string
  spans?: TraceSpan[]
}

export interface TraceSummary {
  total_requests: number
  error_rate: number
  total_tokens: number
  total_saved_tokens: number
  cache_hit_rate: number
  total_cost_cny: number
  avg_cost_cny: number
  latency_p50_ms: number
  latency_p95_ms: number
  avg_steps: number
  langfuse_enabled: boolean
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
