<script setup lang="ts">
import { computed, ref } from 'vue'
import type { EChartsCoreOption } from 'echarts/core'
import type {
  DetectorTrendPeriod,
  DetectorTrend,
  TimeSeriesPoint,
} from '../types'
import { formatDateTime } from '../utils'
import EChart from './EChart.vue'

const props = defineProps<{
  trend: DetectorTrend
}>()

const periods: Array<{
  key: DetectorTrendPeriod
  label: string
  range: string
}> = [
  {
    key: 'current24h',
    label: '近 24 小时',
    range: '事件发生前 24 小时',
  },
  {
    key: 'lastMonth',
    label: '上月同期',
    range: '上月同一 24 小时窗口',
  },
  {
    key: 'lastYear',
    label: '去年同期',
    range: '去年同一 24 小时窗口',
  },
]

const activePeriod = ref<DetectorTrendPeriod>('current24h')

const activeData = computed(
  () => props.trend[activePeriod.value],
)

const activePeriodMeta = computed(
  () =>
    periods.find((period) => period.key === activePeriod.value) ?? periods[0],
)

const activeWindowLabel = computed(() => {
  const points = activeData.value.doseRate
  if (points.length === 0) {
    return '当前窗口无数据'
  }
  return `${formatDateTime(points[0]!.time)} — ${formatDateTime(points.at(-1)!.time)}`
})

const periodPointCounts = computed(() =>
  Object.fromEntries(
    periods.map((period) => [
      period.key,
      props.trend[period.key].doseRate.length,
    ]),
  ) as Record<DetectorTrendPeriod, number>,
)

const timeLabels = computed(() =>
  Array.from(
    new Set([
      ...activeData.value.doseRate.map((point) => point.time),
      ...activeData.value.incident.map((point) => point.time),
    ]),
  ).sort((left, right) => new Date(left).getTime() - new Date(right).getTime()),
)

function alignSeries(points: TimeSeriesPoint[]) {
  const valuesByTime = new Map(
    points.map((point) => [point.time, point.value]),
  )

  return timeLabels.value.map((time) => valuesByTime.get(time) ?? null)
}

function missingCount(points: TimeSeriesPoint[]) {
  return timeLabels.value.length - alignSeries(points).filter(
    (value) => value !== null,
  ).length
}

const doseRateMissing = computed(() =>
  missingCount(activeData.value.doseRate),
)

const hasData = computed(() => activeData.value.doseRate.length > 0)

const doseRange = computed(() => {
  const values = activeData.value.doseRate
    .map((point) => point.value)
    .filter((value): value is number => value !== null)
  if (values.length === 0) {
    return { min: 0, max: 1 }
  }
  const min = Math.min(...values)
  const max = Math.max(...values)
  const padding = Math.max(
    (max - min) * 0.15,
    Math.max(Math.abs(max), 1) * 0.05,
  )
  return {
    min: Math.max(0, min - padding),
    max: max + padding,
  }
})

const sampleSummary = computed(() => {
  const total = timeLabels.value.length

  return {
    total,
    doseValid: total - doseRateMissing.value,
  }
})

function movePeriod(offset: number, event: KeyboardEvent) {
  const currentIndex = periods.findIndex(
    (period) => period.key === activePeriod.value,
  )
  const nextIndex =
    (currentIndex + offset + periods.length) % periods.length
  const nextPeriod = periods[nextIndex]

  if (!nextPeriod) {
    return
  }

  activePeriod.value = nextPeriod.key
  const switchElement = (event.currentTarget as HTMLElement).closest(
    '.period-switch',
  )

  requestAnimationFrame(() => {
    const buttons =
      switchElement?.querySelectorAll<HTMLButtonElement>('button')
    buttons?.[nextIndex]?.focus()
  })
}

function formatAxisTime(value: string) {
  return formatDateTime(value).slice(5, 16)
}

const chartOption = computed<EChartsCoreOption>(() => ({
  animationDuration: 420,
  color: ['#1976c9', '#d15b53'],
  tooltip: {
    trigger: 'axis',
    axisPointer: {
      type: 'line',
      label: {
        formatter: ({ value }: { value: unknown }) =>
          formatAxisTime(String(value)),
      },
    },
    backgroundColor: 'rgba(255, 255, 255, 0.98)',
    borderColor: '#d8e4ee',
    textStyle: {
      color: '#36536b',
      fontSize: 12,
    },
  },
  legend: {
    top: 0,
    right: 2,
    icon: 'roundRect',
    itemWidth: 10,
    itemHeight: 7,
    textStyle: {
      color: '#667f93',
      fontSize: 11,
    },
  },
  grid: {
    top: 38,
    right: 54,
    bottom: 26,
    left: 54,
  },
  xAxis: {
    type: 'category',
    boundaryGap: true,
    data: timeLabels.value,
    axisLine: {
      lineStyle: {
        color: '#dce6ee',
      },
    },
    axisTick: {
      show: false,
    },
    axisLabel: {
      color: '#8499aa',
      fontSize: 11,
      formatter: (value: string) => formatAxisTime(value),
    },
  },
  yAxis: [
    {
      type: 'value',
      name: 'μGy/h',
      min: doseRange.value.min,
      max: doseRange.value.max,
      nameTextStyle: {
        color: '#8a9dab',
        fontSize: 11,
        padding: [0, 0, 0, -18],
      },
      axisLabel: {
        color: '#8499aa',
        fontSize: 11,
        formatter: (value: number) => value.toFixed(3),
      },
      splitLine: {
        lineStyle: {
          color: '#edf2f6',
        },
      },
    },
  ],
  series: [
    {
      name: '剂量率',
      type: 'scatter',
      yAxisIndex: 0,
      data: alignSeries(activeData.value.doseRate),
      symbol: 'circle',
      symbolSize: 7,
      itemStyle: {
        borderColor: '#fff',
        borderWidth: 1.5,
      },
      emphasis: {
        scale: 1.35,
      },
    },
    {
      name: '异常区间',
      type: 'scatter',
      yAxisIndex: 0,
      data: alignSeries(activeData.value.incident),
      symbol: 'circle',
      symbolSize: 11,
      itemStyle: {
        color: '#d15b53',
        borderColor: '#fff',
        borderWidth: 2,
      },
    },
  ],
}))
</script>

<template>
  <section class="data-panel" aria-labelledby="detector-data-title">
    <header class="data-panel__heading">
      <div>
        <h3 id="detector-data-title">电离室 · 剂量率与异常区间</h3>
        <small>每个事件固定展示一个完整 24 小时窗口</small>
      </div>
      <span>{{ activeWindowLabel }}</span>
    </header>

    <div class="period-controls">
      <div
        class="period-switch"
        role="tablist"
        aria-label="电离室数据时间范围"
      >
        <button
          v-for="period in periods"
          :key="period.key"
          :id="`detector-period-${period.key}`"
          type="button"
          role="tab"
          aria-controls="detector-period-panel"
          :aria-selected="activePeriod === period.key"
          :tabindex="activePeriod === period.key ? 0 : -1"
          :class="{ active: activePeriod === period.key }"
          @click="activePeriod = period.key"
          @keydown.left.prevent="movePeriod(-1, $event)"
          @keydown.right.prevent="movePeriod(1, $event)"
        >
          <span>{{ period.label }}</span>
          <small>{{ periodPointCounts[period.key] }} 点</small>
        </button>
      </div>
    </div>

    <div
      id="detector-period-panel"
      class="period-panel"
      role="tabpanel"
      :aria-labelledby="`detector-period-${activePeriod}`"
    >
      <div v-if="hasData" class="chart-stage">
        <EChart
          :option="chartOption"
          :label="`${activePeriodMeta.label}剂量率散点图`"
          height="100%"
        />
      </div>
      <div v-else class="chart-stage chart-stage--empty">
        当前时段没有可用的剂量率数据
      </div>

      <div class="sampling-summary" aria-live="polite">
        <span>时段采样点 {{ sampleSummary.total }} 个</span>
        <span :data-missing="doseRateMissing > 0">
          剂量率有效 {{ sampleSummary.doseValid }} 个
          <template v-if="doseRateMissing > 0">
            · 缺测 {{ doseRateMissing }} 个
          </template>
        </span>
      </div>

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
  gap: 7px;
  padding: 14px;
  border: 1px solid var(--color-line);
  border-radius: var(--radius-panel);
  background: #fff;
}

.data-panel__heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
  margin-bottom: 2px;
}

.data-panel__heading h3 {
  margin: 0;
  color: #244b69;
  font-size: 16px;
  font-weight: 650;
  line-height: 1.45;
}

.data-panel__heading small {
  display: block;
  margin-top: 2px;
  color: #718596;
  font-size: 10.5px;
}

.data-panel__heading > span {
  color: #718596;
  font-size: 10.5px;
  white-space: nowrap;
}

.period-controls {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-top: 0;
}

.period-panel {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  gap: 7px;
}

.chart-stage {
  position: relative;
  min-height: 150px;
  flex: 1;
}

.chart-stage--empty {
  display: grid;
  place-items: center;
  border: 1px dashed #d7e3ec;
  border-radius: 10px;
  background: #f8fbfd;
  color: #6b8092;
  font-size: 13px;
}

.period-switch {
  display: inline-flex;
  gap: 3px;
  padding: 3px;
  border: 1px solid #d6e2eb;
  border-radius: 8px;
  background: #f4f8fb;
}

.period-switch button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 32px;
  padding: 0 13px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #526c80;
  font-size: 12px;
  white-space: nowrap;
}

.period-switch button small {
  color: #8195a5;
  font-size: 10px;
}

.period-switch button:hover {
  color: #176cc0;
}

.period-switch button.active {
  background: #fff;
  box-shadow: 0 1px 4px rgb(28 71 104 / 12%);
  color: #176cc0;
  font-weight: 600;
}

.sampling-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  margin: 0;
  padding: 0 1px;
}

.sampling-summary span {
  padding: 3px 8px;
  border-radius: 999px;
  background: #f2f6f9;
  color: #5f7487;
  font-size: 11px;
  line-height: 1.4;
}

.sampling-summary span[data-missing="true"] {
  background: #fff6e6;
  color: #9a6918;
}

@media (max-width: 640px) {
  .data-panel {
    padding: 16px;
  }

  .data-panel__heading {
    flex-direction: column;
    gap: 9px;
  }

  .period-controls {
    align-items: flex-start;
    flex-direction: column;
    gap: 9px;
    margin-top: 2px;
  }

  .period-switch {
    display: grid;
    width: 100%;
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .period-switch button {
    padding: 0 5px;
  }
}
</style>
