<script setup lang="ts">
import { computed } from 'vue'
import { NCard, NTag, NProgress, NDescriptions, NDescriptionsItem, NSpace, NButton } from 'naive-ui'
import type { StructuredOutput } from '../types'

const props = defineProps<{ output: StructuredOutput }>()
const emit = defineEmits<{ (e: 'ask', prompt: string): void }>()
const d = computed(() => props.output.data as Record<string, any>)
const fmtSal = (x: Record<string, any>) => {
  if (x.daily_wage) return `${x.daily_wage} 元/天`
  if (x.salary_min_k == null) return '面议'
  return `${x.salary_min_k}k-${x.salary_max_k}k${x.salary_months ? ` · ${x.salary_months}薪` : ''}`
}
const salary = computed(() => fmtSal(d.value))
const years = computed(() => {
  const { min_years: a, max_years: b } = d.value
  if (a == null) return '—'
  if (a === 0 && b == null) return '不限 / 应届'
  return b != null ? `${a}-${b} 年` : `${a} 年以上`
})
const scoreColor = computed(() => (d.value.score >= 75 ? '#18a058' : d.value.score >= 50 ? '#f0a020' : '#d03050'))
</script>

<template>
  <n-card v-if="output.type === 'job_profile'" size="small" :title="`📋 ${d.title}`" class="card">
    <n-descriptions :column="3" size="small" label-placement="top">
      <n-descriptions-item label="公司">{{ d.company ?? '—' }}</n-descriptions-item>
      <n-descriptions-item label="城市">{{ d.city ?? '—' }}</n-descriptions-item>
      <n-descriptions-item label="薪资">{{ salary }}</n-descriptions-item>
      <n-descriptions-item label="学历">{{ d.education ?? '—' }}</n-descriptions-item>
      <n-descriptions-item label="经验">{{ years }}</n-descriptions-item>
      <n-descriptions-item label="类型">{{ d.job_type }}</n-descriptions-item>
    </n-descriptions>
    <div class="row"><b>必备：</b><n-space size="small"><n-tag v-for="s in d.required_skills" :key="s" size="small" type="info">{{ s }}</n-tag></n-space></div>
    <div class="row" v-if="d.bonus_skills?.length"><b>加分：</b><n-space size="small"><n-tag v-for="s in d.bonus_skills" :key="s" size="small">{{ s }}</n-tag></n-space></div>
  </n-card>

  <n-card v-else-if="output.type === 'match_report'" size="small" title="🎯 匹配分析" class="card">
    <n-progress type="line" :percentage="d.score" :color="scoreColor" indicator-placement="inside" />
    <div class="row" v-if="d.unmet_hard_requirements?.length"><b>⚠️ 未满足硬性要求：</b>{{ d.unmet_hard_requirements.join('；') }}</div>
    <div class="cols">
      <div><b>优势</b><ul><li v-for="s in d.strengths" :key="s">{{ s }}</li></ul></div>
      <div><b>差距</b><ul><li v-for="s in d.gaps" :key="s">{{ s }}</li></ul></div>
    </div>
    <div v-if="d.suggestions?.length"><b>建议</b><ul><li v-for="s in d.suggestions" :key="s">{{ s }}</li></ul></div>
  </n-card>

  <n-card v-else-if="output.type === 'job_matches'" size="small" :title="`🔍 匹配岗位推荐（共筛出 ${d.filtered_count} 个，展示 Top ${d.jobs?.length ?? 0}）`" class="card">
    <div class="job-list">
      <div v-for="j in d.jobs" :key="j.job_id" class="job-item">
        <div class="job-head">
          <b>{{ j.title }}</b>
          <n-space size="small">
            <n-tag size="tiny" type="success">{{ j.job_type }}</n-tag>
            <n-tag v-if="j.city" size="tiny" type="info">{{ j.city }}</n-tag>
            <n-tag size="tiny">{{ j.category }}</n-tag>
          </n-space>
        </div>
        <div class="job-meta">
          <span>{{ j.company || '—' }}</span> · <span>{{ fmtSal(j) }}</span> · <span class="mono">{{ j.job_id }}</span>
          <n-button size="tiny" quaternary type="primary" @click="emit('ask', `分析一下我的简历和 ${j.job_id} 的匹配度`)">
            分析匹配度
          </n-button>
        </div>
      </div>
    </div>
  </n-card>
</template>

<style scoped>
.card { margin: 8px 0; max-width: 720px; }
.row { margin-top: 8px; display: flex; gap: 6px; align-items: baseline; }
.cols { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 8px; }
ul { margin: 4px 0; padding-left: 18px; }
.job-list { display: flex; flex-direction: column; gap: 8px; }
.job-item { padding: 8px 10px; border-radius: 6px; background: #1a1e25; border: 1px solid #2b303a; }
.job-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
.job-meta { margin-top: 4px; font-size: 12px; opacity: 0.8; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.mono { font-family: Consolas, monospace; opacity: 0.65; }
</style>
