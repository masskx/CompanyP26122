<script setup lang="ts">
import {
  computed,
  defineAsyncComponent,
  onBeforeUnmount,
  onMounted,
} from 'vue'
import MaintenanceEventList from './components/MaintenanceEventList.vue'
import MaintenanceToolbar from './components/MaintenanceToolbar.vue'
import { useMaintenanceStore } from './stores/maintenance'
import { formatDateTime } from './utils'

const MaintenanceEventDialog = defineAsyncComponent(
  () => import('./components/MaintenanceEventDialog.vue'),
)
const maintenance = useMaintenanceStore()
const backendUnavailable = computed(
  () =>
    maintenance.loadError === '后端go服务未启动',
)

const scanTone = computed(() => {
  if (maintenance.scanStatusError) {
    return 'unavailable'
  }
  if (!maintenance.scanStatus) {
    return 'missing'
  }
  if (maintenance.scanStatus.isStale) {
    return 'stale'
  }
  return maintenance.scanStatus.status
})

const scanTitle = computed(() => {
  if (maintenance.loading) {
    return '扫描加载中'
  }
  if (maintenance.scanStatusError) {
    return '扫描状态不可用'
  }
  if (!maintenance.scanStatus) {
    return '尚未扫描'
  }
  if (maintenance.scanStatus.status === 'running') {
    return '正在分析'
  }
  if (maintenance.scanStatus.isStale) {
    return '分析结果已过期'
  }
  if (maintenance.scanStatus.status === 'partial') {
    return '扫描部分完成'
  }
  if (maintenance.scanStatus.status === 'failed') {
    return '扫描失败'
  }
  return '扫描正常'
})

const scanDetail = computed(() => {
  if (maintenance.loading) {
    return '正在读取最新记录'
  }
  if (maintenance.scanStatusError) {
    return '事件列表仍可查看'
  }
  if (!maintenance.scanStatus) {
    return '无扫描记录或存在漏跑'
  }
  if (
    maintenance.scanStatus.status === 'running' ||
    maintenance.triggeringScan
  ) {
    return '正在分析上一自然日 24 小时数据'
  }
  if (maintenance.scanStatus.isStale) {
    return maintenance.scanStatus.window?.end
      ? `批次截止 ${formatDateTime(maintenance.scanStatus.window.end)}`
      : '需要重新分析'
  }
  if (maintenance.scanStatus.status === 'failed') {
    return maintenance.scanStatus.error || '未返回失败原因'
  }
  if (maintenance.scanStatus.status === 'partial') {
    return maintenance.scanStatus.error || '部分站点分析未完成'
  }
  if (maintenance.scanStatus.status === 'ready') {
    const eventCount = maintenance.scanStatus.eventCount ?? 0
    if (eventCount === 0) {
      return maintenance.pendingCount > 0
        ? `本批次无新事件 · 保留 ${maintenance.pendingCount} 条历史待处理`
        : '本批次未发现需要处理的事件'
    }
    return `本批次 ${eventCount} 条 · 历史待处理 ${maintenance.pendingCount} 条`
  }
  return maintenance.scanStatus.finishedAt
    ? formatDateTime(maintenance.scanStatus.finishedAt)
    : '分析已完成'
})

onMounted(() => {
  void maintenance.start()
})

onBeforeUnmount(() => {
  maintenance.stopStream()
})
</script>

<template>
  <main class="maintenance-page">
    <div class="maintenance-page__inner">
      <header class="maintenance-page__header">
        <h1>设备预测性维护</h1>

        <div class="maintenance-page__statuses">
          <section
            v-if="backendUnavailable"
            class="maintenance-load-error"
            title="后端go服务未启动"
            role="alert"
          >
            <span
              class="maintenance-load-error__mark"
              aria-hidden="true"
            ></span>
            <div class="maintenance-status-copy">
              <strong>后端服务未启动</strong>
              <small>请启动 Go 服务后刷新页面</small>
            </div>
          </section>

          <section
            v-else
            class="maintenance-scan-status"
            :data-status="scanTone"
            :title="scanDetail"
            aria-live="polite"
          >
            <span
              class="maintenance-scan-status__mark"
              aria-hidden="true"
            ></span>
            <div class="maintenance-status-copy">
              <strong>{{ scanTitle }}</strong>
              <small>{{ scanDetail }}</small>
            </div>
            <button
              type="button"
              class="maintenance-scan-status__action"
              :disabled="
                maintenance.triggeringScan ||
                maintenance.scanStatus?.status === 'running'
              "
              @click="maintenance.runScan"
            >
              {{
                maintenance.triggeringScan ||
                maintenance.scanStatus?.status === 'running'
                  ? '分析中'
                  : '立即分析'
              }}
            </button>
          </section>

          <section
            v-if="!backendUnavailable && maintenance.loadError"
            class="maintenance-load-error"
            :title="maintenance.loadError"
            role="alert"
          >
            <span
              class="maintenance-load-error__mark"
              aria-hidden="true"
            ></span>
            <div class="maintenance-status-copy">
              <strong>事件加载失败</strong>
              <small>{{ maintenance.loadError }}</small>
            </div>
            <button
              type="button"
              :disabled="maintenance.loading"
              @click="maintenance.load"
            >
              重试
            </button>
          </section>
        </div>
      </header>

      <MaintenanceToolbar />
      <MaintenanceEventList />
    </div>

    <MaintenanceEventDialog
      v-if="maintenance.selectedEvent"
      :event="maintenance.selectedEvent"
    />

    <Transition name="notice">
      <div
        v-if="maintenance.notice"
        class="maintenance-notice"
        role="status"
        aria-live="polite"
      >
        <span aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none">
            <path
              d="M5.5 12.5L9.5 16.5L18.5 7.5"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
        </span>
        {{ maintenance.notice }}
      </div>
    </Transition>
  </main>
</template>

<style scoped>
.maintenance-page {
  min-height: 100vh;
  padding: 30px 34px 94px;
  background:
    radial-gradient(circle at 88% -5%, rgb(18 110 208 / 8%), transparent 34rem),
    linear-gradient(180deg, #edf3f8 0%, #f3f6f9 44%, #f5f7f9 100%);
}

.maintenance-page__inner {
  display: grid;
  width: min(100%, 1480px);
  gap: 14px;
  margin: 0 auto;
}

.maintenance-page__header {
  display: flex;
  min-height: 46px;
  min-width: 0;
  align-items: center;
  gap: 18px;
  padding: 4px 2px 2px;
}

.maintenance-page__header h1 {
  flex: none;
  margin: 0;
  color: #153c5c;
  font-size: clamp(26px, 2.2vw, 28px);
  font-weight: 680;
  letter-spacing: 0.2px;
  line-height: 1.2;
}

.maintenance-page__statuses {
  display: flex;
  min-width: 0;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin-left: auto;
}

.maintenance-scan-status,
.maintenance-load-error {
  display: flex;
  width: 252px;
  height: 44px;
  min-width: 0;
  align-items: center;
  justify-content: flex-start;
  gap: 10px;
  overflow: hidden;
  padding: 0 9px;
  border: 1px solid #d6e4ed;
  border-radius: 8px;
  background: #f8fbfd;
}

.maintenance-scan-status__mark {
  width: 8px;
  height: 8px;
  flex: none;
  border-radius: 50%;
  background: #38926f;
  box-shadow: 0 0 0 3px #e2f3eb;
}

.maintenance-load-error__mark {
  width: 8px;
  height: 8px;
  flex: none;
  border-radius: 50%;
  background: #b6525f;
  box-shadow: 0 0 0 3px #f8e4e7;
}

.maintenance-scan-status[data-status="failed"] {
  border-color: #ecd1d5;
  background: #fff8f8;
}

.maintenance-scan-status[data-status="running"] {
  border-color: #bfd8ed;
  background: #f5faff;
}

.maintenance-scan-status[data-status="running"] .maintenance-scan-status__mark {
  background: #176cc0;
  box-shadow: 0 0 0 3px #dcecfb;
}

.maintenance-scan-status[data-status="partial"],
.maintenance-scan-status[data-status="stale"] {
  border-color: #e5dcc9;
  background: #fffbf3;
}

.maintenance-scan-status[data-status="partial"] .maintenance-scan-status__mark,
.maintenance-scan-status[data-status="stale"] .maintenance-scan-status__mark {
  background: #a97828;
  box-shadow: 0 0 0 3px #f7edda;
}

.maintenance-scan-status[data-status="failed"] .maintenance-scan-status__mark {
  background: #b6525f;
  box-shadow: 0 0 0 3px #f8e4e7;
}

.maintenance-scan-status[data-status="missing"],
.maintenance-scan-status[data-status="unavailable"] {
  border-color: #e5dcc9;
  background: #fffbf3;
}

.maintenance-scan-status[data-status="missing"] .maintenance-scan-status__mark,
.maintenance-scan-status[data-status="unavailable"] .maintenance-scan-status__mark {
  background: #a97828;
  box-shadow: 0 0 0 3px #f7edda;
}

.maintenance-status-copy {
  display: grid;
  min-width: 0;
  flex: 1;
  gap: 1px;
  text-align: left;
}

.maintenance-status-copy strong,
.maintenance-status-copy small {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.maintenance-status-copy strong {
  color: #355a74;
  font-size: 12px;
  font-weight: 650;
  line-height: 1.35;
}

.maintenance-status-copy small {
  color: #5b7183;
  font-size: 10px;
  line-height: 1.35;
}

.maintenance-scan-status button,
.maintenance-load-error button {
  height: 28px;
  flex: none;
  padding: 0 8px;
  border: 1px solid #cbdce8;
  border-radius: 6px;
  background: #fff;
  color: #376b91;
  font-size: 11px;
  line-height: 1;
  white-space: nowrap;
}

.maintenance-scan-status button:disabled,
.maintenance-load-error button:disabled {
  opacity: 0.55;
}

.maintenance-load-error {
  border-color: #ebc9ce;
  background: #fff7f8;
}

.maintenance-notice {
  position: fixed;
  z-index: 80;
  bottom: 24px;
  left: 50%;
  display: flex;
  align-items: center;
  gap: 9px;
  max-width: calc(100vw - 32px);
  padding: 10px 16px 10px 12px;
  border: 1px solid #d5e6df;
  border-radius: 8px;
  background: #f7fcf9;
  box-shadow: 0 13px 36px rgb(19 57 38 / 16%);
  color: #376f5a;
  font-size: 13px;
  transform: translateX(-50%);
}

.maintenance-notice > span {
  display: grid;
  width: 24px;
  height: 24px;
  flex: none;
  place-items: center;
  border-radius: 50%;
  background: #def2e8;
  color: #2e8665;
}

.maintenance-notice svg {
  width: 16px;
  height: 16px;
}

.notice-enter-active,
.notice-leave-active {
  transition:
    opacity 160ms ease,
    transform 160ms ease;
}

.notice-enter-from,
.notice-leave-to {
  opacity: 0;
  transform: translate(-50%, 8px);
}

@media (max-width: 760px) {
  .maintenance-page {
    padding: 23px 17px 94px;
  }

  .maintenance-page__header {
    align-items: flex-start;
    flex-direction: column;
    gap: 8px;
  }

  .maintenance-page__statuses {
    width: 100%;
    flex-wrap: wrap;
    justify-content: flex-start;
    margin-left: 0;
  }

  .maintenance-scan-status,
  .maintenance-load-error {
    width: min(252px, 100%);
    min-width: 0;
    flex: 1 1 252px;
    max-width: 100%;
  }

  .maintenance-notice {
    bottom: 16px;
  }
}
</style>
