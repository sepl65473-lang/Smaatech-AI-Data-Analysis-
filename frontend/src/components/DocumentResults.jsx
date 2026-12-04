import React, { useState } from 'react'
import { getDocumentExportUrl, getOriginalDocumentUrl } from '../api/client'
import InvoiceResultsPanel from './InvoiceResultsPanel'
import PurchaseOrderPanel from './PurchaseOrderPanel'
import TwoWayMatchPanel from './TwoWayMatchPanel'

export default function DocumentResults({ sessionId, result: initialResult, onNew }) {
  const [result, setResult] = useState(initialResult)
  const pages = Array.isArray(result?.pages) ? result.pages : []
  const [activePage, setActivePage] = useState(0)
  const currentPage = pages[activePage] || null
  const warnings = Array.isArray(result?.warnings) ? result.warnings : []
  const classification = result?.classification || {}
  const matchedSignals = Array.isArray(classification?.matched_signals)
    ? classification.matched_signals
    : []

  const docConfidencePct = Math.round((Number(classification?.confidence) || 0) * 100)
  const ocrConfidencePct = Number(result?.ocr_confidence ?? 0).toFixed(1)
  const docType = result?.document_type || 'unknown'
  const sid = sessionId || result?.session_id || ''

  return (
    <div className="min-h-screen bg-gray-50 overflow-x-hidden">
      <header className="bg-white border-b border-gray-200 px-4 sm:px-6 py-4">
        <div className="max-w-6xl mx-auto flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0 flex-1">
            <h1 className="text-base sm:text-xl font-bold text-gray-900 truncate">
              📄 Document Intelligence ({result?.display_label || 'OCR & Classification'})
            </h1>
            {result?.filename && (
              <p className="text-xs sm:text-sm text-gray-500 truncate mt-0.5">
                {result.filename} · {result.display_label || 'Unknown'} · Session{' '}
                <span className="font-mono">{sid}</span>
              </p>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2 max-w-full">
            {sid && (
              <>
                <a
                  href={getDocumentExportUrl(sid, 'xlsx')}
                  className="text-xs sm:text-sm px-3 py-1.5 bg-blue-600 text-white rounded-xl hover:bg-blue-700 font-medium whitespace-nowrap"
                >
                  Download Excel (.xlsx)
                </a>
                <a
                  href={getDocumentExportUrl(sid, 'pdf')}
                  className="text-xs sm:text-sm px-3 py-1.5 bg-emerald-600 text-white rounded-xl hover:bg-emerald-700 font-medium whitespace-nowrap"
                >
                  Download PDF
                </a>
                <a
                  href={getDocumentExportUrl(sid, 'json')}
                  className="text-xs sm:text-sm px-3 py-1.5 border border-gray-300 rounded-xl text-gray-700 hover:bg-gray-50 font-medium whitespace-nowrap"
                >
                  Download JSON
                </a>
                {result?.has_original_file && (
                  <a
                    href={getOriginalDocumentUrl(sid)}
                    target="_blank"
                    rel="noreferrer"
                    className="text-xs sm:text-sm px-3 py-1.5 border border-gray-300 rounded-xl text-gray-700 hover:bg-gray-50 font-medium whitespace-nowrap"
                  >
                    View Original
                  </a>
                )}
              </>
            )}
            <button
              onClick={onNew}
              className="text-xs sm:text-sm px-3 sm:px-4 py-1.5 sm:py-2 border border-gray-300 rounded-xl text-gray-700 hover:bg-gray-50 transition-colors font-medium whitespace-nowrap"
            >
              New Analysis
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-4 sm:px-6 py-8 space-y-6">
        {/* Phase 4A Summary KPI Cards */}
        <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="bg-white rounded-2xl border border-gray-200 p-5 shadow-sm">
            <p className="text-xs font-medium uppercase tracking-wide text-gray-500">
              Detected Document Type
            </p>
            <p className="mt-2 text-2xl font-bold text-gray-900">
              {result?.display_label || 'Unknown'}
            </p>
            <p className="mt-1 text-xs text-gray-500">
              Classification confidence: {docConfidencePct}%
            </p>
          </div>

          <div className="bg-white rounded-2xl border border-gray-200 p-5 shadow-sm">
            <p className="text-xs font-medium uppercase tracking-wide text-gray-500">
              Page Count
            </p>
            <p className="mt-2 text-2xl font-bold text-gray-900">
              {result?.page_count ?? pages.length}
            </p>
            <p className="mt-1 text-xs text-gray-500">
              Source: {(result?.file_type || 'pdf').toUpperCase()}
            </p>
          </div>

          <div className="bg-white rounded-2xl border border-gray-200 p-5 shadow-sm">
            <p className="text-xs font-medium uppercase tracking-wide text-gray-500">
              OCR Confidence
            </p>
            <p className="mt-2 text-2xl font-bold text-gray-900">
              {ocrConfidencePct}%
            </p>
            <p className="mt-1 text-xs text-gray-500">
              {result?.ocr_used ? 'Tesseract OCR applied' : 'Native digital text'}
            </p>
          </div>

          <div className="bg-white rounded-2xl border border-gray-200 p-5 shadow-sm">
            <p className="text-xs font-medium uppercase tracking-wide text-gray-500">
              Scan Mode
            </p>
            <p className="mt-2 text-2xl font-bold text-gray-900">
              {result?.is_scanned_document ? 'Scanned' : 'Digital'}
            </p>
            <p className="mt-1 text-xs text-gray-500">
              Method: {classification?.method || 'deterministic'}
            </p>
          </div>
        </section>

        {/* Phase 4B Invoice / PO Structured Panels + Two-Way Matching */}
        {docType === 'invoice' && (
          <InvoiceResultsPanel sessionId={sid} result={result} onUpdated={setResult} />
        )}
        {docType === 'purchase_order' && (
          <PurchaseOrderPanel sessionId={sid} result={result} onUpdated={setResult} />
        )}
        {(docType === 'invoice' || docType === 'purchase_order') && sid && (
          <TwoWayMatchPanel sessionId={sid} docType={docType} />
        )}

        {/* Warnings Banner */}
        {warnings.length > 0 && (
          <section className="bg-amber-50 border border-amber-200 rounded-2xl p-4 text-sm text-amber-900 space-y-1">
            <p className="font-semibold">⚠️ Processing Warnings</p>
            <ul className="list-disc list-inside space-y-0.5 text-xs sm:text-sm">
              {warnings.map((w, idx) => (
                <li key={idx}>{w}</li>
              ))}
            </ul>
          </section>
        )}

        {/* Matched Classification Signals */}
        {matchedSignals.length > 0 && (
          <section className="bg-white rounded-2xl border border-gray-200 p-5 shadow-sm">
            <h2 className="text-sm font-semibold text-gray-800 mb-3">
              Matched Classification Signals
            </h2>
            <div className="flex flex-wrap gap-2">
              {matchedSignals.map((sig) => (
                <span
                  key={sig}
                  className="px-2.5 py-1 rounded-full text-xs font-medium bg-emerald-50 text-emerald-700 border border-emerald-200"
                >
                  {sig}
                </span>
              ))}
            </div>
          </section>
        )}

        {/* Page-by-Page Extracted Text */}
        <section className="bg-white rounded-2xl border border-gray-200 p-5 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-bold text-gray-900">Extracted Document Text</h2>
              {currentPage && (
                <p className="text-xs text-gray-500">
                  Page {currentPage.page_number} · {currentPage.is_scanned ? 'OCR' : 'Digital'} · Confidence{' '}
                  {Number(currentPage.confidence ?? 0).toFixed(1)}% · {currentPage.char_count ?? 0} chars
                </p>
              )}
            </div>
            {pages.length > 1 && (
              <div className="flex flex-wrap gap-1.5">
                {pages.map((p, idx) => (
                  <button
                    key={p.page_number}
                    onClick={() => setActivePage(idx)}
                    className={`px-3 py-1 rounded-lg text-xs font-medium border transition-colors ${
                      idx === activePage
                        ? 'bg-emerald-600 text-white border-emerald-600'
                        : 'bg-white text-gray-700 border-gray-300 hover:bg-gray-50'
                    }`}
                  >
                    Page {p.page_number}
                  </button>
                ))}
              </div>
            )}
          </div>

          <pre className="bg-gray-50 border border-gray-200 rounded-xl p-4 text-xs sm:text-sm text-gray-800 whitespace-pre-wrap break-words max-h-96 overflow-y-auto font-mono">
            {currentPage?.text || result?.full_text || 'No text extracted from this document.'}
          </pre>
        </section>
      </main>
    </div>
  )
}
