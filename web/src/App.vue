<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue'
import MarkdownIt from 'markdown-it'
import {
  NConfigProvider, NLayout, NLayoutHeader, NLayoutContent, NInput, NButton, NSelect, NSpin, NAlert, darkTheme,
} from 'naive-ui'
import { useChatStore } from './store'
import ToolSteps from './components/ToolSteps.vue'
import OutputCard from './components/OutputCard.vue'

const md = new MarkdownIt({ linkify: true, breaks: true }) // html disabled: model output is untrusted
const chat = useChatStore()
const input = ref('')
const scroller = ref<HTMLElement | null>(null)
const resumes = ref<{ label: string; value: string }[]>([])
const examples = [
  '解析一下 jd001',
  '我的简历和 jd001 匹配度怎么样？',
  'Redis 的 RDB 和 AOF 有什么区别？',
  '把星河智能科技的 AI Agent 开发工程师加到投递列表，状态已投递',
]

onMounted(async () => {
  const list: { id: string; title: string }[] = await fetch('/api/resumes').then((r) => r.json()).catch(() => [])
  resumes.value = list.map((r) => ({ label: `${r.id} · ${r.title}`, value: r.id }))
})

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
</script>

<template>
  <n-config-provider :theme="darkTheme">
    <n-layout class="root">
      <n-layout-header bordered class="header">
        <span class="logo">&gt;_ CareerPilot</span>
        <span class="sub">your AI copilot for the job hunt</span>
        <div class="spacer" />
        <n-select v-model:value="chat.resumeId" :options="resumes" size="small" style="width: 180px" placeholder="选择简历" />
        <n-button size="small" quaternary @click="chat.reset()">新会话</n-button>
      </n-layout-header>

      <n-layout-content class="content">
        <div ref="scroller" class="scroller">
          <div v-if="!chat.messages.length" class="empty">
            <p>试试这些：</p>
            <n-button v-for="q in examples" :key="q" size="small" secondary class="ex" @click="submit(q)">{{ q }}</n-button>
          </div>
          <div v-for="(m, i) in chat.messages" :key="i" :class="['msg', m.role]">
            <template v-if="m.role === 'user'"><div class="bubble">{{ m.content }}</div></template>
            <template v-else>
              <tool-steps v-if="m.steps.length" :steps="m.steps" />
              <output-card v-for="(o, j) in m.outputs" :key="j" :output="o" />
              <div v-if="m.content" class="md" v-html="md.render(m.content)" />
              <n-spin v-if="m.pending && !m.content" size="small" />
              <n-alert v-if="m.error" type="error" :bordered="false">{{ m.error }}</n-alert>
              <div v-if="m.meta" class="meta">
                {{ m.meta.steps }} steps · {{ (m.meta.latency_ms / 1000).toFixed(1) }}s · {{ m.meta.tokens }} tokens
              </div>
            </template>
          </div>
        </div>
        <div class="composer">
          <n-input v-model:value="input" type="textarea" :autosize="{ minRows: 1, maxRows: 6 }"
                   placeholder="粘贴 JD、提问，或让我管理投递… (Enter 发送，Shift+Enter 换行)"
                   :disabled="chat.busy" @keydown="onKey" />
          <n-button type="primary" :loading="chat.busy" @click="submit()">发送</n-button>
        </div>
      </n-layout-content>
    </n-layout>
  </n-config-provider>
</template>

<style scoped>
.root { height: 100vh; }
.header { display: flex; align-items: center; gap: 12px; padding: 10px 20px; }
.logo { font-family: "JetBrains Mono", Consolas, monospace; font-weight: 700; color: #63e2b7; font-size: 18px; }
.sub { opacity: 0.5; font-size: 12px; }
.spacer { flex: 1; }
.content { display: flex; flex-direction: column; height: calc(100vh - 53px); }
.scroller { flex: 1; overflow-y: auto; padding: 20px 10%; }
.empty { opacity: 0.85; }
.ex { margin: 4px 6px 4px 0; }
.msg { margin: 14px 0; }
.msg.user { display: flex; justify-content: flex-end; }
.bubble { background: #2a3a35; padding: 8px 12px; border-radius: 10px; max-width: 70%; white-space: pre-wrap; }
.meta { font-size: 11px; opacity: 0.45; margin-top: 4px; font-family: Consolas, monospace; }
.composer { display: flex; gap: 8px; padding: 12px 10%; border-top: 1px solid #262a31; }
</style>
