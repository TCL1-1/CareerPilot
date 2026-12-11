import { defineStore } from 'pinia'
import { ref } from 'vue'
import { fetchEventSource } from '@microsoft/fetch-event-source'
import type { AgentMode, ChatMessage } from './types'

export const useChatStore = defineStore('chat', () => {
  const messages = ref<ChatMessage[]>([])
  const sessionId = ref<string | null>(null)
  const resumeId = ref<string | null>('r001')
  const mode = ref<AgentMode>('react')
  const busy = ref(false)

  function reset() {
    messages.value = []
    sessionId.value = null
  }

  function _handleSseEvent(msg: ChatMessage, evName: string, data: any, ctrl: AbortController) {
    switch (evName) {
      case 'session':
        if (data.session_id) sessionId.value = data.session_id
        break
      case 'step':
        msg.content = ''
        break
      case 'token':
        msg.content += data.text
        break
      case 'plan':
        msg.plan = data
        break
      case 'plan_step':
        if (msg.plan) {
          const st = msg.plan.steps.find((x) => x.id === data.id)
          if (st) st.status = data.status
        }
        break
      case 'handoff':
        msg.handoffs = msg.handoffs || []
        msg.handoffs.push(data)
        break
      case 'reflection':
        msg.reflection = data
        break
      case 'tool_call':
        msg.steps.push({ id: data.id, name: data.name, arguments: data.arguments })
        break
      case 'tool_result': {
        const s = msg.steps.find((x) => x.id === data.id)
        if (s) Object.assign(s, { ok: data.ok, error: data.error, durationMs: data.duration_ms, result: data.result })
        break
      }
      case 'approval_required':
        msg.approval = { ...data, resolved: undefined }
        msg.pending = false
        break
      case 'approval':
        if (msg.approval) {
          msg.approval.resolved = data.approved ? 'approved' : 'rejected'
        }
        break
      case 'output':
        msg.outputs.push(data)
        break
      case 'final':
        msg.content = data.content
        break
      case 'error':
        msg.error = data.message
        break
      case 'done':
        msg.meta = data
        msg.pending = false
        ctrl.abort()
        break
    }
  }

  async function send(text: string) {
    if (busy.value || !text.trim()) return
    busy.value = true
    messages.value.push({ role: 'user', content: text, steps: [], outputs: [] })
    messages.value.push({ role: 'assistant', content: '', steps: [], outputs: [], handoffs: [], pending: true })
    const msg = messages.value[messages.value.length - 1]
    const ctrl = new AbortController()

    try {
      await fetchEventSource('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message: text,
          session_id: sessionId.value,
          resume_id: resumeId.value,
          mode: mode.value,
        }),
        signal: ctrl.signal,
        openWhenHidden: true,
        onmessage(ev) {
          _handleSseEvent(msg, ev.event, JSON.parse(ev.data || '{}'), ctrl)
        },
        onerror(err) {
          throw err
        },
      })
    } catch (e) {
      if (msg.pending) msg.error = `连接失败：${e}`
    } finally {
      msg.pending = false
      busy.value = false
    }
  }

  async function resumeApproval(msg: ChatMessage, approved: boolean, reason?: string) {
    if (busy.value || !msg.approval || msg.approval.resolved) return
    busy.value = true
    msg.pending = true
    const cpId = msg.approval.checkpoint_id
    const ctrl = new AbortController()

    try {
      await fetchEventSource('/api/chat/resume', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          checkpoint_id: cpId,
          session_id: sessionId.value,
          approved,
          reason,
        }),
        signal: ctrl.signal,
        openWhenHidden: true,
        onmessage(ev) {
          _handleSseEvent(msg, ev.event, JSON.parse(ev.data || '{}'), ctrl)
        },
        onerror(err) {
          throw err
        },
      })
    } catch (e) {
      msg.error = `恢复执行失败：${e}`
    } finally {
      msg.pending = false
      busy.value = false
    }
  }

  return { messages, sessionId, resumeId, mode, busy, send, resumeApproval, reset }
})
