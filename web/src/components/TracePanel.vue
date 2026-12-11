<script setup lang="ts">
import { ref, watch } from 'vue'
import { NDrawer, NDrawerContent, NCard, NTag, NButton, NSpin, NEmpty, NSpace } from 'naive-ui'
import type { TraceItem, TraceSpan, TraceSummary } from '../types'

const props = defineProps<{ show: boolean; initialTraceId?: string | null }>()
const emit = defineEmits<{ (e: 'update:show', v: boolean): void }>()

const loading = ref(false)
const summary = ref<TraceSummary | null>(null)
const list = ref<TraceItem[]>([])
const detail = ref<TraceItem | null>(null)

const KIND_COLOR: Record<string, string> = {
  llm: '#8b5cf6',
  rag: '#06b6d4',
  tool: '#10b981',
  context: '#f59e0b',
  memory: '#ec4899',
  agent: '#64748b',
}

async function refresh() {
  loading.value = true
  try {
    const [s, l] = await Promise.all([
      fetch('/api/traces/summary').then((r) => r.json()),
      fetch('/api/traces?limit=25').then((r) => r.json()),
    ])
    summary.value = s
    list.value = l
    const targetId = props.initialTraceId || detail.value?.trace_id || l[0]?.trace_id
    if (targetId) await loadDetail(targetId)
  } finally {
    loading.value = false
  }
}

async function loadDetail(traceId: string) {
  const resp = await fetch(`/api/traces/${traceId}`)
  if (resp.ok) detail.value = await resp.json()
}

function barStyle(sp: TraceSpan, totalMs: number) {
  const denom = Math.max(totalMs, 1)
  const left = Math.min(98, Math.max(0, (sp.offset_ms / denom) * 100))
  const width = Math.max(1.5, Math.min(100 - left, (sp.duration_ms / denom) * 100))
  return {
    left: `${left}%`,
    width: `${width}%`,
    background: sp.status !== 'ok' ? '#ef4444' : KIND_COLOR[sp.kind] || '#64748b',
  }
}

watch(() => [props.show, props.initialTraceId], ([open]) => {
  if (open) refresh()
})
</script>

<template>
  <n-drawer :show="show" :width="720" placement="right" @update:show="emit('update:show', $event)">
    <n-drawer-content title="🔭 可观测面板（Tracing & 成本监控）" closable>
      <template #header>
        <div class="hd">
          <span>🔭 可观测面板（Tracing &amp; 成本监控）</span>
          <n-space size="small">
            <n-tag v-if="summary" size="small" :type="summary.langfuse_enabled ? 'success' : 'default'">
              Langfuse: {{ summary.langfuse_enabled ? '已同步上报' : '仅本地 PG' }}
            </n-tag>
            <n-button size="tiny" secondary @click="refresh">刷新</n-button>
          </n-space>
        </div>
      </template>

      <n-spin :show="loading">
        <div v-if="summary" class="kpi-grid">
          <div class="kpi"><div class="kl">总请求</div><div class="kv">{{ summary.total_requests }}</div></div>
          <div class="kpi"><div class="kl">延迟 P50 / P95</div><div class="kv">{{ (summary.latency_p50_ms / 1000).toFixed(1) }}s / {{ (summary.latency_p95_ms / 1000).toFixed(1) }}s</div></div>
          <div class="kpi"><div class="kl">总 Token（省）</div><div class="kv">{{ summary.total_tokens.toLocaleString() }} ({{ summary.total_saved_tokens.toLocaleString() }})</div></div>
          <div class="kpi"><div class="kl">累计估算成本</div><div class="kv">¥{{ summary.total_cost_cny.toFixed(4) }}</div></div>
        </div>

        <n-card v-if="detail" size="small" :title="`链路瀑布 · ${detail.trace_id.slice(0, 10)} (${(detail.latency_ms / 1000).toFixed(2)}s · ¥${detail.cost_cny.toFixed(5)})`" class="section">
          <div class="q-preview">{{ detail.user_message }}</div>
          <div class="waterfall">
            <div v-for="sp in detail.spans || []" :key="sp.span_id" class="wf-row">
              <div class="wf-label">
                <span class="dot" :style="{ background: KIND_COLOR[sp.kind] || '#64748b' }" />
                <span class="mono">{{ sp.name }}</span>
              </div>
              <div class="wf-track">
                <div class="wf-bar" :style="barStyle(sp, detail.latency_ms)" />
              </div>
              <div class="wf-ms mono">{{ sp.duration_ms.toFixed(0) }}ms</div>
            </div>
          </div>
        </n-card>

        <n-card size="small" title="最近调用记录" class="section">
          <n-empty v-if="!list.length" description="暂无 Trace，发一条对话即可实时查看调用链路" />
          <div v-else class="trace-list">
            <div v-for="t in list" :key="t.trace_id" :class="['trace-row', detail?.trace_id === t.trace_id && 'active']" @click="loadDetail(t.trace_id)">
              <div class="t-top">
                <span class="t-msg">{{ t.user_message }}</span>
                <n-tag size="tiny" :type="t.status === 'ok' ? 'success' : 'error'">{{ t.status }}</n-tag>
              </div>
              <div class="t-sub mono">
                {{ t.model }} · {{ t.prompt_version }} · {{ t.steps }} steps ·
                {{ (t.latency_ms / 1000).toFixed(1) }}s · {{ (t.prompt_tokens + t.completion_tokens).toLocaleString() }} tok ·
                ¥{{ t.cost_cny.toFixed(5) }}
              </div>
            </div>
          </div>
        </n-card>
      </n-spin>
    </n-drawer-content>
  </n-drawer>
</template>

<style scoped>
.hd { display: flex; justify-content: space-between; align-items: center; width: 100%; }
.kpi-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; margin-bottom: 12px; }
.kpi { background: #1a1e25; border: 1px solid #2b303a; border-radius: 6px; padding: 10px 12px; }
.kl { font-size: 11px; opacity: 0.6; }
.kv { font-size: 16px; font-weight: 600; margin-top: 2px; font-family: Consolas, monospace; }
.section { margin-bottom: 12px; }
.q-preview { font-size: 12px; opacity: 0.75; margin-bottom: 10px; }
.waterfall { display: flex; flex-direction: column; gap: 6px; }
.wf-row { display: grid; grid-template-columns: 165px 1fr 56px; align-items: center; gap: 8px; }
.wf-label { display: flex; align-items: center; gap: 6px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.wf-track { position: relative; height: 14px; background: #181b21; border-radius: 4px; overflow: hidden; }
.wf-bar { position: absolute; top: 2px; height: 10px; border-radius: 3px; }
.wf-ms { text-align: right; opacity: 0.75; }
.mono { font-family: Consolas, monospace; font-size: 11px; }
.trace-list { display: flex; flex-direction: column; gap: 6px; }
.trace-row { padding: 8px 10px; border-radius: 6px; background: #1a1e25; border: 1px solid transparent; cursor: pointer; }
.trace-row:hover, .trace-row.active { border-color: #63e2b7; }
.t-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.t-msg { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.t-sub { margin-top: 3px; opacity: 0.6; }
</style>
