import React, { useState } from 'react'
import { analyzeDocument, getErrorMessage, getMatchExportUrl, matchDocuments } from '../api/client'

export default function TwoWayMatchPanel({ sessionId, docType }) {
  const isInvoice = docType === 'invoice'
  const [counterpartId, setCounterpartId] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [matchResult, setMatchResult] = useState(null)

  async function handleRunMatch(e) {
    e.preventDefault()
    if (!counterpartId.trim()) return
    setBusy(true)
    setError('')
    try {
      const invId = isInvoice ? sessionId : counterpartId.trim()
      const poId = isInvoice ? counterpartId.trim() : sessionId
      const res = await matchDocuments(invId, poId)
      setMatchResult(res)
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function handleUploadCounterpart(file) {
    if (!file) return
    setBusy(true)
    setError('')
    try {
      const uploaded = await analyzeDocument(file)
      setCounterpartId(uploaded.session_id)
      const invId = isInvoice ? sessionId : uploaded.session_id
      const poId = isInvoice ? uploaded.session_id : sessionId
      const res = await matchDocuments(invId, poId)
      setMatchResult(res)
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="bg-white rounded-2xl border border-gray-200 p-5 shadow-sm space-y-4">
      <div>
        <h3 className="text-base font-bold text-gray-900">Two-Way Matching (Invoice vs Purchase Order)</h3>
        <p className="text-xs text-gray-500">
          Enter an existing {isInvoice ? 'Purchase Order' : 'Invoice'} session ID or upload the counterpart document to run global 1-to-1 matching.
        </p>
      </div>

      <form onSubmit={handleRunMatch} className="flex flex-wrap items-center gap-2">
        <input
          type="text"
          value={counterpartId}
          onChange={(e) => setCounterpartId(e.target.value)}
          placeholder={`Paste ${isInvoice ? 'PO' : 'Invoice'} Session ID…`}
          className="flex-1 min-w-[200px] rounded-xl border border-gray-300 px-3 py-2 text-xs sm:text-sm font-mono"
        />
        <button
          type="submit"
          disabled={busy || !counterpartId.trim()}
          className="px-4 py-2 rounded-xl text-xs sm:text-sm font-semibold bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50"
        >
          {busy ? 'Matching…' : 'Run Two-Way Match'}
        </button>
        <label className="px-3 py-2 rounded-xl text-xs sm:text-sm font-medium border border-gray-300 text-gray-700 hover:bg-gray-50 cursor-pointer">
          Upload {isInvoice ? 'PO' : 'Invoice'}
          <input
            type="file"
            accept=".pdf,.png,.jpg,.jpeg,.tiff,.tif"
            className="hidden"
            onChange={(e) => e.target.files?.[0] && handleUploadCounterpart(e.target.files[0])}
          />
        </label>
      </form>

      {error && <p className="text-xs text-red-600 font-medium">{error}</p>}

      {matchResult && (
        <div className="space-y-4 border-t border-gray-200 pt-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`px-3 py-1 rounded-full text-xs font-bold uppercase ${
                  matchResult.status === 'matched'
                    ? 'bg-emerald-100 text-emerald-800'
                    : matchResult.status === 'partial_match'
                      ? 'bg-amber-100 text-amber-800'
                      : 'bg-red-100 text-red-800'
                }`}
              >
                {matchResult.status}
              </span>
              {matchResult.needs_review && (
                <span className="px-2.5 py-1 rounded-full text-xs font-medium bg-amber-50 text-amber-800 border border-amber-200">
                  Needs Manual Review
                </span>
              )}
            </div>
            <div className="flex flex-wrap gap-2">
              <a href={getMatchExportUrl(matchResult.match_id, 'json')} className="text-xs px-3 py-1.5 rounded-lg border border-gray-300 hover:bg-gray-50">
                Match JSON
              </a>
              <a href={getMatchExportUrl(matchResult.match_id, 'pdf')} className="text-xs px-3 py-1.5 rounded-lg border border-gray-300 hover:bg-gray-50">
                Match PDF
              </a>
              <a href={getMatchExportUrl(matchResult.match_id, 'xlsx')} className="text-xs px-3 py-1.5 rounded-lg bg-blue-600 text-white hover:bg-blue-700">
                Match Excel (.xlsx)
              </a>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="min-w-full text-xs sm:text-sm text-left border-collapse">
              <thead>
                <tr className="border-b border-gray-200 text-gray-500">
                  <th className="py-2 pr-3">Inv #</th>
                  <th className="py-2 pr-3">PO #</th>
                  <th className="py-2 pr-3">Description</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Score</th>
                  <th className="py-2 pr-3">Qty Var</th>
                  <th className="py-2 pr-3">Price Var</th>
                </tr>
              </thead>
              <tbody>
                {(matchResult.line_matches || []).map((lm, idx) => (
                  <tr key={idx} className="border-b border-gray-100">
                    <td className="py-2 pr-3">{lm.invoice_line_no ?? '—'}</td>
                    <td className="py-2 pr-3">{lm.po_line_no ?? '—'}</td>
                    <td className="py-2 pr-3">{lm.description}</td>
                    <td className="py-2 pr-3 font-semibold">{lm.status}</td>
                    <td className="py-2 pr-3 font-mono">{lm.similarity_score}</td>
                    <td className="py-2 pr-3 font-mono">{lm.qty_variance ?? '—'}</td>
                    <td className="py-2 pr-3 font-mono">{lm.unit_price_variance ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  )
}
