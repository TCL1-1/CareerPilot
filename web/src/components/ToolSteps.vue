<script setup lang="ts">
import { NCollapse, NCollapseItem, NTag } from 'naive-ui'
import type { ToolStep } from '../types'

defineProps<{ steps: ToolStep[] }>()
const fmt = (v: unknown) => JSON.stringify(v, null, 2)
</script>

<template>
  <n-collapse class="steps" :default-expanded-names="[]">
    <n-collapse-item v-for="s in steps" :key="s.id" :name="s.id">
      <template #header>
        <span class="mono">🔧 {{ s.name }}</span>
        <n-tag v-if="s.ok === undefined" size="tiny" type="warning" :bordered="false">运行中</n-tag>
        <n-tag v-else-if="s.ok" size="tiny" type="success" :bordered="false">{{ s.durationMs }} ms</n-tag>
        <n-tag v-else size="tiny" type="error" :bordered="false">失败</n-tag>
      </template>
      <div class="mono label">参数</div>
      <pre>{{ fmt(s.arguments) }}</pre>
      <div class="mono label">{{ s.ok === false ? '错误' : '结果' }}</div>
      <pre>{{ s.ok === false ? s.error : fmt(s.result) }}</pre>
    </n-collapse-item>
  </n-collapse>
</template>

<style scoped>
.steps { margin: 4px 0 8px; max-width: 720px; }
.mono { font-family: "JetBrains Mono", Consolas, monospace; font-size: 12px; margin-right: 8px; }
.label { opacity: 0.6; margin-top: 4px; }
pre { max-height: 220px; overflow: auto; background: #1b1e24; padding: 8px; border-radius: 6px; font-size: 12px; margin: 2px 0; }
</style>
