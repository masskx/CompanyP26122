<script setup lang="ts">
import type { AiAnalysis } from '../types'

defineProps<{
  analysis: AiAnalysis
}>()
</script>

<template>
  <div class="analysis-panel">
    <section class="analysis-summary">
      <p>{{ analysis.explanation }}</p>
      <span v-if="analysis.explanationSource">
        解释来源：{{
          analysis.explanationSource === 'model' ? '模型生成' : '规则模板'
        }}
      </span>
    </section>
    <section v-if="analysis.findings.length" class="analysis-block">
      <h4>发现项</h4>
      <ul>
        <li v-for="finding in analysis.findings" :key="finding.ruleId">
          {{ finding.message }}
        </li>
      </ul>
    </section>
    <section v-if="analysis.actions.length" class="analysis-block">
      <h4>建议动作</h4>
      <ol>
        <li
          v-for="action in analysis.actions"
          :key="action.actionCode"
          :data-primary="action.priority === 'primary'"
        >
          {{ action.text }}
        </li>
      </ol>
    </section>
    <section v-if="analysis.limitations.length" class="analysis-block analysis-block--warning">
      <h4>数据限制</h4>
      <ul>
        <li v-for="limitation in analysis.limitations" :key="limitation.code">
          {{ limitation.text }}
        </li>
      </ul>
    </section>
  </div>
</template>

<style scoped>
.analysis-panel {
  display: flex;
  height: 100%;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
  scrollbar-color: #a8c2d5 transparent;
  scrollbar-width: thin;
}

.analysis-summary {
  flex: none;
  padding: 12px 16px;
  border: 1px solid #cfe0ed;
  border-left: 3px solid #2d7fc3;
  border-radius: 11px;
  background: linear-gradient(135deg, #f2f8fd 0%, #f8fbfe 100%);
  box-sizing: border-box;
}

.analysis-summary p {
  margin: 0;
  color: #294b67;
  font-size: 15.5px;
  line-height: 1.65;
}

.analysis-summary span {
  display: block;
  margin-top: 8px;
  color: #718596;
  font-size: 11px;
}

.analysis-block {
  flex: none;
  padding: 10px 12px;
  border: 1px solid #e0e8ee;
  border-radius: 9px;
  background: #fbfdff;
}

.analysis-block h4 {
  margin: 0 0 6px;
  color: #355a74;
  font-size: 12px;
}

.analysis-block ul,
.analysis-block ol {
  display: grid;
  gap: 5px;
  margin: 0;
  padding-left: 18px;
  color: #526b7e;
  font-size: 11.5px;
  line-height: 1.55;
}

.analysis-block li[data-primary="true"] {
  color: #1767ad;
  font-weight: 600;
}

.analysis-block--warning {
  border-color: #eddfc5;
  background: #fffbf4;
}
</style>
