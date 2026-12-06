<template>
  <section class="swap-panel" data-testid="exhibit-swap-panel">
    <div class="swap-head">
      <div class="swap-title">
        <h3>逐件展品清单 · 展品调换核对单</h3>
        <p class="swap-hint">
          多选要替换的展品并为每件指定替补实物，一次提交整组调换；随后在核对单中逐册核对各自保单、实际展位、
          撤展交接与实物去向。已布展实物须完成撤展交接后，替补才能占用同一展位。
        </p>
      </div>
      <div class="swap-head-actions">
        <label class="ex-select">
          展览活动
          <select v-model.number="exhibitionId" data-testid="swap-exhibition-select" @change="loadAll">
            <option v-for="ex in exhibitions" :key="ex.id" :value="ex.id">
              {{ ex.展览主题 }}（#{{ ex.id }}）
            </option>
          </select>
        </label>
        <button class="btn" type="button" data-testid="swap-refresh" @click="loadAll">刷新清单</button>
      </div>
    </div>

    <p v-if="errorMessage" class="error-text swap-banner" role="alert" data-testid="swap-error">{{ errorMessage }}</p>
    <p v-else-if="notice" class="swap-notice" role="status" data-testid="swap-notice">{{ notice }}</p>

    <!-- 第一步：逐件清单、多选与替补配对 -->
    <div class="swap-card" data-testid="swap-manifest-card">
      <div class="swap-card-title">
        <span>① 勾选被换出展品，并为每册指定替补实物</span>
        <span class="swap-counts">
          在展 {{ manifest?.counts.on_show ?? items.filter((i) => i.角色 === '在展展品').length }} 册 ·
          替补实物 {{ manifest?.counts.replacements ?? items.filter((i) => i.角色 === '替补实物').length }} 册
        </span>
      </div>
      <div class="table-scroll">
        <table class="data-table swap-manifest-table">
          <thead>
            <tr>
              <th class="col-check">选</th>
              <th>代号</th>
              <th>展品 / 古籍编号</th>
              <th>角色</th>
              <th>实际展位</th>
              <th>实物状态与去向</th>
              <th>保管人</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="it in items"
              :key="it.id"
              :data-testid="`swap-item-${it.id}`"
              :class="{ 'row-selected': selectedIds.has(it.id), 'row-locked': lockedOutIds.has(it.id) }"
            >
              <td class="col-check">
                <input
                  type="checkbox"
                  :data-testid="`swap-select-${it.id}`"
                  :checked="selectedIds.has(it.id)"
                  :disabled="it.角色 !== '在展展品' || lockedOutIds.has(it.id)"
                  @change="toggleSelect(it)"
                />
              </td>
              <td><strong>{{ it.展品代号 }}</strong></td>
              <td class="name-cell">
                {{ it.展品名称 }}
                <br /><span class="muted">{{ it.古籍编号 }} · {{ it.展品编号 }}</span>
              </td>
              <td><span class="badge" :class="roleClass(it.角色)">{{ it.角色 }}</span></td>
              <td>{{ it.展位编号 || '—' }}</td>
              <td class="state-cell">
                <span class="badge" :class="stateClass(it.布展状态)">{{ it.布展状态 }}</span>
                <br /><span class="muted">{{ it.实物去向 || '—' }}</span>
              </td>
              <td>{{ it.保管人 || '—' }}</td>
            </tr>
            <tr v-if="!items.length">
              <td colspan="7" class="empty-state">该展览暂无逐件展品清单</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="selectedOut.length" class="pair-list" data-testid="swap-pair-list">
        <div v-for="out in selectedOut" :key="out.id" class="pair-row" :data-testid="`swap-pair-${out.id}`">
          <span class="pair-out">
            <strong>{{ out.展品代号 }}</strong>（{{ out.古籍编号 }}）
            <em>{{ out.布展状态 }}<template v-if="out.展位编号"> · {{ out.展位编号 }}</template></em>
          </span>
          <span class="pair-arrow">→</span>
          <label class="pair-rep">
            替补实物
            <select
              v-model.number="pairings[out.id]"
              :data-testid="`swap-rep-select-${out.id}`"
            >
              <option :value="0" disabled>选择替补实物…</option>
              <option
                v-for="rep in replacementItems"
                :key="rep.id"
                :value="rep.id"
                :disabled="lockedRepIds.has(rep.id) && pairings[out.id] !== rep.id"
              >
                {{ rep.展品代号 }}（{{ rep.古籍编号 }}）· {{ rep.布展状态 }}{{ lockedRepIds.has(rep.id) ? ' · 已关联在途/已办单' : '' }}
              </option>
            </select>
          </label>
          <span class="pair-state">
            <template v-if="pairedRep(out.id)">
              替补当前：<span class="badge" :class="stateClass(pairedRep(out.id)?.布展状态)">{{ pairedRep(out.id)?.布展状态 }}</span>
            </template>
            <span v-else class="muted">未指定</span>
          </span>
        </div>
        <div class="pair-submit">
          <button
            class="btn primary"
            type="button"
            data-testid="swap-submit"
            :disabled="submitting || !allPaired"
            @click="submitBatch"
          >
            {{ submitting ? '提交中…' : `② 一次提交整组调换（${selectedOut.length} 册）` }}
          </button>
          <button class="btn ghost" type="button" data-testid="swap-clear-selection" @click="clearSelection">
            清空多选
          </button>
          <span class="muted" v-if="!allPaired">每册都必须指定替补实物后才能提交</span>
        </div>
      </div>
    </div>

    <!-- 第二步：核对单逐条核对与分册办理 -->
    <div class="swap-card" data-testid="swap-orders-card">
      <div class="swap-card-title">
        <span>② 展品调换核对单（逐册核对保单、展位与实物去向）</span>
        <select v-model.number="currentOrderId" data-testid="swap-order-select" @change="onOrderSelect">
          <option :value="null">选择核对单查看…</option>
          <option v-for="o in orders" :key="o.id" :value="o.id">
            {{ o.order_no }} · {{ o.status }}（办结 {{ o.summary.done }}/{{ o.summary.total }}）
          </option>
        </select>
      </div>

      <div v-if="currentOrder" class="order-detail" data-testid="swap-order-detail" :data-order-no="currentOrder.order_no">
        <div class="order-head">
          <div class="order-head-info">
            <strong data-testid="swap-order-no">{{ currentOrder.order_no }}</strong>
            <span class="badge" :class="orderStatusClass(currentOrder.status)" data-testid="swap-order-status">{{ currentOrder.status }}</span>
            <span class="muted">申请日期 {{ currentOrder.申请日期 }} · 策展人 {{ currentOrder.curator }}</span>
            <span v-if="currentOrder.remark" class="muted">备注：{{ currentOrder.remark }}</span>
          </div>
          <div class="order-actions">
            <button class="btn" type="button" data-testid="swap-resume" @click="resumeOrder">恢复原请求</button>
            <button v-if="!cancelConfirm" class="btn danger" type="button" data-testid="swap-cancel-order" @click="cancelConfirm = true">
              取消整单
            </button>
            <template v-else>
              <button class="btn danger" type="button" data-testid="swap-cancel-confirm" @click="doCancel">确认取消（仅本单明细）</button>
              <button class="btn ghost" type="button" @click="cancelConfirm = false">返回</button>
            </template>
          </div>
        </div>

        <article
          v-for="line in currentOrder.lines"
          :key="line.line_uid"
          class="line-card"
          :data-testid="`swap-line-${line.line_no}`"
          :data-status="line.status"
        >
          <header class="line-head">
            <strong>第 {{ line.line_no }} 册：{{ line.outgoing_code }} → {{ line.replacement_code }}</strong>
            <span class="badge" :class="lineStatusClass(line.status)" data-testid="swap-line-status">{{ line.status }}</span>
            <span class="muted">同一展位：{{ line.booth || '—' }}</span>
          </header>

          <ul v-if="line.blockers.length" class="blocker-list" data-testid="swap-line-blockers">
            <li v-for="b in line.blockers" :key="b.code" class="blocker" :data-code="b.code">
              ⚠ {{ b.message }}
            </li>
          </ul>

          <div class="check-grid">
            <div class="check-col" data-testid="swap-outgoing-col">
              <h4>被换出实物：{{ line.outgoing?.展品代号 }}（{{ line.outgoing?.古籍编号 }}）</h4>
              <dl>
                <dt>展品名称</dt>
                <dd>{{ line.outgoing?.展品名称 || '—' }}</dd>
                <dt>实际展位 / 状态</dt>
                <dd>
                  {{ line.booth || '—' }}
                  <span class="badge" :class="stateClass(line.outgoing?.布展状态)">{{ line.outgoing?.布展状态 || '—' }}</span>
                </dd>
                <dt>原入展事实（保留）</dt>
                <dd v-if="line.outgoing?.入展事实">
                  {{ line.outgoing.入展事实.事实类型 }}｜{{ line.outgoing.入展事实.入展时间 }}｜
                  {{ line.outgoing.入展事实.经办人 }}｜展位 {{ line.outgoing.入展事实.展位编号 }}
                </dd>
                <dd v-else class="muted">无入展事实记录</dd>
                <dt>实物去向</dt>
                <dd>{{ line.outgoing?.实物去向 || '—' }}</dd>
                <dt>撤展交接</dt>
                <dd v-if="line.outgoing?.撤展交接">
                  {{ line.outgoing.撤展交接.time }}｜接收人 {{ line.outgoing.撤展交接.接收人 }}｜去向 {{ line.outgoing.撤展交接.去向 }}
                </dd>
                <dd v-else class="err-text">尚未完成实际撤展交接</dd>
                <dt>原展品保单（随原册，不挪用）</dt>
                <dd>
                  <span v-for="p in line.outgoing_insurance" :key="p.insurance_id" class="policy-chip">
                    {{ p.保单编号 }}｜{{ p.保险公司 }}｜到期 {{ p.到期日期 }}
                  </span>
                  <span v-if="!line.outgoing_insurance.length" class="muted">未登记保单</span>
                </dd>
              </dl>
            </div>

            <div class="check-col" data-testid="swap-replacement-col">
              <h4>替补实物：{{ line.replacement?.展品代号 }}（{{ line.replacement?.古籍编号 }}）</h4>
              <dl>
                <dt>展品名称</dt>
                <dd>{{ line.replacement?.展品名称 || '—' }}</dd>
                <dt>实物状态</dt>
                <dd><span class="badge" :class="stateClass(line.replacement?.布展状态)">{{ line.replacement?.布展状态 || '—' }}</span></dd>
                <dt>接收 / 保管</dt>
                <dd v-if="line.replacement && (line.replacement.布展状态 === '已接收暂存' || line.replacement.布展状态 === '已布展')">
                  已实际接收暂存｜保管人 {{ line.replacement.保管人 || '—' }}｜{{ line.replacement.暂存位置 || '未登记位置' }}
                </dd>
                <dd v-else class="err-text">仍待实际接收（已送达领取处 / 候选在册均不等于接收暂存）</dd>
                <dt>实物去向</dt>
                <dd>{{ line.replacement?.实物去向 || '—' }}</dd>
                <dt>替补保单核对（须本人已确认并覆盖余下展期）</dt>
                <dd :class="line.insurance_check.ok ? 'ok-text' : 'err-text'" data-testid="swap-insurance-check">
                  {{ line.insurance_check.ok ? '✓ ' : '✗ ' }}{{ line.insurance_check.reason }}
                </dd>
                <dt>调换覆盖登记</dt>
                <dd v-if="line.coverage" class="ok-text">
                  ✓ {{ line.coverage.保单编号 }}｜{{ line.coverage.起保日期 }} ~ {{ line.coverage.到期日期 }}
                  （余下 {{ line.coverage.余下展期天数 }} 天）｜经办人 {{ line.coverage.经办人 }}
                </dd>
                <dd v-else class="muted">尚未由保险工作台按本核对单登记余下展期覆盖</dd>
              </dl>
            </div>
          </div>

          <div v-if="line.status !== '已完成' && line.status !== '已取消'" class="line-actions">
            <input
              v-model="custodianInputs[line.line_uid]"
              class="line-input"
              :data-testid="`swap-custodian-${line.line_no}`"
              placeholder="暂存保管人（如：暂存员小周）"
            />
            <input
              v-model="locationInputs[line.line_uid]"
              class="line-input"
              :data-testid="`swap-location-${line.line_no}`"
              placeholder="暂存位置（可选）"
            />
            <button class="btn" type="button" :data-testid="`swap-receive-${line.line_no}`" :disabled="busy[line.line_uid]" @click="receiveLine(line)">
              接收暂存
            </button>
            <input
              v-model="handoverInputs[line.line_uid]"
              class="line-input"
              :data-testid="`swap-handover-${line.line_no}`"
              placeholder="撤展接收人（如：库房管理员张建）"
            />
            <input
              v-model="destinationInputs[line.line_uid]"
              class="line-input grow"
              :data-testid="`swap-destination-${line.line_no}`"
              placeholder="撤展去向（如：善本书库 K001-A-3-1）"
            />
            <button class="btn" type="button" :data-testid="`swap-withdraw-${line.line_no}`" :disabled="busy[line.line_uid]" @click="withdrawLine(line)">
              撤展交接
            </button>
            <button class="btn" type="button" :data-testid="`swap-cover-${line.line_no}`" :disabled="busy[line.line_uid]" @click="coverLine(line)">
              办理保险覆盖
            </button>
            <button class="btn primary" type="button" :data-testid="`swap-install-${line.line_no}`" :disabled="busy[line.line_uid]" @click="installLine(line)">
              替补布展（占用展位）
            </button>
            <span v-if="busy[line.line_uid]" class="muted">办理中…</span>
          </div>
          <div v-else class="line-terminal" :data-testid="`swap-terminal-${line.line_no}`">
            该明细状态为「{{ line.status }}」，已办理结果与实物去向保留。
          </div>

          <details class="line-events" :data-testid="`swap-events-${line.line_no}`">
            <summary>办理记录（{{ line.events.length }} 条）</summary>
            <ul>
              <li v-for="(event, index) in line.events" :key="index">
                <span class="muted">{{ event.time }}</span> {{ event.event }}｜{{ event.operator }}：{{ event.detail }}
              </li>
            </ul>
          </details>
        </article>
      </div>
      <p v-else class="empty-state">
        提交整组调换后，核对单将在此逐册展示保单核对、实际展位、撤展交接与双方实物去向。
      </p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { listEntries } from '@/api/backend-service'
import {
  cancelSwapOrder,
  coverSwapLine,
  createSwapOrder,
  getExhibitItems,
  listSwapOrders,
  resumeSwapOrder,
  runLineAction,
  type ExhibitItemsPayload,
  type SwapItem,
  type SwapLine,
  type SwapOrder,
} from '@/api/exhibit-swap'

const props = defineProps<{ exhibitionId?: number }>()

const exhibitions = ref<Array<{ id: number; 展览主题: string }>>([])
const exhibitionId = ref<number>(props.exhibitionId ?? 1)
const manifest = ref<ExhibitItemsPayload | null>(null)
const items = ref<SwapItem[]>([])
const orders = ref<SwapOrder[]>([])
const currentOrderId = ref<number | null>(null)
const currentOrder = ref<SwapOrder | null>(null)

const errorMessage = ref('')
const notice = ref('')
const submitting = ref(false)
const cancelConfirm = ref(false)
const busy = ref<Record<string, boolean>>({})

const selectedIds = ref<Set<number>>(new Set())
const pairings = ref<Record<number, number>>({})
const custodianInputs = ref<Record<string, string>>({})
const locationInputs = ref<Record<string, string>>({})
const handoverInputs = ref<Record<string, string>>({})
const destinationInputs = ref<Record<string, string>>({})

const selectedOut = computed(() =>
  items.value.filter((item) => item.角色 === '在展展品' && selectedIds.value.has(item.id)),
)
const replacementItems = computed(() => items.value.filter((item) => item.角色 === '替补实物'))
const allPaired = computed(() => selectedOut.value.every((out) => Boolean(pairings.value[out.id])))

const activeLines = computed(() =>
  orders.value.flatMap((order) =>
    order.lines.filter((line) => line.status === '已完成' || (!order.cancelled && line.status !== '已取消')),
  ),
)
const lockedOutIds = computed(() => new Set(activeLines.value.map((line) => line.outgoing_item_id)))
const lockedRepIds = computed(() => new Set(activeLines.value.map((line) => line.replacement_item_id)))

function pairedRep(outId: number): SwapItem | undefined {
  const repId = pairings.value[outId]
  return repId ? items.value.find((item) => item.id === repId) : undefined
}

function toggleSelect(item: SwapItem) {
  const next = new Set(selectedIds.value)
  if (next.has(item.id)) {
    next.delete(item.id)
    delete pairings.value[item.id]
  } else {
    next.add(item.id)
    if (!pairings.value[item.id]) pairings.value[item.id] = 0
  }
  selectedIds.value = next
}

function clearSelection() {
  selectedIds.value = new Set()
  pairings.value = {}
}

function lineStatusClass(status: string): string {
  if (status === '已完成') return 'badge-green'
  if (status === '已取消') return 'badge-gray'
  if (status === '受阻') return 'badge-red'
  if (status === '待接收替补') return 'badge-amber'
  if (status === '待替补布展') return 'badge-blue'
  return 'badge-gray'
}

function orderStatusClass(status: string): string {
  if (status === '已完成') return 'badge-green'
  if (status === '已取消') return 'badge-gray'
  if (status.includes('中止')) return 'badge-amber'
  if (status === '部分完成') return 'badge-amber'
  return 'badge-blue'
}

function stateClass(state?: string): string {
  if (state === '已布展') return 'badge-green'
  if (state === '已接收暂存') return 'badge-blue'
  if (state === '已撤展交接' || state === '已调出') return 'badge-gray'
  if (state === '受阻') return 'badge-red'
  if (state === '已送达领取处') return 'badge-amber'
  if (state === '已选待布展' || state === '候选在册') return 'badge-gray'
  return 'badge-gray'
}

function roleClass(role: string): string {
  return role === '替补实物' ? 'badge-purple' : 'badge-blue'
}

async function loadExhibitions() {
  try {
    const payload = await listEntries('exhibit')
    exhibitions.value = payload.items.map((row) => ({
      id: Number(row.id),
      展览主题: String(row['展览主题'] ?? `展览活动 #${row.id}`),
    }))
    if (!exhibitions.value.some((ex) => ex.id === exhibitionId.value) && exhibitions.value.length) {
      exhibitionId.value = exhibitions.value[0].id
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '展览列表读取失败'
  }
}

async function loadItems() {
  const payload = await getExhibitItems(exhibitionId.value)
  manifest.value = payload
  items.value = payload.items
}

async function loadOrders(keepCurrent = true) {
  orders.value = await listSwapOrders(exhibitionId.value)
  if (keepCurrent && currentOrderId.value != null) {
    const found = orders.value.find((order) => order.id === currentOrderId.value)
    if (found) currentOrder.value = found
    else currentOrder.value = null
  }
}

async function loadAll() {
  errorMessage.value = ''
  notice.value = ''
  try {
    await Promise.all([loadItems(), loadOrders()])
    if (currentOrderId.value == null && orders.value.length) {
      currentOrderId.value = orders.value[0].id
      currentOrder.value = orders.value[0]
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '调换数据读取失败'
  }
}

async function onOrderSelect() {
  if (currentOrderId.value == null) {
    currentOrder.value = null
    return
  }
  currentOrder.value = orders.value.find((order) => order.id === currentOrderId.value) ?? null
  cancelConfirm.value = false
}

async function submitBatch() {
  errorMessage.value = ''
  notice.value = ''
  const selections = selectedOut.value.map((out) => ({
    outgoing_item_id: out.id,
    replacement_item_id: pairings.value[out.id],
  }))
  if (selections.some((item) => !item.replacement_item_id)) {
    errorMessage.value = '请为每个选中的被换出展品指定替补实物'
    return
  }
  submitting.value = true
  try {
    const result = await createSwapOrder(exhibitionId.value, selections, { 策展人: '陈策展' })
    if (!result.ok || !result.order) {
      errorMessage.value = result.message || '调换提交失败'
      return
    }
    notice.value = result.message
    currentOrder.value = result.order
    currentOrderId.value = result.order.id
    clearSelection()
    await Promise.all([loadItems(), loadOrders(false)])
    currentOrder.value = result.order
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '调换提交失败'
  } finally {
    submitting.value = false
  }
}

async function applyLineResult(line: SwapLine, action: string, payload: Record<string, string>) {
  if (!currentOrder.value) return
  const uid = line.line_uid
  busy.value[uid] = true
  errorMessage.value = ''
  try {
    const result = await runLineAction(currentOrder.value.id, line.line_no, action, payload)
    if (!result.ok) {
      errorMessage.value = result.message
      await loadItems()
      await loadOrders()
      return
    }
    notice.value = result.message
    if (result.order) {
      currentOrder.value = result.order
      currentOrderId.value = result.order.id
    }
    await Promise.all([loadItems(), loadOrders(false)])
    if (result.order) currentOrder.value = result.order
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '明细办理失败'
  } finally {
    busy.value[uid] = false
  }
}

function receiveLine(line: SwapLine) {
  void applyLineResult(line, '接收暂存', {
    保管人: custodianInputs.value[line.line_uid] ?? '',
    暂存位置: locationInputs.value[line.line_uid] ?? '',
  })
}

function withdrawLine(line: SwapLine) {
  void applyLineResult(line, '撤展交接', {
    交接接收人: handoverInputs.value[line.line_uid] ?? '',
    实物去向: destinationInputs.value[line.line_uid] ?? '',
  })
}

function installLine(line: SwapLine) {
  void applyLineResult(line, '替补布展', {})
}

async function coverLine(line: SwapLine) {
  if (!currentOrder.value) return
  const uid = line.line_uid
  busy.value[uid] = true
  errorMessage.value = ''
  try {
    const result = await coverSwapLine(currentOrder.value.id, line.line_no, { 经办人: '保险工作台' })
    if (!result.ok) {
      errorMessage.value = result.message
      return
    }
    notice.value = result.message
    if (result.order) {
      currentOrder.value = result.order
      currentOrderId.value = result.order.id
    }
    await loadOrders(false)
    if (result.order) currentOrder.value = result.order
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '保险覆盖办理失败'
  } finally {
    busy.value[uid] = false
  }
}

async function resumeOrder() {
  if (!currentOrder.value) return
  errorMessage.value = ''
  try {
    const result = await resumeSwapOrder(currentOrder.value.id)
    if (!result.ok || !result.order) {
      errorMessage.value = result.message
      return
    }
    notice.value = result.message
    currentOrder.value = result.order
    await loadOrders(false)
    currentOrder.value = result.order
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '恢复原请求失败'
  }
}

async function doCancel() {
  if (!currentOrder.value) return
  errorMessage.value = ''
  try {
    const result = await cancelSwapOrder(currentOrder.value.id, { operator: currentOrder.value.curator || '策展人' })
    if (!result.ok || !result.order) {
      errorMessage.value = result.message
      return
    }
    notice.value = result.message
    currentOrder.value = result.order
    cancelConfirm.value = false
    await Promise.all([loadItems(), loadOrders(false)])
    currentOrder.value = result.order
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '取消整单失败'
  }
}

onMounted(async () => {
  await loadExhibitions()
  await loadAll()
})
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
  max-width: 820px;
}
.swap-head-actions {
  display: flex;
  gap: 8px;
  align-items: flex-end;
  flex-wrap: wrap;
}
.ex-select {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted);
}
.ex-select select,
.swap-card-title select,
.line-input {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 6px 8px;
  font-size: 13px;
  background: #fff;
  color: #1f2937;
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
.swap-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px;
  margin-bottom: 14px;
  background: #fcfdfc;
}
.swap-card-title {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  font-weight: 600;
  font-size: 14px;
  margin-bottom: 10px;
}
.swap-counts {
  font-weight: 400;
  font-size: 12px;
  color: var(--muted);
}
.swap-manifest-table .col-check {
  width: 36px;
  text-align: center;
}
.name-cell {
  min-width: 240px;
}
.state-cell {
  min-width: 220px;
}
.muted {
  color: var(--muted);
  font-size: 12px;
}
.row-selected {
  background: #f0f7ff;
}
.row-locked {
  opacity: 0.72;
}
.badge {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 12px;
  line-height: 1.7;
  white-space: nowrap;
  border: 1px solid transparent;
}
.badge-green { background: #ecfdf3; color: #067647; border-color: #abefc6; }
.badge-red { background: #fef3f2; color: #b42318; border-color: #fecdca; }
.badge-amber { background: #fffaeb; color: #b54708; border-color: #fedf89; }
.badge-blue { background: #eff8ff; color: #175cd3; border-color: #b2ddff; }
.badge-purple { background: #f4f3ff; color: #5925dc; border-color: #d9d6fe; }
.badge-gray { background: #f2f4f7; color: #475467; border-color: #e4e7ec; }
.pair-list {
  margin-top: 12px;
  border-top: 1px dashed var(--border);
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.pair-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 10px;
  font-size: 13px;
}
.pair-out {
  min-width: 230px;
}
.pair-out em {
  display: block;
  font-style: normal;
  color: var(--muted);
  font-size: 12px;
}
.pair-arrow {
  font-weight: 700;
  color: var(--brand);
  font-size: 16px;
}
.pair-rep {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--muted);
}
.pair-rep select {
  min-width: 260px;
}
.pair-state {
  font-size: 12px;
}
.pair-submit {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.btn.danger {
  color: #b42318;
  border-color: #fecdca;
  background: #fff;
}
.order-detail {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.order-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  align-items: flex-start;
  padding: 10px 12px;
  background: #f6f9f7;
  border: 1px solid var(--border);
  border-radius: 8px;
}
.order-head-info {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
  font-size: 13px;
}
.order-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.line-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px;
  background: #fff;
}
.line-card[data-status='受阻'] {
  border-color: #fecdca;
  background: #fffaf9;
}
.line-card[data-status='已完成'] {
  border-color: #abefc6;
}
.line-head {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.blocker-list {
  margin: 0 0 10px;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.blocker {
  background: #fef3f2;
  border: 1px solid #fecdca;
  color: #912018;
  border-radius: 8px;
  padding: 7px 10px;
  font-size: 12.5px;
  line-height: 1.6;
}
.check-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.check-col {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 10px 12px;
  background: #fcfdfc;
  min-width: 0;
}
.check-col h4 {
  margin: 0 0 8px;
  font-size: 13.5px;
}
.check-col dl {
  margin: 0;
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr);
  gap: 6px 10px;
  font-size: 12.5px;
}
.check-col dt {
  color: var(--muted);
}
.check-col dd {
  margin: 0;
  line-height: 1.6;
  word-break: break-word;
}
.ok-text { color: #067647; }
.err-text { color: #b42318; }
.policy-chip {
  display: inline-block;
  margin: 0 6px 4px 0;
  padding: 1px 8px;
  border-radius: 6px;
  background: #f2f4f7;
  border: 1px solid #e4e7ec;
  font-size: 12px;
  color: #344054;
}
.line-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--border);
}
.line-input {
  min-width: 150px;
  flex: 0 1 180px;
}
.line-input.grow {
  flex: 1 1 220px;
}
.line-terminal {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--border);
  font-size: 13px;
}
.line-events {
  margin-top: 8px;
  font-size: 12.5px;
}
.line-events summary {
  cursor: pointer;
  color: var(--muted);
}
.line-events ul {
  margin: 8px 0 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  line-height: 1.6;
}
@media (max-width: 900px) {
  .check-grid { grid-template-columns: 1fr; }
  .check-col dl { grid-template-columns: 84px minmax(0, 1fr); }
}
</style>
