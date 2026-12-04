import React from 'react'
import DocumentCorrectionPanel from './DocumentCorrectionPanel'

export default function InvoiceResultsPanel({ sessionId, result, onUpdated }) {
  const sd = result?.structured_data || {}
  const val = result?.validation || {}
  const dup = result?.duplicate_check || {}
  const findings = Array.isArray(val.findings) ? val.findings : []
  const lineItems = Array.isArray(sd.line_items) ? sd.line_items : []

  return (
    <div className="space-y-6">
      {dup.is_duplicate && (
        <div className="bg-red-50 border border-red-200 rounded-2xl p-4 text-sm text-red-900">
          <strong>Duplicate Invoice Alert:</strong> Vendor &amp; invoice number match prior session{' '}
          <span className="font-mono">{dup.prior_session_id}</span>.
        </div>
      )}

      {/* Structured Invoice KPIs */}
      <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white rounded-2xl border border-gray-200 p-4 shadow-sm">
          <p className="text-xs uppercase text-gray-500 font-medium">Invoice Number</p>
          <p className="mt-1 text-lg font-bold text-gray-900 font-mono">{sd.invoice_number || 'Missing'}</p>
          <p className="text-xs text-gray-500 mt-1">
            Date: {sd.invoice_date?.iso || sd.invoice_date?.raw || 'N/A'}
            {sd.invoice_date?.ambiguous && !sd.invoice_date?.iso ? ' (Ambiguous)' : ''}
          </p>
        </div>
        <div className="bg-white rounded-2xl border border-gray-200 p-4 shadow-sm">
          <p className="text-xs uppercase text-gray-500 font-medium">Vendor / Tax ID</p>
          <p className="mt-1 text-lg font-bold text-gray-900 truncate">{sd.vendor?.name || 'Missing'}</p>
          <p className="text-xs text-gray-500 font-mono mt-1">{sd.vendor?.tax_id || sd.tax_identifiers?.[0] || 'No Tax ID'}</p>
        </div>
        <div className="bg-white rounded-2xl border border-gray-200 p-4 shadow-sm">
          <p className="text-xs uppercase text-gray-500 font-medium">Tax &amp; Subtotal</p>
          <p className="mt-1 text-lg font-bold text-gray-900 font-mono">
            {sd.currency ? `${sd.currency} ` : ''}{sd.tax_total ?? 'Missing'}
          </p>
          <p className="text-xs text-gray-500 mt-1">
            Mode: {sd.tax_mode || 'unknown'} · Subtotal: {sd.subtotal ?? 'N/A'}
          </p>
        </div>
        <div className="bg-white rounded-2xl border border-gray-200 p-4 shadow-sm">
          <p className="text-xs uppercase text-gray-500 font-medium">Grand Total</p>
          <p className="mt-1 text-lg font-bold text-gray-900 font-mono">
            {sd.currency ? `${sd.currency} ` : ''}{sd.grand_total ?? 'Missing'}
          </p>
          <p className={`text-xs mt-1 font-medium ${val.math_verified ? 'text-emerald-600' : 'text-red-600'}`}>
            {val.math_verified ? 'Math Verified' : `${val.error_count || 0} Math Error(s)`}
          </p>
        </div>
      </section>

      {/* Validation Findings */}
      {findings.length > 0 && (
        <section className="bg-white rounded-2xl border border-gray-200 p-5 shadow-sm space-y-2">
          <h3 className="text-sm font-bold text-gray-900">Validation &amp; Compliance Findings</h3>
          <ul className="space-y-1.5 text-xs sm:text-sm">
            {findings.map((f, i) => (
              <li
                key={i}
                className={`px-3 py-2 rounded-xl border ${
                  f.severity === 'error'
                    ? 'bg-red-50 border-red-200 text-red-900'
                    : 'bg-amber-50 border-amber-200 text-amber-900'
                }`}
              >
                <span className="font-mono font-semibold mr-2">[{f.code}]</span>
                {f.message}
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* Line Items Table */}
      <section className="bg-white rounded-2xl border border-gray-200 p-5 shadow-sm space-y-3">
        <h3 className="text-base font-bold text-gray-900">Extracted Line Items ({lineItems.length})</h3>
        {lineItems.length === 0 ? (
          <p className="text-xs text-gray-500">No structured line items extracted.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-xs sm:text-sm text-left border-collapse">
              <thead>
                <tr className="border-b border-gray-200 text-gray-500">
                  <th className="py-2 pr-3">#</th>
                  <th className="py-2 pr-3">SKU</th>
                  <th className="py-2 pr-3">Description</th>
                  <th className="py-2 pr-3">Qty</th>
                  <th className="py-2 pr-3">UOM</th>
                  <th className="py-2 pr-3">Unit Price</th>
                  <th className="py-2 pr-3">Tax</th>
                  <th className="py-2 pr-3">Total</th>
                </tr>
              </thead>
              <tbody>
                {lineItems.map((li, idx) => (
                  <tr key={idx} className="border-b border-gray-100">
                    <td className="py-2 pr-3">{li.line_no ?? idx + 1}</td>
                    <td className="py-2 pr-3 font-mono">{li.sku || '—'}</td>
                    <td className="py-2 pr-3">{li.description}</td>
                    <td className="py-2 pr-3 font-mono">{li.quantity ?? '—'}</td>
                    <td className="py-2 pr-3">{li.unit || '—'}</td>
                    <td className="py-2 pr-3 font-mono">{li.unit_price ?? '—'}</td>
                    <td className="py-2 pr-3 font-mono">{li.tax_amount ?? '—'}</td>
                    <td className="py-2 pr-3 font-mono font-semibold">{li.line_total ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <DocumentCorrectionPanel sessionId={sessionId} result={result} onUpdated={onUpdated} />
    </div>
  )
}
