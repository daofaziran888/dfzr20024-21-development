/** 展品调换（逐件清单 / 批量核对单 / 分册办理 / 保险覆盖）接口封装。 */
import { request } from './client'

export type SwapItem = {
  id: number
  exhibition_id: number
  展品代号: string
  展品编号?: string
  展品名称: string
  古籍编号: string
  角色: string
  展位编号?: string
  展位说明?: string
  布展状态: string
  入展时间?: string
  经办人?: string
  保管人?: string
  暂存位置?: string
  接收时间?: string
  实物去向?: string
  原存放位置?: string
  入展事实?: {
    事实类型?: string
    展览主题?: string
    展位编号?: string
    入展时间?: string
    经办人?: string
    备注?: string
  } | null
  撤展交接?: { time?: string; 接收人?: string; 去向?: string; 备注?: string } | null
  history?: Array<{ time: string; event: string; operator?: string; detail?: string }>
  [key: string]: unknown
}

export type InsurancePolicy = {
  insurance_id?: number
  保单编号?: string | number
  保险公司?: string
  保额?: string
  起保日期?: string
  到期日期?: string
  status?: string
  业务类型?: string
  confirmed?: boolean
  effective_at?: boolean
  covers_end?: boolean
}

export type InsuranceCheck = {
  ok: boolean
  reason: string
  policy: InsurancePolicy | null
  policies: InsurancePolicy[]
  as_of: string
  remaining_end: string | null
  remaining_days: number | null
}

export type Blocker = { code: string; level: string; message: string }

export type Coverage = {
  insurance_row_id: number
  保单编号: string
  保险公司: string
  古籍编号: string
  起保日期: string
  到期日期: string
  余下展期天数: number | null
  经办人: string
  confirmed_at: string
}

export type SwapLine = {
  line_uid: string
  line_no: number
  outgoing_item_id: number
  replacement_item_id: number
  outgoing_code: string
  replacement_code: string
  booth: string
  status: string
  blockers: Blocker[]
  outgoing: SwapItem | null
  replacement: SwapItem | null
  outgoing_insurance: InsurancePolicy[]
  insurance_check: InsuranceCheck
  coverage: Coverage | null
  next_actions: string[]
  events: Array<{ time: string; event: string; operator?: string; detail?: string }>
  completed_at?: string
}

export type SwapOrder = {
  id: number
  order_no: string
  exhibition_id: number
  exhibition_title?: string
  status: string
  cancelled: boolean
  申请日期: string
  created_at: string
  curator: string
  remark?: string
  resume_count?: number
  last_resumed_at?: string
  lines: SwapLine[]
  summary: {
    total: number
    done: number
    blocked: number
    waiting_receive: number
    ready_install: number
    cancelled: number
  }
}

export type SwapOrderResult = {
  ok: boolean
  message: string
  order?: SwapOrder
  reused?: boolean
}

export type LineActionResult = {
  ok: boolean
  message: string
  order?: SwapOrder
  line?: SwapLine
}

export type ExhibitItemsPayload = {
  ok: boolean
  exhibition?: { id: number; 展览主题?: string; 结束日期?: string; 策展人?: string } | null
  exhibition_id: number
  items: SwapItem[]
  current_manifest: SwapItem[]
  counts: { total_items: number; on_show: number; replacements: number; installed: number }
}

export type InsuranceChecklistEntry = {
  order_id: number
  order_no: string
  exhibition_id: number
  curator?: string
  申请日期: string
  order_cancelled: boolean
  line_uid: string
  line_no: number
  status: string
  outgoing_code: string
  replacement_code: string
  booth: string
  replacement: SwapItem | null
  insurance_check: InsuranceCheck
  coverage: Coverage | null
  blockers: Blocker[]
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error(`接口返回 ${response.status}，数据未更新`)
  return (await response.json()) as T
}

async function postJson<T>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as T
}

export function getExhibitItems(exhibitionId: number): Promise<ExhibitItemsPayload> {
  return getJson(`/api/exhibit/${exhibitionId}/items`)
}

export function listSwapOrders(exhibitionId?: number): Promise<SwapOrder[]> {
  const query = exhibitionId ? `?exhibition_id=${exhibitionId}` : ''
  return getJson<{ items: SwapOrder[] }>(`/api/exhibit/swap-orders${query}`).then((d) => d.items)
}

export function getSwapOrder(orderRef: number | string): Promise<SwapOrder> {
  return getJson<{ order: SwapOrder }>(`/api/exhibit/swap-orders/${orderRef}`).then((d) => d.order)
}

export function createSwapOrder(
  exhibitionId: number,
  selections: Array<{ outgoing_item_id: number; replacement_item_id: number }>,
  extra: Record<string, unknown> = {},
): Promise<SwapOrderResult> {
  return postJson(`/api/exhibit/${exhibitionId}/swap-orders`, { selections, ...extra })
}

export function resumeSwapOrder(orderId: number): Promise<SwapOrderResult> {
  return postJson(`/api/exhibit/swap-orders/${orderId}/resume`)
}

export function cancelSwapOrder(orderId: number, payload: Record<string, unknown> = {}): Promise<SwapOrderResult> {
  return postJson(`/api/exhibit/swap-orders/${orderId}/cancel`, payload)
}

export function runLineAction(
  orderId: number,
  lineRef: number | string,
  action: string,
  payload: Record<string, unknown> = {},
): Promise<LineActionResult> {
  return postJson(`/api/exhibit/swap-orders/${orderId}/lines/${lineRef}/actions`, {
    action,
    ...payload,
  })
}

export function getInsuranceSwapChecklist(): Promise<InsuranceChecklistEntry[]> {
  return getJson<{ items: InsuranceChecklistEntry[] }>('/api/insurance/swap-checklist').then((d) => d.items)
}

export function coverSwapLine(
  orderRef: number | string,
  lineRef: number | string,
  payload: Record<string, unknown> = {},
): Promise<LineActionResult & { coverage?: Coverage | null }> {
  return postJson('/api/insurance/swap-cover', {
    order_id: orderRef,
    line_id: lineRef,
    ...payload,
  })
}

export type CoverAllResult = {
  ok: boolean
  message: string
  results: Array<{ order_no: string; line_uid: string; replacement_code: string; ok: boolean; message: string }>
  total: number
}

export function coverAllSwapLines(payload: Record<string, unknown> = {}): Promise<CoverAllResult> {
  return postJson('/api/insurance/swap-cover-all', payload)
}
