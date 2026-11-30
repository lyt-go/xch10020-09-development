<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ cellValue(row, column) }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-for="followUp in followUpsFor(row)"
              :key="followUp.action"
              class="link"
              type="button"
              :data-testid="`followup-${row.id}-${followUp.action}`"
              @click="runFollowUp(row, followUp)"
            >
              {{ followUp.label }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <section v-if="receipt" class="receipt" data-testid="receipt">
      <header class="receipt-head">
        <strong>{{ receiptTitle }}</strong>
        <button class="link" type="button" data-testid="receipt-close" @click="receipt = null">关闭回执</button>
      </header>
      <dl class="receipt-grid">
        <template v-for="item in receiptItems" :key="item.label">
          <dt>{{ item.label }}</dt>
          <dd>{{ item.value }}</dd>
        </template>
      </dl>
      <p v-if="receiptMessage" class="receipt-message">{{ receiptMessage }}</p>
      <div v-if="receiptFollowUps.length" class="page-actions">
        <button
          v-for="followUp in receiptFollowUps"
          :key="followUp.action"
          class="btn primary"
          type="button"
          :data-testid="`receipt-followup-${followUp.action}`"
          @click="runReceiptFollowUp(followUp)"
        >
          {{ followUp.label }}
        </button>
      </div>
    </section>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { CoverageReceipt, EntryRow, SupplementReceipt } from '@/data/types'

type FollowUp = { label: string; action: string; source: '继续补传' | '重试请求' }

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const receipt = ref<CoverageReceipt | SupplementReceipt | null>(null)
const receiptMessage = ref('')
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

const RECEIPT_FIELDS: [string, string][] = [
  ['补传回执编号', '补传回执'],
  ['请求号', '请求号'],
  ['回执编号', '测线回执'],
  ['测线编号', '测线'],
  ['状态', '状态'],
  ['可用区间说明', '可用区间'],
  ['待补区段说明', '待补区段'],
  ['未处理区段说明', '已收到待处理'],
  ['缺段说明', '缺段'],
  ['连续覆盖长度', '连续覆盖'],
  ['覆盖率', '覆盖率'],
  ['剖面区间说明', '剖面范围'],
  ['剖面缺段说明', '剖面缺段'],
  ['剖面可用区间说明', '剖面可用区间'],
]

const receiptTitle = computed(() => {
  if (!receipt.value) return ''
  const slot = receipt.value as Partial<SupplementReceipt>
  if (slot.补传回执编号) return `补传回执 ${slot.补传回执编号}`
  const base = receipt.value as CoverageReceipt
  return `${base.回执编号} ${base.测线编号} 测线覆盖回执`
})

const receiptItems = computed(() => {
  if (!receipt.value) return []
  const data = receipt.value as unknown as Record<string, unknown>
  return RECEIPT_FIELDS.flatMap(([key, label]) => {
    const value = data[key]
    if (value === undefined || value === null || value === '') return []
    if (key === '覆盖率' && typeof value === 'number') return [{ label, value: `${value}%` }]
    if (key === '连续覆盖长度' && typeof value === 'number') return [{ label, value: `${value} 米` }]
    return [{ label, value: String(value) }]
  })
})

const receiptFollowUps = computed<FollowUp[]>(() => {
  if (!receipt.value) return []
  const data = receipt.value as unknown as Record<string, unknown>
  const items: FollowUp[] = []
  if (data.重试请求) items.push({ label: '用原请求重试', action: '重试补传', source: '重试请求' })
  if (data.继续补传) items.push({ label: '继续补传缺段', action: '补传区段', source: '继续补传' })
  return items
})

function cellValue(row: EntryRow, column: string): string {
  const value = row[column]
  if (value === undefined || value === null || value === '') return '—'
  if (Array.isArray(value)) return value.map((item) => String(item)).join('、')
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function followUpsFor(row: EntryRow): FollowUp[] {
  if (!meta.followUps?.length) return []
  const data = row as unknown as Record<string, unknown>
  const receiptData = (data.回执 ?? data.补传回执 ?? data.测线覆盖回执) as Record<string, unknown> | undefined
  return meta.followUps.filter((item) => {
    if (item.source === '继续补传') return Boolean(data.缺段 ?? receiptData?.继续补传)
    return Boolean(receiptData?.重试请求)
  })
}

function followUpValues(row: EntryRow, followUp: FollowUp): Record<string, unknown> {
  const data = row as unknown as Record<string, unknown>
  const receiptData = (data.补传回执 ?? data.回执 ?? data.测线覆盖回执) as Record<string, unknown> | undefined
  const payload = receiptData?.[followUp.source] as Record<string, unknown> | undefined
  if (!payload) return {}
  const values: Record<string, unknown> = { ...payload }
  delete values.动作
  return values
}

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    if (result.receipt) {
      receipt.value = result.receipt
      receiptMessage.value = result.message
    }
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const values = await actionValues(action, row)
    const result = await applyAction(meta.key, Number(row.id), action, values)
    if (result.receipt) {
      receipt.value = result.receipt
      receiptMessage.value = result.message
    }
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

/** 补传动作需要区段范围；能登记就先登记，登记被拒时直接在回执里说明原因。 */
async function actionValues(action: string, row: EntryRow): Promise<Record<string, unknown>> {
  if (!action.startsWith('补传')) return {}
  const line = String((row as unknown as Record<string, unknown>).关联测线 ?? row.测线编号 ?? '')
  const answer = window.prompt(
    `输入测线 ${line} 本次补传的区段（如 40 至 60 米）`,
  )
  if (answer === null) throw new Error('已取消补传')
  if (!answer.trim()) throw new Error('补传区段不能为空')
  return {
    测线编号: line,
    补传区段: answer.trim(),
    补传结果: '已收到待处理',
    原始数据: `补传数据 ${answer.trim()}`,
  }
}

async function runFollowUp(row: EntryRow, followUp: FollowUp) {
  errorMessage.value = ''
  try {
    const result = await applyAction(
      meta.key,
      Number(row.id),
      followUp.action,
      followUpValues(row, followUp),
    )
    if (result.receipt) {
      receipt.value = result.receipt
      receiptMessage.value = result.message
    }
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function runReceiptFollowUp(followUp: FollowUp) {
  if (!receipt.value) return
  errorMessage.value = ''
  const data = receipt.value as unknown as Record<string, unknown>
  const payload = { ...(data[followUp.source] as Record<string, unknown> | undefined) } as Record<string, unknown>
  delete payload.动作
  const line = String(payload.测线编号 ?? (receipt.value as CoverageReceipt).测线编号 ?? '')
  const target = rows.value.find((row) => {
    const rowLine = String((row as unknown as Record<string, unknown>).关联测线 ?? row.测线编号 ?? '')
    return rowLine === line
  })
  if (!target) {
    errorMessage.value = `未找到测线 ${line} 的物探记录，无法继续补传`
    return
  }
  try {
    const result = await applyAction(meta.key, Number(target.id), followUp.action, payload)
    if (result.receipt) receipt.value = result.receipt
    receiptMessage.value = result.message
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
