import React, { useState } from 'react'
import { correctDocumentFields, getErrorMessage } from '../api/client'

export default function DocumentCorrectionPanel({ sessionId, result, onUpdated }) {
  const isInvoice = result?.document_type === 'invoice'
  const sd = result?.structured_data || {}
  const orig = result?.original_extracted || {}
  const auditTrail = Array.isArray(result?.audit_trail) ? result.audit_trail : []

  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [form, setForm] = useState({})
  const [reason, setReason] = useState('')

  function openEditor() {
    const party = isInvoice ? sd.vendor || {} : sd.supplier || {}
    const dateKey = isInvoice ? 'invoice_date' : 'po_date'
    setForm({
      doc_number: (isInvoice ? sd.invoice_number : sd.po_number) || '',
      party_name: party.name || '',
      gstin: party.tax_id || (sd.tax_identifiers && sd.tax_identifiers[0]) || '',
      date_iso: (sd[dateKey] && sd[dateKey].iso) || '',
      tax_mode: sd.tax_mode || 'unknown',
      subtotal: sd.subtotal || '',
      tax_total: sd.tax_total || '',
      grand_total: (isInvoice ? sd.grand_total : sd.total_amount) || '',
    })
    setReason('')
    setError('')
    setEditing(true)
  }

  async function handleSave(e) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const updates = {
        [isInvoice ? 'invoice_number' : 'po_number']: form.doc_number || null,
        [isInvoice ? 'vendor_name' : 'supplier_name']: form.party_name || null,
        gstin: form.gstin || null,
        [isInvoice ? 'invoice_date_iso' : 'po_date_iso']: form.date_iso || null,
        tax_mode: form.tax_mode,
        subtotal: form.subtotal === '' ? null : form.subtotal,
        tax_total: form.tax_total === '' ? null : form.tax_total,
        [isInvoice ? 'grand_total' : 'total_amount']: form.grand_total === '' ? null : form.grand_total,
      }
      const updated = await correctDocumentFields(sessionId, result?.version || 1, updates, reason)
      setEditing(false)
      if (onUpdated) onUpdated(updated)
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const origParty = (isInvoice ? orig.vendor?.name : orig.supplier?.name) || '—'
  const origDocNo = (isInvoice ? orig.invoice_number : orig.po_number) || '—'
  const origTotal = (isInvoice ? orig.grand_total : orig.total_amount) || '—'

  return (
    <section className="bg-white rounded-2xl border border-gray-200 p-5 shadow-sm space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-base font-bold text-gray-900">Manual Review & Field Corrections</h3>
          <p className="text-xs text-gray-500">
            Version {result?.version || 1} · Original extracted values preserved · Audit chain{' '}
            {result?.audit_integrity_ok !== false ? 'Verified' : 'Tamper Alert'}
          </p>
        </div>
        {!editing && (
          <button
            type="button"
            onClick={openEditor}
            className="px-3 py-1.5 rounded-xl text-xs sm:text-sm font-medium bg-slate-900 text-white hover:bg-slate-800 transition-colors"
          >
            Edit Extracted Fields
          </button>
        )}
      </div>

      {/* Original vs Current Comparison */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs bg-gray-50 border border-gray-200 rounded-xl p-3">
        <div>
          <span className="text-gray-500 block">Original Doc #</span>
          <span className="font-mono font-semibold text-gray-800">{origDocNo}</span>
        </div>
        <div>
          <span className="text-gray-500 block">Original Counterparty</span>
          <span className="font-semibold text-gray-800">{origParty}</span>
        </div>
        <div>
          <span className="text-gray-500 block">Original Total</span>
          <span className="font-mono font-semibold text-gray-800">{origTotal}</span>
        </div>
      </div>

      {editing && (
        <form onSubmit={handleSave} className="space-y-4 border-t border-gray-200 pt-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            <label className="text-xs space-y-1">
              <span className="font-medium text-gray-700">{isInvoice ? 'Invoice #' : 'PO #'}</span>
              <input
                type="text"
                value={form.doc_number}
                onChange={(e) => setForm({ ...form, doc_number: e.target.value })}
                className="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-sm"
              />
            </label>
            <label className="text-xs space-y-1">
              <span className="font-medium text-gray-700">{isInvoice ? 'Vendor' : 'Supplier'}</span>
              <input
                type="text"
                value={form.party_name}
                onChange={(e) => setForm({ ...form, party_name: e.target.value })}
                className="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-sm"
              />
            </label>
            <label className="text-xs space-y-1">
              <span className="font-medium text-gray-700">GSTIN / Tax ID</span>
              <input
                type="text"
                value={form.gstin}
                onChange={(e) => setForm({ ...form, gstin: e.target.value })}
                className="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-sm font-mono"
              />
            </label>
            <label className="text-xs space-y-1">
              <span className="font-medium text-gray-700">Confirmed Date (YYYY-MM-DD)</span>
              <input
                type="text"
                placeholder="2026-05-04"
                value={form.date_iso}
                onChange={(e) => setForm({ ...form, date_iso: e.target.value })}
                className="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-sm font-mono"
              />
            </label>
            <label className="text-xs space-y-1">
              <span className="font-medium text-gray-700">Tax Mode</span>
              <select
                value={form.tax_mode}
                onChange={(e) => setForm({ ...form, tax_mode: e.target.value })}
                className="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-sm"
              >
                <option value="exclusive">Exclusive</option>
                <option value="inclusive">Inclusive</option>
                <option value="unknown">Unknown</option>
              </select>
            </label>
            <label className="text-xs space-y-1">
              <span className="font-medium text-gray-700">Subtotal</span>
              <input
                type="text"
                value={form.subtotal}
                onChange={(e) => setForm({ ...form, subtotal: e.target.value })}
                className="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-sm font-mono"
              />
            </label>
            <label className="text-xs space-y-1">
              <span className="font-medium text-gray-700">Tax Total</span>
              <input
                type="text"
                value={form.tax_total}
                onChange={(e) => setForm({ ...form, tax_total: e.target.value })}
                className="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-sm font-mono"
              />
            </label>
            <label className="text-xs space-y-1">
              <span className="font-medium text-gray-700">Grand Total</span>
              <input
                type="text"
                value={form.grand_total}
                onChange={(e) => setForm({ ...form, grand_total: e.target.value })}
                className="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-sm font-mono"
              />
            </label>
          </div>
          <label className="block text-xs space-y-1">
            <span className="font-medium text-gray-700">Correction Reason</span>
            <input
              type="text"
              placeholder="e.g. Confirmed DD/MM date format or corrected OCR digit"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              className="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-sm"
            />
          </label>
          {error && <p className="text-xs text-red-600 font-medium">{error}</p>}
          <div className="flex gap-2">
            <button
              type="submit"
              disabled={busy}
              className="px-4 py-1.5 rounded-xl text-xs sm:text-sm font-semibold bg-emerald-600 text-white hover:bg-emerald-700 disabled:opacity-50"
            >
              {busy ? 'Saving…' : 'Save Corrections'}
            </button>
            <button
              type="button"
              onClick={() => setEditing(false)}
              className="px-4 py-1.5 rounded-xl text-xs sm:text-sm font-medium border border-gray-300 text-gray-700 hover:bg-gray-50"
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      {/* Correction & Audit History */}
      {auditTrail.length > 0 && (
        <div className="border-t border-gray-200 pt-3 space-y-1.5">
          <p className="text-xs font-semibold text-gray-700">Audit & Correction History</p>
          <div className="max-h-36 overflow-y-auto space-y-1 text-xs text-gray-600">
            {auditTrail.map((a) => (
              <div key={a.seq} className="flex flex-wrap justify-between gap-2 bg-gray-50 rounded-lg px-2.5 py-1">
                <span>
                  #{a.seq} · <strong>{a.event}</strong> ({a.actor_role})
                </span>
                <span className="font-mono text-gray-400">{String(a.timestamp || '').slice(0, 19)}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  )
}
