<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue'
import MarkdownIt from 'markdown-it'
import {
  NConfigProvider, NLayout, NLayoutHeader, NLayoutContent, NInput, NButton, NSelect,
  NSpin, NAlert, NModal, NCard, NSwitch, NSpace, NTag, NEmpty, darkTheme,
} from 'naive-ui'
import { useChatStore } from './store'
import type { MemoryItem } from './types'
import ToolSteps from './components/ToolSteps.vue'
import OutputCard from './components/OutputCard.vue'
import TracePanel from './components/TracePanel.vue'

const md = new MarkdownIt({ linkify: true, breaks: true }) // html disabled: model output is untrusted
const chat = useChatStore()
const input = ref('')
const scroller = ref<HTMLElement | null>(null)
const resumes = ref<{ label: string; value: string }[]>([])
const notice = ref<{ type: 'success' | 'error'; text: string } | null>(null)

// Resume upload modal
const showUpload = ref(false)
const maskPii = ref(true)
const uploading = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

// Paste JD import modal
const showImportJd = ref(false)
const importingJd = ref(false)
const jdText = ref('')
const jdCity = ref('')
const jdType = ref<'全职' | '实习' | '兼职' | null>(null)

// Long-term memory modal
const showMemories = ref(false)
const memories = ref<MemoryItem[]>([])
const loadingMem = ref(false)

// Observability trace drawer
const showTraces = ref(false)
const activeTraceId = ref<string | null>(null)

function openTrace(tid?: string) {
  activeTraceId.value = tid ?? null
  showTraces.value = true
}

async function openMemories() {
  showMemories.value = true
  loadingMem.value = true
  try {
    memories.value = await fetch('/api/memories').then((r) => r.json()).catch(() => [])
  } finally {
    loadingMem.value = false
  }
}

async function removeMemory(id: number) {
  await fetch(`/api/memories/${id}`, { method: 'DELETE' })
  memories.value = memories.value.filter((m) => m.id !== id)
}
const jobTypeOpts = [
  { label: '自动识别', value: null as any },
  { label: '全职', value: '全职' },
  { label: '实习', value: '实习' },
  { label: '兼职', value: '兼职' },
]

const examples = [
  '结合我的简历，帮我找杭州的 AI 实习岗位并排序',
  '帮我找远程兼职的 AI 或后端岗位',
  '解析一下 jd001',
  '线上缓存大面积同时失效把数据库打崩了怎么防？',
]

async function loadResumes() {
  const list: { id: string; title: string }[] = await fetch('/api/resumes').then((r) => r.json()).catch(() => [])
  resumes.value = list.map((r) => ({ label: `${r.id} · ${r.title}`, value: r.id }))
}

onMounted(loadResumes)

watch(() => chat.messages.map((m) => m.content.length + m.steps.length).join(), async () => {
  await nextTick()
  scroller.value?.scrollTo({ top: scroller.value.scrollHeight })
})

function submit(text = input.value) {
  if (!text.trim()) return
  chat.send(text.trim())
  input.value = ''
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    submit()
  }
}

async function onFileSelected(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  uploading.value = true
  notice.value = null
  try {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('mask_pii', String(maskPii.value))
    const resp = await fetch('/api/resumes/upload', { method: 'POST', body: fd })
    const data = await resp.json()
    if (!resp.ok) throw new Error(data.detail || '上传失败')
    await loadResumes()
    chat.resumeId = data.id
    showUpload.value = false
    notice.value = { type: 'success', text: `简历已上传解析：${data.id} · ${data.title}（${data.chars} 字${data.masked ? '，已脱敏' : ''}）` }
  } catch (err) {
    notice.value = { type: 'error', text: String(err) }
  } finally {
    uploading.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

async function onImportJd() {
  if (!jdText.value.trim()) return
  importingJd.value = true
  notice.value = null
  try {
    const body: Record<string, unknown> = { raw_text: jdText.value }
    if (jdCity.value.trim()) body.city = jdCity.value.trim()
    if (jdType.value) body.job_type = jdType.value
    const resp = await fetch('/api/jobs/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    const data = await resp.json()
    if (!resp.ok) throw new Error(data.detail || '导入失败')
    const j = data.job
    showImportJd.value = false
    jdText.value = ''
    jdCity.value = ''
    jdType.value = null
    notice.value = { type: 'success', text: `岗位已入库：${j.job_id} · ${j.title}（${j.city || '未知城市'} / ${j.job_type} / ${j.category}）` }
  } catch (err) {
    notice.value = { type: 'error', text: String(err) }
  } finally {
    importingJd.value = false
  }
}
</script>

<template>
  <n-config-provider :theme="darkTheme">
    <n-layout class="root">
      <n-layout-header bordered class="header">
        <span class="logo">&gt;_ CareerPilot</span>
        <span class="sub">your AI copilot for the job hunt</span>
        <div class="spacer" />
        <n-select v-model:value="chat.resumeId" :options="resumes" size="small" style="width: 190px" placeholder="选择简历" />
        <n-button size="small" secondary @click="showUpload = true">上传简历</n-button>
        <n-button size="small" secondary @click="showImportJd = true">粘贴 JD 入库</n-button>
        <n-button size="small" secondary @click="openMemories">记忆档案</n-button>
        <n-button size="small" secondary @click="openTrace()">可观测面板</n-button>
        <n-button size="small" quaternary @click="chat.reset()">新会话</n-button>
      </n-layout-header>

      <n-layout-content class="content">
        <n-alert v-if="notice" :type="notice.type" closable class="banner" @close="notice = null">
          {{ notice.text }}
        </n-alert>
        <div ref="scroller" class="scroller">
          <div v-if="!chat.messages.length" class="empty">
            <p>试试这些（支持上传 PDF/DOCX/MD 简历 &amp; 按实习/全职/兼职、城市筛选匹配）：</p>
            <n-button v-for="q in examples" :key="q" size="small" secondary class="ex" @click="submit(q)">{{ q }}</n-button>
          </div>
          <div v-for="(m, i) in chat.messages" :key="i" :class="['msg', m.role]">
            <template v-if="m.role === 'user'"><div class="bubble">{{ m.content }}</div></template>
            <template v-else>
              <tool-steps v-if="m.steps.length" :steps="m.steps" />
              <output-card v-for="(o, j) in m.outputs" :key="j" :output="o" @ask="submit($event)" />
              <div v-if="m.content" class="md" v-html="md.render(m.content)" />
              <n-spin v-if="m.pending && !m.content" size="small" />
              <n-alert v-if="m.error" type="error" :bordered="false">{{ m.error }}</n-alert>
              <div v-if="m.meta" class="meta">
                {{ m.meta.steps }} steps · {{ (m.meta.latency_ms / 1000).toFixed(1) }}s · {{ m.meta.tokens }} tokens
                <span v-if="m.meta.cost_cny != null"> · ¥{{ m.meta.cost_cny.toFixed(5) }}</span>
                <span v-if="m.meta.saved_tokens"> · 压缩省 {{ m.meta.saved_tokens }} tokens</span>
                <a v-if="m.meta.trace_id" class="trace-link" @click="openTrace(m.meta.trace_id)"> · trace</a>
              </div>
            </template>
          </div>
        </div>
        <div class="composer">
          <n-input v-model:value="input" type="textarea" :autosize="{ minRows: 1, maxRows: 6 }"
                   placeholder="提问、按条件匹配岗位，或粘贴 JD… (Enter 发送，Shift+Enter 换行)"
                   :disabled="chat.busy" @keydown="onKey" />
          <n-button type="primary" :loading="chat.busy" @click="submit()">发送</n-button>
        </div>
      </n-layout-content>

      <n-modal v-model:show="showUpload">
        <n-card style="width: 440px" title="上传简历（PDF / DOCX / MD / TXT）" :bordered="false">
          <n-space vertical>
            <div class="opt-row">
              <span>自动脱敏手机号与邮箱</span>
              <n-switch v-model:value="maskPii" />
            </div>
            <input ref="fileInput" type="file" accept=".pdf,.docx,.md,.txt" :disabled="uploading" @change="onFileSelected" />
            <n-spin v-if="uploading" size="small" />
          </n-space>
        </n-card>
      </n-modal>

      <n-modal v-model:show="showImportJd">
        <n-card style="width: 560px" title="粘贴招聘平台 JD 入库" :bordered="false">
          <n-space vertical>
            <n-space>
              <n-input v-model:value="jdCity" size="small" placeholder="城市（留空自动识别）" style="width: 180px" />
              <n-select v-model:value="jdType" :options="jobTypeOpts" size="small" style="width: 140px" />
            </n-space>
            <n-input v-model:value="jdText" type="textarea" :rows="8"
                     placeholder="从 BOSS直聘 / 智联招聘 / 官网复制整段岗位 JD 粘贴到这里…" />
            <n-button type="primary" :loading="importingJd" @click="onImportJd">解析并入库</n-button>
          </n-space>
        </n-card>
      </n-modal>

      <n-modal v-model:show="showMemories">
        <n-card style="width: 560px" title="长期记忆档案（跨会话生效）" :bordered="false">
          <n-spin :show="loadingMem">
            <n-empty v-if="!memories.length" description="暂无长期记忆，在对话中告诉我你的城市、薪资或技术栈偏好会自动记住" />
            <div v-else class="mem-list">
              <div v-for="m in memories" :key="m.id" class="mem-item">
                <div class="mem-main">
                  <n-tag size="tiny" :type="m.mem_type === 'preference' ? 'success' : m.mem_type === 'profile' ? 'info' : 'warning'">
                    {{ m.key_topic || m.mem_type }}
                  </n-tag>
                  <span>{{ m.content }}</span>
                </div>
                <n-button size="tiny" quaternary type="error" @click="removeMemory(m.id)">删除</n-button>
              </div>
            </div>
          </n-spin>
        </n-card>
      </n-modal>
      <trace-panel v-model:show="showTraces" :initial-trace-id="activeTraceId" />
    </n-layout>
  </n-config-provider>
</template>

<style scoped>
.root { height: 100vh; }
.header { display: flex; align-items: center; gap: 10px; padding: 10px 20px; }
.logo { font-family: "JetBrains Mono", Consolas, monospace; font-weight: 700; color: #63e2b7; font-size: 18px; }
.sub { opacity: 0.5; font-size: 12px; }
.spacer { flex: 1; }
.content { display: flex; flex-direction: column; height: calc(100vh - 53px); }
.banner { margin: 8px 10% 0; }
.scroller { flex: 1; overflow-y: auto; padding: 20px 10%; }
.empty { opacity: 0.85; }
.ex { margin: 4px 6px 4px 0; }
.msg { margin: 14px 0; }
.msg.user { display: flex; justify-content: flex-end; }
.bubble { background: #2a3a35; padding: 8px 12px; border-radius: 10px; max-width: 70%; white-space: pre-wrap; }
.meta { font-size: 11px; opacity: 0.45; margin-top: 4px; font-family: Consolas, monospace; }
.composer { display: flex; gap: 8px; padding: 12px 10%; border-top: 1px solid #262a31; }
.opt-row { display: flex; justify-content: space-between; align-items: center; }
.mem-list { display: flex; flex-direction: column; gap: 8px; max-height: 360px; overflow-y: auto; }
.mem-item { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 8px 10px; border-radius: 6px; background: #1a1e25; }
.mem-main { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.trace-link { color: #63e2b7; cursor: pointer; text-decoration: underline; }
</style>
