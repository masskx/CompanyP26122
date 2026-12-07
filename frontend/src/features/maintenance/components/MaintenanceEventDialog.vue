<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useMaintenanceStore } from '../stores/maintenance'
import {
  eventSourceLabels,
  healthLevelLabels,
  type MaintenanceEvent,
} from '../types'
import { formatDateTime } from '../utils'
import BackupDataPanel from './BackupDataPanel.vue'
import DetectorDataPanel from './DetectorDataPanel.vue'
import EventIdDisplay from './EventIdDisplay.vue'
import MaintenanceResultWorkspace from './MaintenanceResultWorkspace.vue'

const props = defineProps<{
  event: MaintenanceEvent
}>()

const maintenance = useMaintenanceStore()
const closeButton = ref<HTMLButtonElement | null>(null)
let previousBodyOverflow = ''

function handleWindowKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    maintenance.closeEvent()
  }
}

onMounted(async () => {
  previousBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  window.addEventListener('keydown', handleWindowKeydown)
  await nextTick()
  closeButton.value?.focus()
})

onBeforeUnmount(() => {
  document.body.style.overflow = previousBodyOverflow
  window.removeEventListener('keydown', handleWindowKeydown)
})
</script>

<template>
  <Teleport to="body">
    <div class="event-dialog-backdrop">
      <section
        class="event-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="event-dialog-title"
      >
        <header class="event-dialog__header">
          <div class="event-dialog__title-row">
            <div class="event-dialog__heading-main">
              <div class="event-dialog__title-line">
                <h2 id="event-dialog-title">{{ event.eventTitle }}</h2>
                <div class="event-dialog__badges">
                  <span class="risk-tag" :data-health-level="event.healthLevel">
                    {{ healthLevelLabels[event.healthLevel] }}
                  </span>
                  <span class="status-tag" :data-status="event.status">
                    {{
                      event.status === 'pending'
                        ? '待人工审核'
                        : '已审核归档'
                    }}
                  </span>
                </div>
              </div>
              <div class="event-dialog__meta">
                <span class="event-dialog__id">
                  <small>事件 ID</small>
                  <EventIdDisplay :id="event.id" :truncate="false" />
                </span>
                <span>
                  <small>站点</small>
                  {{ event.siteId }} · {{ event.siteName }}
                </span>
                <span>
                  <small>触发时间</small>
                  <time :datetime="event.triggeredAt">
                    {{ formatDateTime(event.triggeredAt) }}
                  </time>
                </span>
                <span>
                  <small>事件来源</small>
                  {{ eventSourceLabels[event.eventSource] }}
                </span>
                <span>
                  <small>设备</small>
                  {{ event.equipmentName }}
                </span>
              </div>
            </div>
            <button
              ref="closeButton"
              type="button"
              class="event-dialog__close"
              aria-label="关闭事件详情"
              @click="maintenance.closeEvent"
            >
              <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <path
                  d="M7 7L17 17M17 7L7 17"
                  stroke="currentColor"
                  stroke-width="1.8"
                  stroke-linecap="round"
                />
              </svg>
            </button>
          </div>
        </header>

        <div class="event-dialog__body">
          <div class="analysis-view">
            <section class="analysis-section">
              <div class="data-panels">
                <div
                  v-if="maintenance.detailLoading"
                  class="detail-placeholder"
                >
                  正在读取同比环比数据…
                </div>
                <div
                  v-else-if="maintenance.detailError"
                  class="detail-placeholder detail-placeholder--error"
                >
                  <strong>分析详情加载失败</strong>
                  <span>{{ maintenance.detailError }}</span>
                </div>
                <BackupDataPanel
                  v-else-if="
                    event.equipmentType === 'backup_power' && event.backupTrend
                  "
                  :trend="event.backupTrend"
                  :health-level="event.healthLevel"
                />
                <DetectorDataPanel
                  v-else-if="
                    event.equipmentType === 'detector' && event.detectorTrend
                  "
                  :trend="event.detectorTrend"
                />
                <div v-else class="detail-placeholder">
                  当前事件没有可绘制的趋势数据
                </div>
              </div>
            </section>

            <MaintenanceResultWorkspace :event="event" />
          </div>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.event-dialog-backdrop {
  position: fixed;
  z-index: 70;
  inset: 0;
  display: grid;
  place-items: center;
  padding: 12px;
  background: rgb(4 25 43 / 56%);
  backdrop-filter: blur(3px);
}

.event-dialog {
  display: flex;
  width: min(1320px, 100%);
  height: min(1000px, calc(100dvh - 24px));
  max-width: 100%;
  max-height: calc(100dvh - 24px);
  flex-direction: column;
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 48%);
  border-radius: 14px;
  background: #fff;
  box-shadow: 0 30px 90px rgb(0 16 31 / 36%);
}

.event-dialog__header {
  position: relative;
  flex: none;
  padding: 10px 64px 9px 18px;
  border-bottom: 1px solid #e2eaf0;
  background: #fff;
}

.event-dialog__title-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  margin-top: 0;
  padding-right: 0;
}

.event-dialog__title-row h2 {
  margin: 0;
  color: #173e5c;
  font-size: 21px;
  font-weight: 680;
  letter-spacing: 0.1px;
  line-height: 1.4;
}

.event-dialog__heading-main {
  min-width: 0;
}

.event-dialog__title-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
}

.event-dialog__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 5px 18px;
  margin-top: 5px;
  color: #405f76;
  font-size: 11.5px;
}

.event-dialog__meta > span {
  display: inline-flex;
  align-items: baseline;
  gap: 7px;
}

.event-dialog__meta > .event-dialog__id {
  min-width: 0;
  flex: 1 1 100%;
  align-items: center;
}

.event-dialog__meta small {
  color: #65798b;
  font-size: 11.5px;
}

.event-dialog__close {
  position: absolute;
  top: 8px;
  right: 13px;
  display: grid;
  width: 40px;
  height: 40px;
  flex: none;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: #65798b;
  line-height: 0;
}

.event-dialog__close:hover {
  background: #eef3f7;
  color: #355a74;
}

.event-dialog__close svg {
  display: block;
  width: 21px;
  height: 21px;
}

.event-dialog__badges {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 0;
}

.risk-tag,
.status-tag {
  display: inline-flex;
  padding: 4px 8px;
  border-radius: 6px;
  background: #fff4dd;
  color: #94600b;
  font-size: 12px;
  line-height: 1.4;
}

.risk-tag[data-health-level="inspect"] {
  background: #fff0e9;
  color: #ad5628;
}

.risk-tag[data-health-level="insufficient_data"] {
  background: #eef2f5;
  color: #5f7283;
}

.status-tag {
  background: #eaf6f1;
  color: #2f765d;
}

.status-tag[data-status="pending"] {
  background: #fff5e8;
  color: #94600b;
}

.event-dialog__body {
  min-height: 0;
  flex: 1;
  overflow: hidden;
  padding: 12px 16px 14px;
  background: #f4f8fb;
  scrollbar-color: #b9cbd8 transparent;
  scrollbar-width: thin;
}

.analysis-view {
  display: grid;
  height: 100%;
  min-height: 0;
  grid-template-rows: minmax(260px, 1fr) 230px;
  gap: 10px;
}

.analysis-section {
  display: grid;
  min-height: 0;
  gap: 8px;
}

.data-panels {
  display: grid;
  height: 100%;
  min-height: 0;
  grid-template-columns: minmax(0, 1fr);
  align-items: stretch;
}

.detail-placeholder {
  display: grid;
  min-height: 220px;
  place-content: center;
  gap: 8px;
  border: 1px dashed #d6e2eb;
  border-radius: 12px;
  background: #f8fbfd;
  color: #667d8f;
  font-size: 13px;
  text-align: center;
}

.detail-placeholder--error {
  border-color: #ebc9ce;
  background: #fff8f9;
  color: #a14352;
}

.detail-placeholder strong,
.detail-placeholder span {
  display: block;
}

@media (max-width: 860px), (max-height: 650px) {
  .event-dialog {
    height: auto;
    max-height: calc(100dvh - 24px);
  }

  .event-dialog__body {
    overflow-y: auto;
  }

  .analysis-view {
    height: auto;
    grid-template-rows: auto auto;
  }
}

@media (max-width: 800px) {
  .event-dialog-backdrop {
    padding: 10px;
  }

  .event-dialog {
    max-height: calc(100dvh - 20px);
  }

  .event-dialog__header,
  .event-dialog__body {
    padding-right: 17px;
    padding-left: 17px;
  }

  .event-dialog__header {
    padding-right: 58px;
  }

  .event-dialog__title-row h2 {
    font-size: 20px;
  }
}

@media (max-width: 560px) {
  .event-dialog-backdrop {
    place-items: stretch;
    padding: 0;
  }

  .event-dialog {
    width: 100%;
    max-height: 100dvh;
    border-radius: 0;
  }

  .event-dialog__meta {
    align-items: flex-start;
    flex-direction: column;
    gap: 6px;
  }

}
</style>
