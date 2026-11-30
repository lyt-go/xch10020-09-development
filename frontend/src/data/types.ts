/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: unknown
}

export type CoverageRange = [number, number]

/** 测线覆盖回执：可用区间、缺段和未处理区段都来自实际处理结果。 */
export type CoverageReceipt = {
  回执编号: string
  测线编号: string
  测线长度: number | null
  可用区间: CoverageRange[]
  可用区间说明: string
  待补区段: CoverageRange[]
  待补区段说明: string
  未处理区段: CoverageRange[]
  未处理区段说明: string
  缺段: CoverageRange[]
  缺段说明: string
  连续覆盖长度: number
  覆盖率: number | null
  状态: string
  可继续补传: boolean
  剖面区间说明?: string
  剖面可用区间说明?: string
  剖面缺段说明?: string
  剖面可用?: boolean
  继续补传?: Record<string, unknown>
  重试请求?: Record<string, unknown>
}

/** 补传回执：一次补传请求的受理结果和后续可继续办理的入口。 */
export type SupplementReceipt = CoverageReceipt & {
  补传回执编号: string
  请求号: string
  补传区段: CoverageRange[]
  补传区段说明: string
  已收到: boolean
  已处理: boolean
  可继续重试: boolean
  处理结果?: string
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
  /** 一行数据之上可以继续办理的动作，参数由回执里的“继续补传/重试请求”给出。 */
  followUps?: { label: string; action: string; source: '继续补传' | '重试请求' }[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
  receipt?: CoverageReceipt | SupplementReceipt | null
  missing?: CoverageRange[]
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
