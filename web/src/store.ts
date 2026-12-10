import { defineStore } from 'pinia'
import { ref } from 'vue'
import { fetchEventSource } from '@microsoft/fetch-event-source'
import type { ChatMessage } from './types'

export const useChatStore = defineStore('chat', () => {
  const messages = ref<ChatMessage[]>([])
  const sessionId = ref<string | null>(null)
  const resumeId = ref<string | null>('r001')
  const busy = ref(false)

  function reset() {
    messages.value = []
    sessionId.value = null
  }

  async function send(text: string) {
    if (busy.value || !text.trim()) return
    busy.value = true
    messages.value.push({ role: 'user', content: text, steps: [], outputs: [] })
    messages.value.push({ role: 'assistant', content: '', steps: [], outputs: [], pending: true })
    const msg = messages.value[messages.value.length - 1]
    const ctrl = new AbortController()

    try {
      await fetchEventSource('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text, session_id: sessionId.value, resume_id: resumeId.value }),
        signal: ctrl.signal,
        openWhenHidden: true,
        onmessage(ev) {
          const data = JSON.parse(ev.data || '{}')
          switch (ev.event) {
            case 'session':
              sessionId.value = data.session_id
              break
            case 'step':
              msg.content = '' // text from an intermediate step is superseded by the next step
              break
            case 'token':
              msg.content += data.text
              break
            case 'tool_call':
              msg.steps.push({ id: data.id, name: data.name, arguments: data.arguments })
              break
            case 'tool_result': {
              const s = msg.steps.find((x) => x.id === data.id)
              if (s) Object.assign(s, { ok: data.ok, error: data.error, durationMs: data.duration_ms, result: data.result })
              break
            }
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
        },
        onerror(err) {
          throw err // no automatic retry: a chat turn is not idempotent
        },
      })
    } catch (e) {
      if (msg.pending) msg.error = `连接失败：${e}`
    } finally {
      msg.pending = false
      busy.value = false
    }
  }

  return { messages, sessionId, resumeId, busy, send, reset }
})
