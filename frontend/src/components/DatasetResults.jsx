import { useState, useMemo } from 'react'
import UniversalChartRenderer from './UniversalChartRenderer'
import {
  askQuestion,
  cleanData,
  undoCleaning,
  selectAnalysisSheet,
  getDownloadCleanedUrl,
  getErrorMessage,
} from '../api/client'

function humanize(key) {
  return key.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
}

function fmtValue(v) {
  if (typeof v === 'number') return v.toLocaleString('en-IN', { maximumFractionDigits: 2 })
  if (v === null || v === undefined || v === '') return '—'
  return String(v)
}

function Card({ title, subtitle, action, children }) {
  return (
    <section className="bg-white rounded-2xl border border-gray-200 shadow-sm p-6">
      {(title || action) && (
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 mb-4">
          <div>
            {title && <h2 className="text-base font-semibold text-gray-900">{title}</h2>}
            {subtitle && <p className="text-xs text-gray-500 mt-0.5">{subtitle}</p>}
          </div>
          {action}
        </div>
      )}
      {children}
    </section>
  )
}

function ChartCard({ chart, onSelectFilter }) {
  if (!chart.data?.length) return null
  return (
    <Card
      title={chart.title}
      subtitle={`Visual: ${humanize(chart.type || 'bar')}`}
    >
      <UniversalChartRenderer chart={chart} onSelectFilter={onSelectFilter} />
    </Card>
  )
}

function DataTable({ columns, rows }) {
  if (!rows?.length) {
    return <p className="text-sm text-gray-500 py-4 text-center">No rows available.</p>
  }
  return (
    <div className="overflow-x-auto max-h-[28rem] border border-gray-100 rounded-lg">
      <table className="min-w-full text-sm">
        <thead className="bg-gray-50 sticky top-0">
          <tr>
            {columns.map((c) => (
              <th key={c} className="px-3 py-2 text-left font-medium text-gray-600 whitespace-nowrap">{c}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-gray-100">
          {rows.map((row, i) => (
            <tr key={i} className="hover:bg-gray-50">
              {row.map((cell, j) => (
                <td key={j} className="px-3 py-2 text-gray-700 whitespace-nowrap max-w-xs truncate">{fmtValue(cell)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function WorkbookSheetSelector({ sessionId, activeSheet, sheetSummaries, onRefresh }) {
  const [switching, setSwitching] = useState(false)
  const [sheetError, setSheetError] = useState(null)

  if (!sheetSummaries?.length) return null

  async function handleSelect(name) {
    if (name === activeSheet || switching) return
    setSwitching(true)
    setSheetError(null)
    try {
      await selectAnalysisSheet(sessionId, name)
      if (onRefresh) onRefresh()
    } catch (err) {
      setSheetError(getErrorMessage(err))
    } finally {
      setSwitching(false)
    }
  }

  return (
    <Card
      title="Workbook Worksheets"
      subtitle={`Active sheet: ${activeSheet || sheetSummaries[0]?.name} · Isolated per-sheet analysis`}
    >
      <div className="flex flex-wrap gap-2">
        {sheetSummaries.map((s) => {
          const isActive = s.name === activeSheet
          const isEmpty = s.row_count === 0
          return (
            <button
              key={s.name}
              type="button"
              disabled={switching || isEmpty}
              onClick={() => handleSelect(s.name)}
              className={`px-3.5 py-2 rounded-xl text-xs font-medium border transition-colors flex items-center gap-2 ${
                isActive
                  ? 'bg-emerald-600 text-white border-emerald-600 shadow-xs'
                  : isEmpty
                  ? 'bg-gray-50 text-gray-400 border-gray-200 cursor-not-allowed'
                  : 'bg-white text-gray-700 border-gray-200 hover:border-emerald-400 hover:bg-emerald-50'
              }`}
            >
              <span>{s.name}</span>
              <span className={`px-1.5 py-0.5 rounded text-[10px] ${isActive ? 'bg-emerald-700 text-emerald-100' : 'bg-gray-100 text-gray-500'}`}>
                {s.row_count} rows · {s.column_count} cols
              </span>
            </button>
          )
        })}
      </div>
      {switching && <p className="text-xs text-emerald-700 mt-2">Switching worksheet and recomputing analytics…</p>}
      {sheetError && <p className="text-xs text-red-600 mt-2">{sheetError}</p>}
    </Card>
  )
}

function ReorderAlertsCard({ alerts }) {
  if (!alerts?.length) return null
  return (
    <Card
      title={`Inventory Reorder Alerts (${alerts.length})`}
      subtitle="Items currently below their configured reorder threshold"
    >
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        {alerts.map((a, idx) => {
          const isCritical = a.severity === 'critical'
          return (
            <div
              key={idx}
              className={`rounded-xl border p-3.5 flex items-center justify-between gap-3 ${
                isCritical
                  ? 'bg-red-50 border-red-200 text-red-900'
                  : 'bg-amber-50 border-amber-200 text-amber-900'
              }`}
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded-full ${
                    isCritical ? 'bg-red-600 text-white' : 'bg-amber-500 text-white'
                  }`}>
                    {a.severity}
                  </span>
                  <p className="font-semibold text-sm truncate">{a.product}</p>
                </div>
                <p className="text-xs opacity-80 mt-1">
                  Stock: <strong>{a.current_stock}</strong> · Reorder Level: <strong>{a.reorder_level}</strong>
                  {a.warehouse ? ` · Warehouse: ${a.warehouse}` : ''}
                  {a.bin ? ` · Bin: ${a.bin}` : ''}
                </p>
              </div>
            </div>
          )
        })}
      </div>
    </Card>
  )
}

function AiQaPanel({ sessionId, columns }) {
  const [question, setQuestion] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [qaResult, setQaResult] = useState(null)

  const sampleCol = columns?.find((c) => /rev|sal|qty|stock|amount|profit|price/i.test(c)) || columns?.[0]
  const suggestions = [
    sampleCol ? `What is the total ${sampleCol}?` : 'How many rows are in the dataset?',
    'How many rows are in the dataset?',
    'What columns are in this dataset?',
  ]

  async function submitQuestion(qText) {
    const q = (qText ?? question).trim()
    if (!q) {
      setError('Please enter a question about your dataset.')
      return
    }
    setLoading(true)
    setError(null)
    try {
      const res = await askQuestion(sessionId, q)
      setQaResult(res)
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <Card
      title="Ask AI About Your Data"
      subtitle="Natural-language Q&A backed by deterministic calculations and AI summary analysis"
    >
      <form
        onSubmit={(e) => {
          e.preventDefault()
          submitQuestion()
        }}
        className="flex flex-col sm:flex-row gap-2.5"
      >
        <input
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask a question (e.g., What is the total revenue?)"
          className="flex-1 px-3.5 py-2 text-sm border border-gray-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-emerald-500"
        />
        <button
          type="submit"
          disabled={loading}
          className="px-5 py-2 bg-emerald-600 text-white text-sm font-medium rounded-xl hover:bg-emerald-700 disabled:opacity-50 transition-colors"
        >
          {loading ? 'Analyzing…' : 'Ask Question'}
        </button>
      </form>

      <div className="flex flex-wrap gap-2 mt-2.5">
        {suggestions.map((s) => (
          <button
            key={s}
            type="button"
            onClick={() => {
              setQuestion(s)
              submitQuestion(s)
            }}
            className="text-xs px-2.5 py-1 bg-gray-100 hover:bg-gray-200 text-gray-700 rounded-lg transition-colors"
          >
            {s}
          </button>
        ))}
      </div>

      {error && (
        <p className="mt-3 text-xs text-red-600 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{error}</p>
      )}

      {qaResult && (
        <div className="mt-4 bg-slate-50 border border-slate-200 rounded-xl p-4 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">Answer</span>
            <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800">
              {qaResult.evidence?.source === 'ai' ? 'AI Generated' : 'Verified Calculation'}
            </span>
          </div>
          <p className="text-sm text-slate-900 font-medium">{qaResult.answer}</p>
          {qaResult.evidence && (
            <p className="text-xs text-slate-500 font-mono break-all">
              Evidence: {JSON.stringify(qaResult.evidence)}
            </p>
          )}
        </div>
      )}
    </Card>
  )
}

function DataCleaningPanel({ sessionId, columns, quality, canUndo, onRefresh }) {
  const [action, setAction] = useState('remove_duplicates')
  const [column, setColumn] = useState(columns?.[0] || '')
  const [strategy, setStrategy] = useState('drop')
  const [fillValue, setFillValue] = useState('')
  const [preview, setPreview] = useState(null)
  const [confirmApply, setConfirmApply] = useState(false)
  const [loading, setLoading] = useState(false)
  const [statusMsg, setStatusMsg] = useState(null)
  const [error, setError] = useState(null)

  function buildOperations() {
    if (action === 'remove_duplicates') return [{ action: 'remove_duplicates' }]
    const targetCol = column || columns?.[0] || ''
    if (action === 'fill_missing') {
      return [{ action: 'fill_missing', column: targetCol, strategy, value: fillValue }]
    }
    if (action === 'standardize_dates') {
      return [{ action: 'standardize_dates', column: targetCol, target_format: '%Y-%m-%d' }]
    }
    if (action === 'remove_outliers') {
      return [{ action: 'remove_outliers', column: targetCol, method: 'iqr' }]
    }
    return []
  }

  async function handlePreview() {
    setLoading(true)
    setError(null)
    setStatusMsg(null)
    setConfirmApply(false)
    try {
      const res = await cleanData(sessionId, buildOperations(), false)
      setPreview(res)
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  async function handleApply() {
    setLoading(true)
    setError(null)
    try {
      const res = await cleanData(sessionId, buildOperations(), true)
      setPreview(null)
      setConfirmApply(false)
      setStatusMsg(`Cleaning applied: ${res.original_rows} → ${res.cleaned_rows} rows (Quality Score: ${res.quality_score}/100).`)
      if (onRefresh) onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  async function handleUndo() {
    setLoading(true)
    setError(null)
    setStatusMsg(null)
    try {
      const res = await undoCleaning(sessionId)
      setPreview(null)
      setConfirmApply(false)
      setStatusMsg(`Original dataset restored (${res.row_count} rows, Quality Score: ${res.quality_score}/100).`)
      if (onRefresh) onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  const needsColumn = action !== 'remove_duplicates'

  return (
    <Card
      title="Data Cleaning Studio"
      subtitle={`Current Quality Score: ${quality?.quality_score ?? '—'}/100 · Preview changes before modifying session data`}
      action={
        canUndo ? (
          <button
            type="button"
            disabled={loading}
            onClick={handleUndo}
            className="text-xs px-3 py-1.5 border border-amber-300 bg-amber-50 text-amber-800 rounded-lg hover:bg-amber-100 font-medium"
          >
            Undo Last Cleaning
          </button>
        ) : null
      }
    >
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <div>
          <label className="block text-xs font-medium text-gray-600 mb-1">Cleaning Operation</label>
          <select
            value={action}
            onChange={(e) => {
              setAction(e.target.value)
              setPreview(null)
              setConfirmApply(false)
            }}
            className="w-full px-3 py-2 text-sm border border-gray-300 rounded-xl bg-white"
          >
            <option value="remove_duplicates">Remove Duplicate Rows</option>
            <option value="fill_missing">Handle Missing Values</option>
            <option value="standardize_dates">Standardize Dates (YYYY-MM-DD)</option>
            <option value="remove_outliers">Remove Statistical Outliers (IQR)</option>
          </select>
        </div>

        {needsColumn && (
          <div>
            <label className="block text-xs font-medium text-gray-600 mb-1">Target Column</label>
            <select
              value={column || columns?.[0] || ''}
              onChange={(e) => {
                setColumn(e.target.value)
                setPreview(null)
                setConfirmApply(false)
              }}
              className="w-full px-3 py-2 text-sm border border-gray-300 rounded-xl bg-white"
            >
              {(columns || []).map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
          </div>
        )}

        {action === 'fill_missing' && (
          <div>
            <label className="block text-xs font-medium text-gray-600 mb-1">Strategy</label>
            <div className="flex gap-2">
              <select
                value={strategy}
                onChange={(e) => setStrategy(e.target.value)}
                className="flex-1 px-3 py-2 text-sm border border-gray-300 rounded-xl bg-white"
              >
                <option value="drop">Drop Rows</option>
                <option value="mean">Mean (Numeric)</option>
                <option value="median">Median (Numeric)</option>
                <option value="mode">Most Frequent</option>
                <option value="value">Custom Value</option>
              </select>
              {strategy === 'value' && (
                <input
                  type="text"
                  value={fillValue}
                  onChange={(e) => setFillValue(e.target.value)}
                  placeholder="Value"
                  className="w-24 px-2.5 py-2 text-sm border border-gray-300 rounded-xl"
                />
              )}
            </div>
          </div>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-3 mt-4">
        <button
          type="button"
          disabled={loading}
          onClick={handlePreview}
          className="px-4 py-2 bg-slate-800 text-white text-sm font-medium rounded-xl hover:bg-slate-900 disabled:opacity-50"
        >
          {loading ? 'Processing…' : 'Preview Cleaning'}
        </button>

        {preview && !confirmApply && (
          <button
            type="button"
            disabled={loading}
            onClick={() => setConfirmApply(true)}
            className="px-4 py-2 bg-emerald-600 text-white text-sm font-medium rounded-xl hover:bg-emerald-700"
          >
            Apply Cleaning…
          </button>
        )}

        {preview && confirmApply && (
          <div className="flex items-center gap-2 bg-amber-50 border border-amber-300 rounded-xl px-3 py-1.5">
            <span className="text-xs text-amber-900 font-medium">
              Confirm applying changes ({preview.original_rows} → {preview.cleaned_rows} rows)?
            </span>
            <button
              type="button"
              disabled={loading}
              onClick={handleApply}
              className="px-3 py-1 bg-emerald-600 text-white text-xs font-semibold rounded-lg hover:bg-emerald-700"
            >
              Confirm Apply
            </button>
            <button
              type="button"
              onClick={() => setConfirmApply(false)}
              className="px-2.5 py-1 bg-white border border-gray-300 text-gray-700 text-xs rounded-lg"
            >
              Cancel
            </button>
          </div>
        )}
      </div>

      {error && <p className="mt-3 text-xs text-red-600 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{error}</p>}
      {statusMsg && <p className="mt-3 text-xs text-emerald-800 bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-2">{statusMsg}</p>}

      {preview && (
        <div className="mt-4 space-y-3 border-t border-gray-100 pt-4">
          <div className="flex flex-wrap gap-4 text-xs text-gray-600">
            <span>Original Rows: <strong>{preview.original_rows}</strong></span>
            <span>After Cleaning: <strong>{preview.cleaned_rows}</strong></span>
            <span>Summary: <strong>{JSON.stringify(preview.changes)}</strong></span>
          </div>
          {preview.preview_data?.length > 0 && (
            <DataTable
              columns={Object.keys(preview.preview_data[0])}
              rows={preview.preview_data.map((r) => Object.keys(preview.preview_data[0]).map((c) => r[c]))}
            />
          )}
        </div>
      )}
    </Card>
  )
}

export default function DatasetResults({ result, sessionId, onNew, onRefresh }) {
  const analysis = result.business_analysis ?? {}
  const quality = result.data_quality ?? {}
  const kpis = Object.entries(analysis.kpis ?? {})
  const insights = analysis.insights ?? []
  const alerts = analysis.alerts ?? []
  const charts = analysis.charts ?? []
  const tables = analysis.tables ?? []
  const issues = quality.issues ?? []
  const columns = useMemo(() => result.columns ?? [], [result.columns])
  const preview = useMemo(() => result.preview_data ?? [], [result.preview_data])

  const [searchFilter, setSearchFilter] = useState('')
  const [selectedSlice, setSelectedSlice] = useState('')

  const activeQuery = (selectedSlice || searchFilter).trim().toLowerCase()
  const filteredPreview = useMemo(() => {
    if (!activeQuery) return preview
    return preview.filter((row) =>
      columns.some((col) => String(row[col] ?? '').toLowerCase().includes(activeQuery))
    )
  }, [preview, columns, activeQuery])

  return (
    <div className="min-h-screen bg-gray-50 overflow-x-hidden">
      <header className="bg-white border-b border-gray-200 sticky top-0 z-10">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-3 flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex items-center gap-2.5 min-w-0 max-w-full">
            <span className="text-base sm:text-xl font-bold text-gray-900 truncate">📊 AI Data Analysis Platform</span>
            {result.filename && (
              <span className="hidden sm:inline text-xs text-gray-400 bg-gray-100 px-2.5 py-1 rounded-full truncate">
                {result.filename} · {humanize(result.dataset_type ?? 'general')} dataset
                {result.active_sheet ? ` · ${result.active_sheet}` : ''}
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2 max-w-full">
            <a
              href={getDownloadCleanedUrl(sessionId, 'xlsx')}
              className="text-xs sm:text-sm px-3 sm:px-4 py-1.5 sm:py-2 bg-blue-600 text-white rounded-xl hover:bg-blue-700 transition-colors font-medium whitespace-nowrap"
            >
              Download Excel (.xlsx)
            </a>
            <a
              href={getDownloadCleanedUrl(sessionId, 'csv')}
              className="text-xs sm:text-sm px-3 sm:px-4 py-1.5 sm:py-2 bg-green-600 text-white rounded-xl hover:bg-green-700 transition-colors font-medium whitespace-nowrap"
            >
              Download CSV
            </a>
            <button
              onClick={onNew}
              className="text-xs sm:text-sm px-3 sm:px-4 py-1.5 sm:py-2 border border-gray-300 rounded-xl text-gray-600 hover:bg-gray-50 transition-colors font-medium whitespace-nowrap"
            >
              New Analysis
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-4 sm:px-6 py-8 space-y-6">
        <WorkbookSheetSelector
          sessionId={sessionId}
          activeSheet={result.active_sheet}
          sheetSummaries={result.sheet_summaries}
          onRefresh={onRefresh}
        />

        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          <div className="bg-white rounded-2xl border border-gray-200 shadow-sm p-5">
            <p className="text-xs text-gray-500">Data Quality Score</p>
            <p className="text-2xl font-bold text-gray-900 mt-1">{quality.quality_score ?? '—'}/100</p>
          </div>
          {kpis.map(([k, v]) => (
            <div key={k} className="bg-white rounded-2xl border border-gray-200 shadow-sm p-5">
              <p className="text-xs text-gray-500">{humanize(k)}</p>
              <p className="text-2xl font-bold text-gray-900 mt-1">{fmtValue(v)}</p>
            </div>
          ))}
        </div>

        <ReorderAlertsCard alerts={alerts} />

        {insights.length > 0 && (
          <Card title="Insights">
            <ul className="space-y-2 text-sm text-gray-700 list-disc pl-5">
              {insights.map((ins, i) => <li key={i}>{ins}</li>)}
            </ul>
          </Card>
        )}

        {charts.length > 0 && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 bg-white rounded-2xl border border-gray-200 px-4 py-3 shadow-xs">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-xs font-semibold text-gray-600">Interactive Filter:</span>
                <input
                  type="text"
                  value={searchFilter}
                  onChange={(e) => {
                    setSelectedSlice('')
                    setSearchFilter(e.target.value)
                  }}
                  placeholder="Filter rows or click any chart bar/slice…"
                  className="px-3 py-1.5 text-xs border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500 w-full sm:w-64"
                />
                {activeQuery && (
                  <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 font-medium">
                    Filter: {selectedSlice || searchFilter} ({filteredPreview.length} rows)
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedSlice('')
                        setSearchFilter('')
                      }}
                      className="text-emerald-700 hover:text-red-600 font-bold"
                    >
                      ×
                    </button>
                  </span>
                )}
              </div>
              <span className="text-xs text-gray-400">{charts.length} visualizations</span>
            </div>
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
              {charts.map((c, i) => (
                <ChartCard
                  key={i}
                  chart={c}
                  onSelectFilter={(val) => {
                    setSearchFilter('')
                    setSelectedSlice((prev) => (prev === val ? '' : val))
                  }}
                />
              ))}
            </div>
          </div>
        )}

        {tables.map((t, i) => (
          <Card key={i} title={t.title}>
            <DataTable columns={t.columns} rows={t.rows} />
          </Card>
        ))}

        <AiQaPanel key={`qa-${result.active_sheet || 'default'}`} sessionId={sessionId} columns={columns} />

        <DataCleaningPanel
          key={`clean-${result.active_sheet || 'default'}`}
          sessionId={sessionId}
          columns={columns}
          quality={quality}
          canUndo={Boolean(result.can_undo)}
          onRefresh={onRefresh}
        />

        {issues.length > 0 && (
          <Card title="Data Quality Issues">
            <ul className="space-y-2 text-sm">
              {issues.map((iss, i) => (
                <li key={i} className={iss.type === 'error' ? 'text-red-600' : iss.severity === 'warning' ? 'text-yellow-700' : 'text-gray-600'}>
                  {iss.message}
                </li>
              ))}
            </ul>
          </Card>
        )}

        {preview.length > 0 && (
          <Card title={`Data Preview (${filteredPreview.length} of ${result.row_count} rows${activeQuery ? ' · filtered' : ''})`}>
            <DataTable columns={columns} rows={filteredPreview.map((r) => columns.map((c) => r[c]))} />
          </Card>
        )}

        <p className="text-center text-xs text-gray-400 pb-4">
          🔒 Data processed in memory only · Session expires after 60 min
        </p>
      </main>
    </div>
  )
}
