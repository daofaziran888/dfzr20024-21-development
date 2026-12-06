<template>
  <section class="swap-panel insurance-panel" data-testid="insurance-swap-panel">
    <div class="swap-head">
      <div class="swap-title">
        <h3>保险工作台 · 按展品调换核对单办理覆盖</h3>
        <p class="swap-hint">
          保险登记依据核对单确认实际要覆盖的替补册及其本人保单与余下展期；
          原展品保单按古籍编号属于原册，不能直接挪给替补册。
        </p>
      </div>
      <button class="btn" type="button" data-testid="insurance-swap-refresh" @click="load">刷新核对清单</button>
    </div>

    <p v-if="errorMessage" class="error-text swap-banner" role="alert" data-testid="insurance-swap-error">{{ errorMessage }}</p>
    <p v-else-if="notice" class="swap-notice" role="status" data-testid="insurance-swap-notice">{{ notice }}</p>

    <div class="table-scroll">
      <table class="data-table insurance-table">
        <thead>
          <tr>
            <th>核对单 / 分册</th>
            <th>替补实物</th>
            <th>余下展期</th>
            <th>替补保单核对</th>
            <th>覆盖登记</th>
            <th>办理</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="entry in entries"
            :key="entry.line_uid"
            :data-testid="`insurance-line-${entry.line_no}`"
            :data-status="entry.status"
          >
            <td>
              <strong>{{ entry.order_no }}</strong>
              <br />
              <span class="muted">
                第 {{ entry.line_no }} 册：{{ entry.outgoing_code }} → {{ entry.replacement_code }}
                ｜{{ entry.status }}{{ entry.order_cancelled ? '｜整单已取消' : '' }}
              </span>
            </td>
            <td>
              {{ entry.replacement?.展品代号 }}（{{ entry.replacement?.古籍编号 }}）
              <br /><span class="muted">{{ entry.replacement?.展品名称 }}</span>
              <br /><span class="muted">实物：{{ entry.replacement?.布展状态 }}</span>
            </td>
            <td>
              {{ entry.insurance_check.as_of }} → {{ entry.insurance_check.remaining_end || '—' }}
              <br /><span class="muted">约 {{ entry.insurance_check.remaining_days ?? '—' }} 天</span>
            </td>
            <td :class="entry.insurance_check.ok ? 'ok-text' : 'err-text'">
              {{ entry.insurance_check.ok ? '✓ 本人已确认保单覆盖' : '✗ ' + entry.insurance_check.reason }}
            </td>
            <td>
              <span v-if="entry.coverage" class="ok-text">
                ✓ {{ entry.coverage.保单编号 }}
                <br /><span class="muted">{{ entry.coverage.起保日期 }}~{{ entry.coverage.到期日期 }}｜经办人 {{ entry.coverage.经办人 }}</span>
              </span>
              <span v-else class="muted">未登记覆盖</span>
            </td>
            <td class="cover-cell">
              <input
                v-model="operator"
                class="operator-input"
                data-testid="insurance-operator"
                placeholder="经办人"
              />
              <button
                class="btn primary"
                type="button"
                :data-testid="`insurance-cover-btn-${entry.line_no}`"
                :disabled="busy[entry.line_uid] || entry.order_cancelled || Boolean(entry.coverage)"
                @click="coverOne(entry)"
              >
                {{ entry.coverage ? '已覆盖' : busy[entry.line_uid] ? '办理中…' : '按核对单办理覆盖' }}
              </button>
            </td>
          </tr>
          <tr v-if="!entries.length">
            <td colspan="6" class="empty-state">
              暂无展品调换核对单；在「展览策划」中提交批量调换后，此处会列出待覆盖的替补册与余下展期。
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="insurance-foot">
      <button class="btn" type="button" data-testid="insurance-cover-all" :disabled="coveringAll" @click="coverAll">
        {{ coveringAll ? '批量办理中…' : '为所有保单通过且未覆盖的明细一键办理' }}
      </button>
      <span class="muted">覆盖记录写入「保险登记」模块，关联调换单号与明细，可在保险列表中追溯。</span>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  coverAllSwapLines,
  coverSwapLine,
  getInsuranceSwapChecklist,
  type InsuranceChecklistEntry,
} from '@/api/exhibit-swap'

const entries = ref<InsuranceChecklistEntry[]>([])
const operator = ref('保险工作台 林敏')
const errorMessage = ref('')
const notice = ref('')
const busy = ref<Record<string, boolean>>({})
const coveringAll = ref(false)

async function load() {
  errorMessage.value = ''
  try {
    entries.value = await getInsuranceSwapChecklist()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '调换保险清单读取失败'
  }
}

async function coverOne(entry: InsuranceChecklistEntry) {
  const uid = entry.line_uid
  busy.value[uid] = true
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await coverSwapLine(entry.order_id, entry.line_no, { 经办人: operator.value || '保险工作台' })
    if (!result.ok) {
      errorMessage.value = result.message
    } else {
      notice.value = result.message
    }
    await load()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '保险覆盖办理失败'
  } finally {
    busy.value[uid] = false
  }
}

async function coverAll() {
  coveringAll.value = true
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await coverAllSwapLines({ 经办人: operator.value || '保险工作台' })
    notice.value = result.message
    await load()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '批量覆盖办理失败'
  } finally {
    coveringAll.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.swap-panel {
  margin: 18px 0 28px;
  padding: 16px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
}
.swap-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.swap-title h3 {
  margin: 0 0 4px;
  font-size: 16px;
}
.swap-hint {
  margin: 0;
  color: var(--muted);
  font-size: 12.5px;
  line-height: 1.7;
  max-width: 860px;
}
.swap-banner {
  margin: 8px 0;
  padding: 8px 12px;
  background: #fef3f2;
  border: 1px solid #fecdca;
  border-radius: 8px;
  font-size: 13px;
}
.swap-notice {
  margin: 8px 0;
  padding: 8px 12px;
  background: #ecfdf3;
  border: 1px solid #abefc6;
  color: #067647;
  border-radius: 8px;
  font-size: 13px;
}
.muted {
  color: var(--muted);
  font-size: 12px;
}
.ok-text { color: #067647; }
.err-text { color: #b42318; }
.insurance-table td {
  vertical-align: top;
  min-width: 150px;
  font-size: 12.5px;
  line-height: 1.6;
}
.cover-cell {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: stretch;
  min-width: 190px;
}
.operator-input {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 5px 8px;
  font-size: 12.5px;
}
.insurance-foot {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
  margin-top: 12px;
}
</style>
