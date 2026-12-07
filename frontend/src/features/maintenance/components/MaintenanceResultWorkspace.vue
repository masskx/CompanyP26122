<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useMaintenanceStore } from '../stores/maintenance'
import {
  type MaintenanceEvent,
  type ReviewOutcome,
  reviewOutcomeLabels,
} from '../types'
import { formatDateTime } from '../utils'
import AiAnalysisPanel from './AiAnalysisPanel.vue'

const props = defineProps<{
  event: MaintenanceEvent
}>()

const maintenance = useMaintenanceStore()
const outcome = ref<ReviewOutcome | null>(
  props.event.review?.outcome ?? null,
)
const comment = ref(props.event.review?.comment ?? '')
const isEditing = ref(false)

const isReviewed = computed(() => props.event.status === 'confirmed')
const isSubmitting = computed(
  () => maintenance.reviewingEventId === props.event.id,
)
const canSubmit = computed(
  () =>
    Boolean(outcome.value) &&
    !isSubmitting.value &&
    (!isReviewed.value || isEditing.value),
)
const noteId = computed(() => `review-note-${props.event.id}`)

watch(
  () => props.event.id,
  () => {
    outcome.value = props.event.review?.outcome ?? null
    comment.value = props.event.review?.comment ?? ''
    isEditing.value = false
    maintenance.clearReviewError()
  },
)

function startEditing() {
  if (!props.event.review) {
    return
  }

  outcome.value = props.event.review.outcome
  comment.value = props.event.review.comment
  isEditing.value = true
}

function cancelEditing() {
  outcome.value = props.event.review?.outcome ?? null
  comment.value = props.event.review?.comment ?? ''
  isEditing.value = false
}

async function submitReview() {
  if (!outcome.value || !canSubmit.value) {
    return
  }

  if (isEditing.value) {
    if (await maintenance.updateReview(
      props.event.id,
      outcome.value,
      comment.value,
    )) {
      isEditing.value = false
    }
    return
  }

  await maintenance.submitReview(
    props.event.id,
    outcome.value,
    comment.value,
  )
}
</script>

<template>
  <div class="result-workspace" :data-status="event.status">
    <section class="result-column conclusion-column">
      <header class="result-column__heading">
        <h3 id="ai-analysis-title">AI 分析结论</h3>
      </header>
      <AiAnalysisPanel
        class="conclusion-body"
        :analysis="event.aiAnalysis"
      />
    </section>

    <template v-if="isReviewed && event.review && !isEditing">
      <section class="result-column review-record-column">
        <header class="result-column__heading">
          <h3>人工审核记录</h3>
          <span class="archived-badge">已归档</span>
        </header>

        <div class="review-record">
          <span class="review-record__icon" aria-hidden="true">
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
          <dl>
            <div>
              <dt>审核结论</dt>
              <dd>{{ reviewOutcomeLabels[event.review.outcome] }}</dd>
            </div>
            <div>
              <dt>审核人</dt>
              <dd>{{ event.review.reviewedBy }}</dd>
            </div>
            <div>
              <dt>审核时间</dt>
              <dd>{{ formatDateTime(event.review.reviewedAt) }}</dd>
            </div>
          </dl>
        </div>
      </section>

      <section class="result-column review-note-column">
        <header class="result-column__heading">
          <h3>
            审核说明
            <span class="optional-label">（选填）</span>
          </h3>
          <button
            type="button"
            class="edit-review"
            @click="startEditing"
          >
            修改记录
          </button>
        </header>
        <p class="recorded-note">
          {{ event.review.comment || '未填写补充说明' }}
        </p>
      </section>
    </template>

    <template v-else>
      <section class="result-column review-outcome-column">
        <header class="result-column__heading">
          <h3>{{ isEditing ? '修改人工审核' : '人工审核与归档' }}</h3>
        </header>

        <fieldset class="review-choice">
          <legend>选择审核结论</legend>
          <div class="review-choice__grid">
            <label
              class="review-choice__card"
              :class="{ selected: outcome === 'accurate' }"
            >
              <input
                v-model="outcome"
                type="radio"
                value="accurate"
                name="review-outcome"
              />
              <span class="review-choice__mark" aria-hidden="true"></span>
              <b>结论准确</b>
            </label>
            <label
              class="review-choice__card"
              :class="{ selected: outcome === 'needs_revision' }"
            >
              <input
                v-model="outcome"
                type="radio"
                value="needs_revision"
                name="review-outcome"
              />
              <span class="review-choice__mark" aria-hidden="true"></span>
              <b>结论需修正</b>
            </label>
          </div>
        </fieldset>

        <div class="review-actions">
          <p
            v-if="maintenance.reviewError"
            class="review-error"
            role="alert"
          >
            {{ maintenance.reviewError }}
          </p>
          <p v-else class="review-hint">
            {{ outcome ? '审核结论已选择' : '选择结论后可归档' }}
          </p>
          <div class="review-actions__buttons">
            <button
              v-if="isEditing"
              type="button"
              class="secondary"
              @click="cancelEditing"
            >
              取消
            </button>
            <button
              type="button"
              :disabled="!canSubmit"
              @click="submitReview"
            >
              {{
                isSubmitting
                  ? '提交中…'
                  : isEditing
                    ? '保存修改'
                    : '确认归档'
              }}
            </button>
          </div>
        </div>
      </section>

      <section class="result-column review-note-column">
        <header class="result-column__heading">
          <h3>
            <label :for="noteId">审核说明</label>
            <span class="optional-label">（选填）</span>
          </h3>
        </header>
        <textarea
          :id="noteId"
          v-model="comment"
          maxlength="500"
          placeholder="填写核查情况或人工判断"
        ></textarea>
        <small class="note-counter">{{ comment.length }} / 500</small>
      </section>
    </template>
  </div>
</template>

<style scoped>
.result-workspace {
  display: grid;
  height: 100%;
  min-height: 0;
  grid-template-columns:
    minmax(380px, 1.55fr)
    minmax(230px, 0.72fr)
    minmax(280px, 0.88fr);
  gap: 10px;
  align-items: stretch;
}

.result-column {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  gap: 8px;
  overflow: hidden;
  padding: 12px 14px;
  border: 1px solid #dce7ef;
  border-radius: 12px;
  background: #fff;
}

.result-column__heading {
  display: flex;
  min-height: 24px;
  flex: none;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.result-column__heading h3 {
  display: flex;
  align-items: baseline;
  gap: 3px;
  margin: 0;
  color: #244b69;
  font-size: 16px;
  font-weight: 650;
  line-height: 1.4;
}

.conclusion-column {
  background: linear-gradient(180deg, #fff 0%, #fbfdff 100%);
}

.conclusion-body {
  min-height: 0;
  flex: 1;
}

.optional-label {
  color: #8092a1;
  font-size: 11px;
  font-weight: 500;
}

.archived-badge {
  flex: none;
  padding: 3px 8px;
  border-radius: 999px;
  background: #eaf6f1;
  color: #2f765d;
  font-size: 11px;
  line-height: 1.45;
}

.review-record {
  display: grid;
  min-height: 0;
  flex: 1;
  grid-template-columns: auto minmax(0, 1fr);
  align-content: start;
  gap: 10px;
  padding: 12px;
  border: 1px solid #dce9e3;
  border-radius: 9px;
  background: #f7fbf9;
}

.review-record__icon {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  border-radius: 50%;
  background: #dff2e9;
  color: #2d8766;
}

.review-record__icon svg {
  width: 17px;
  height: 17px;
}

.review-record dl {
  display: grid;
  min-width: 0;
  gap: 7px;
  margin: 0;
}

.review-record dl > div {
  display: grid;
  grid-template-columns: 58px minmax(0, 1fr);
  align-items: baseline;
  gap: 8px;
}

.review-record dt {
  color: #6a7f8f;
  font-size: 11px;
}

.review-record dd {
  min-width: 0;
  margin: 0;
  overflow: hidden;
  color: #34566f;
  font-size: 12px;
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.review-note-column {
  position: relative;
}

.recorded-note {
  min-height: 0;
  flex: 1;
  overflow: auto;
  margin: 0;
  padding: 11px 12px;
  border: 1px solid #dce6ee;
  border-radius: 8px;
  background: #fbfdff;
  color: #405f76;
  font-size: 13px;
  line-height: 1.7;
  scrollbar-color: #c3d2dd transparent;
  scrollbar-width: thin;
}

.edit-review {
  min-height: 30px;
  padding: 0 10px;
  border: 1px solid #b9d1c7;
  border-radius: 6px;
  background: #fff;
  color: #39745e;
  font-size: 11px;
  white-space: nowrap;
}

.edit-review:hover {
  border-color: #78ac95;
  background: #f8fcfa;
}

.review-choice {
  min-height: 0;
  margin: auto 0;
  padding: 0;
  border: 0;
}

.review-choice legend {
  margin-bottom: 5px;
  color: #586f81;
  font-size: 11px;
}

.review-choice__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px;
}

.review-choice__card {
  display: flex;
  min-width: 0;
  min-height: 42px;
  align-items: center;
  gap: 7px;
  padding: 7px 8px;
  border: 1px solid #d8e4ed;
  border-radius: 8px;
  background: #fff;
  cursor: pointer;
  transition:
    border-color 140ms ease,
    background-color 140ms ease,
    box-shadow 140ms ease;
}

.review-choice__card:hover {
  border-color: #9dbdd5;
  background: #fafdff;
}

.review-choice__card.selected {
  border-color: #5e9bcb;
  background: #f1f8fd;
  box-shadow: 0 0 0 2px rgb(23 108 192 / 7%);
}

.review-choice__card input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
}

.review-choice__mark {
  width: 16px;
  height: 16px;
  flex: none;
  border: 1px solid #b9cbd9;
  border-radius: 50%;
  background: #fff;
  box-shadow: inset 0 0 0 4px #fff;
}

.review-choice__card.selected .review-choice__mark {
  border-color: #176cc0;
  background: #176cc0;
}

.review-choice__card b {
  min-width: 0;
  color: #365a74;
  font-size: 12px;
  font-weight: 650;
  line-height: 1.35;
  white-space: nowrap;
}

.review-actions {
  display: flex;
  flex: none;
  flex-direction: column;
  gap: 7px;
  padding-top: 8px;
  border-top: 1px solid #edf2f5;
}

.review-hint,
.review-error {
  margin: 0;
  font-size: 11px;
  line-height: 1.4;
}

.review-hint {
  color: #7a8d9d;
}

.review-error {
  color: #a14352;
}

.review-actions__buttons {
  display: flex;
  gap: 7px;
}

.review-actions__buttons button {
  display: inline-flex;
  height: 36px;
  min-width: 0;
  flex: 1;
  align-items: center;
  justify-content: center;
  padding: 0 12px;
  border-radius: 7px;
  background: #176cc0;
  color: #fff;
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
}

.review-actions__buttons button.secondary {
  flex: 0 0 74px;
  border: 1px solid #cfdce6;
  background: #fff;
  color: #60788b;
}

.review-actions__buttons button:disabled {
  background: #d5e0e8;
  color: #7e93a3;
}

.review-note-column textarea {
  width: 100%;
  min-height: 104px;
  flex: 1;
  resize: none;
  padding: 10px 11px;
  border: 1px solid #d3dfe8;
  border-radius: 8px;
  background: #fbfdff;
  color: #405f76;
  font-size: 13px;
  line-height: 1.65;
}

.review-note-column textarea:focus {
  border-color: #77a7c8;
  outline: none;
  box-shadow: 0 0 0 3px rgb(23 108 192 / 8%);
}

.note-counter {
  flex: none;
  color: #8294a2;
  font-size: 10px;
  line-height: 1;
  text-align: right;
}

@media (max-width: 1000px), (max-height: 650px) {
  .result-workspace {
    height: auto;
    grid-template-columns: 1fr;
  }

  .result-column {
    min-height: 190px;
    overflow: visible;
  }

  .review-note-column textarea {
    min-height: 130px;
  }
}
</style>
