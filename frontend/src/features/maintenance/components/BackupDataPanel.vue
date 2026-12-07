<script setup lang="ts">
import { computed } from 'vue'
import {
  healthLevelLabels,
  type BackupTrend,
  type HealthLevel,
  type VoltageStats,
} from '../types'

const props = defineProps<{
  trend: BackupTrend
  healthLevel: HealthLevel
}>()

const emptyStats: VoltageStats = {
  start: '',
  end: '',
  mean: null,
  min: null,
  max: null,
  first: null,
  last: null,
  change: null,
  perHour: null,
  points: [],
}

const current = computed(() => props.trend?.current ?? emptyStats)
const historicalMean = computed(() => {
  const values = [
    props.trend?.lastMonth?.mean ?? null,
    props.trend?.lastYear?.mean ?? null,
  ].filter(
    (value): value is number => value !== null,
  )
  return values.length
    ? values.reduce((sum, value) => sum + value, 0) / values.length
    : null
})

const comparisonPercent = computed(() => {
  if (current.value.mean === null || !historicalMean.value) {
    return null
  }
  return ((current.value.mean - historicalMean.value) / historicalMean.value) * 100
})

const comparisonTone = computed(() => {
  if (comparisonPercent.value === null) {
    return 'unknown'
  }
  if (comparisonPercent.value <= -5) {
    return 'low'
  }
  if (comparisonPercent.value < 0) {
    return 'slight-low'
  }
  return 'stable'
})

const comparisonLabel = computed(() => {
  if (comparisonPercent.value === null) {
    return '—'
  }
  const value = Math.abs(comparisonPercent.value).toFixed(1)
  return comparisonPercent.value < 0 ? `−${value}%` : `+${value}%`
})

const retentionPercent = computed(() => {
  if (current.value.mean === null || !historicalMean.value) {
    return 0
  }
  return Math.max(
    0,
    Math.min(100, (current.value.mean / historicalMean.value) * 100),
  )
})

const barMaximum = computed(() =>
  Math.max(
    current.value.mean ?? 0,
    props.trend?.lastMonth?.mean ?? 0,
    props.trend?.lastYear?.mean ?? 0,
    1,
  ),
)

const periods = computed(() => [
  { label: '当前事件', value: current.value },
  { label: '上月同期', value: props.trend?.lastMonth ?? emptyStats },
  { label: '去年同期', value: props.trend?.lastYear ?? emptyStats },
])

function formatVoltage(value: number | null) {
  return value === null ? '—' : `${value.toFixed(3)} V`
}

function formatSigned(value: number | null) {
  if (value === null) {
    return '—'
  }
  return `${value > 0 ? '+' : ''}${value.toFixed(3)} V`
}

function barWidth(period: VoltageStats) {
  if (period.mean === null) {
    return '0%'
  }
  return `${Math.max(3, (period.mean / barMaximum.value) * 100)}%`
}
</script>

<template>
  <section class="data-panel data-panel--backup" aria-labelledby="backup-data-title">
    <header class="data-panel__heading">
      <h3 id="backup-data-title">备电电压与历史参考</h3>
      <span>数据来自事件区间及同期电池电压</span>
    </header>

    <div class="backup-summary">
      <section class="voltage-summary" aria-labelledby="voltage-title">
        <header class="voltage-summary__heading">
          <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <rect
              x="3.2"
              y="6.5"
              width="16"
              height="11"
              rx="2.2"
              stroke="currentColor"
              stroke-width="1.7"
            />
            <path
              d="M21 10V14"
              stroke="currentColor"
              stroke-width="1.7"
              stroke-linecap="round"
            />
          </svg>
          <h4 id="voltage-title">当前事件电压</h4>
        </header>

        <div
          class="voltage-ring"
          :data-tone="comparisonTone"
          :style="{ '--retention-angle': `${retentionPercent * 3.6}deg` }"
          :aria-label="`历史均值保持率 ${retentionPercent.toFixed(1)}%，健康等级 ${healthLevelLabels[props.healthLevel]}`"
          role="img"
        >
          <div class="voltage-ring__inner">
            <span class="voltage-ring__eyebrow">历史均值保持率</span>
            <strong>{{ retentionPercent.toFixed(1) }}%</strong>
            <span
              class="voltage-ring__health"
              :data-health-level="props.healthLevel"
            >
              {{ healthLevelLabels[props.healthLevel] }}
            </span>
          </div>
        </div>
        <p class="voltage-reference">
          当前 {{ formatVoltage(current.mean) }} · 历史参考
          {{ formatVoltage(historicalMean) }}
        </p>

        <dl class="voltage-minmax">
          <div>
            <dt>最低电压</dt>
            <dd>{{ formatVoltage(current.min) }}</dd>
          </div>
          <div>
            <dt>最高电压</dt>
            <dd>{{ formatVoltage(current.max) }}</dd>
          </div>
        </dl>
      </section>

      <section class="comparison-summary" aria-labelledby="comparison-title">
        <header class="comparison-summary__heading">
          <div>
            <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path
                d="M5 18V11M12 18V6M19 18V9"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
              />
            </svg>
            <h4 id="comparison-title">历史同期对比</h4>
          </div>
          <span>均值对比</span>
        </header>

        <div class="comparison-headline">
          <div>
            <span>当前事件均值</span>
            <strong>{{ formatVoltage(current.mean) }}</strong>
          </div>
          <div>
            <span>较历史参考</span>
            <strong :data-tone="comparisonTone">{{ comparisonLabel }}</strong>
          </div>
        </div>

        <div class="voltage-bars">
          <div v-for="period in periods" :key="period.label" class="voltage-bar">
            <div>
              <span>{{ period.label }}</span>
              <b>{{ formatVoltage(period.value.mean) }}</b>
            </div>
            <div class="voltage-bar__track" aria-hidden="true">
              <i :style="{ width: barWidth(period.value) }"></i>
            </div>
          </div>
        </div>

        <aside class="voltage-notice" :data-tone="comparisonTone">
          <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path
              d="M4.5 15.5L9 11L12.5 14.5L19.5 7.5"
              stroke="currentColor"
              stroke-width="1.8"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
          <div>
            <b>
              区间变化 {{ formatSigned(current.change) }}，
              每小时 {{ formatSigned(current.perHour) }}
            </b>
            <small>
              首值 {{ formatVoltage(current.first) }} → 末值
              {{ formatVoltage(current.last) }}
            </small>
          </div>
        </aside>
      </section>
    </div>
  </section>
</template>

<style scoped>
.data-panel {
  display: flex;
  height: 100%;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--color-line);
  border-radius: var(--radius-panel);
  background: #fff;
}

.data-panel__heading {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
}

.data-panel__heading h3 {
  margin: 0;
  color: #244b69;
  font-size: 16px;
  font-weight: 650;
}

.data-panel__heading span {
  color: #718596;
  font-size: 11px;
}

.backup-summary {
  display: grid;
  min-height: 260px;
  flex: 1;
  grid-template-columns: minmax(280px, 0.76fr) minmax(480px, 1.24fr);
  gap: 12px;
}

.voltage-summary {
  display: flex;
  min-height: 260px;
  flex-direction: column;
  align-items: center;
  padding: 16px 19px 13px;
  border: 1px solid #d4e4f0;
  border-radius: 12px;
  background: linear-gradient(135deg, #f4f9fd 0%, #f9fcff 100%);
}

.voltage-summary__heading,
.comparison-summary__heading,
.comparison-summary__heading > div {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #315b79;
}

.voltage-summary__heading {
  width: 100%;
}

.voltage-summary__heading svg,
.comparison-summary__heading svg {
  width: 18px;
  height: 18px;
  flex: none;
}

.voltage-summary__heading h4,
.comparison-summary__heading h4 {
  margin: 0;
  color: #2f5571;
  font-size: 15px;
  font-weight: 650;
}

.voltage-ring {
  display: grid;
  width: clamp(142px, 12.5vw, 174px);
  aspect-ratio: 1;
  place-items: center;
  margin: 6px 0 8px;
  border-radius: 50%;
  background: conic-gradient(
    from 0deg,
    var(--ring-color) 0 var(--retention-angle),
    #e6eef3 var(--retention-angle) 360deg
  );
  filter: drop-shadow(0 5px 12px rgb(38 104 155 / 10%));
}

.voltage-ring[data-tone='low'] {
  --ring-color: #d58a2b;
}

.voltage-ring[data-tone='slight-low'] {
  --ring-color: #d7a64e;
}

.voltage-ring[data-tone='stable'] {
  --ring-color: #2c8a68;
}

.voltage-ring[data-tone='unknown'] {
  --ring-color: #8da0ad;
}

.voltage-ring__inner {
  display: grid;
  width: calc(100% - 28px);
  aspect-ratio: 1;
  place-content: center;
  border-radius: 50%;
  background: #f8fbfe;
  text-align: center;
}

.voltage-ring__inner strong {
  color: #174d79;
  font-size: clamp(28px, 2.65vw, 37px);
  font-weight: 720;
  letter-spacing: -1px;
  line-height: 1;
}

.voltage-ring__eyebrow {
  margin-bottom: 5px;
  color: #718596;
  font-size: 10px;
}

.voltage-ring__health {
  display: inline-flex;
  justify-self: center;
  margin-top: 7px;
  padding: 3px 8px;
  border-radius: 999px;
  background: #fff1df;
  color: #9d6020;
  font-size: 10px;
  font-weight: 650;
}

.voltage-ring__health[data-health-level='inspect'] {
  background: #fff0e9;
  color: #ad5628;
}

.voltage-ring__health[data-health-level='insufficient_data'] {
  background: #eef2f5;
  color: #5f7283;
}

.voltage-reference {
  margin: 0 0 8px;
  color: #647b8d;
  font-size: 10.5px;
  text-align: center;
}

.voltage-minmax {
  display: grid;
  width: 100%;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin: 0;
}

.voltage-minmax > div {
  display: grid;
  gap: 2px;
  padding: 8px 10px;
  border-radius: 8px;
  background: rgb(255 255 255 / 72%);
}

.voltage-minmax dt {
  color: #6b8092;
  font-size: 10px;
}

.voltage-minmax dd {
  margin: 0;
  color: #315b79;
  font-size: 13px;
  font-weight: 650;
}

.comparison-summary {
  display: flex;
  min-height: 260px;
  flex-direction: column;
  padding: 15px 18px;
  border: 1px solid #e0e9f0;
  border-radius: 12px;
  background: #fbfdff;
}

.comparison-summary__heading {
  justify-content: space-between;
}

.comparison-summary__heading > span {
  color: #65798b;
  font-size: 12px;
}

.comparison-headline {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
  margin: 10px 0 11px;
  padding-bottom: 11px;
  border-bottom: 1px solid #e1e9ef;
}

.comparison-headline > div {
  display: grid;
  gap: 3px;
}

.comparison-headline span {
  color: #617789;
  font-size: 12px;
}

.comparison-headline strong {
  color: #246ca8;
  font-size: clamp(25px, 2.4vw, 34px);
  font-weight: 690;
  line-height: 1.1;
}

.comparison-headline strong[data-tone='low'] {
  color: #b37928;
}

.comparison-headline strong[data-tone='slight-low'] {
  color: #ad7840;
}

.comparison-headline strong[data-tone='stable'] {
  color: #24815f;
}

.voltage-bars {
  display: grid;
  flex: none;
  gap: 9px;
}

.voltage-bar {
  display: grid;
  gap: 5px;
}

.voltage-bar > div:first-child {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  color: #62788a;
  font-size: 12px;
}

.voltage-bar b {
  color: #35566e;
  font-weight: 650;
}

.voltage-bar__track {
  height: 13px;
  overflow: hidden;
  border-radius: 999px;
  background: #eaf1f5;
}

.voltage-bar__track i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #2d80bf 0%, #4793c7 100%);
}

.voltage-notice {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  margin-top: auto;
  padding: 9px 11px;
  border: 1px solid #f1e0bd;
  border-radius: 9px;
  background: #fff8e9;
  color: #a66c17;
}

.voltage-notice[data-tone='stable'] {
  border-color: #c9e4d8;
  background: #f3faf7;
  color: #2d8061;
}

.voltage-notice svg {
  width: 20px;
  height: 20px;
  flex: none;
}

.voltage-notice b,
.voltage-notice small {
  display: block;
  line-height: 1.45;
}

.voltage-notice b {
  font-size: 12px;
  font-weight: 650;
}

.voltage-notice small {
  margin-top: 3px;
  font-size: 11px;
}

@media (max-width: 760px) {
  .data-panel__heading {
    align-items: flex-start;
    flex-direction: column;
    gap: 4px;
  }

  .backup-summary {
    grid-template-columns: 1fr;
  }

  .comparison-summary {
    min-height: 300px;
  }
}
</style>
