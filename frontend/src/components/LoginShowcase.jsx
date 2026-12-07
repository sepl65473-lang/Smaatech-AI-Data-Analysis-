import SummaryCards from './SummaryCards'
import CashFlowCharts from './CashFlowCharts'

/**
 * Illustrative sample metrics matching the exact schema expected by
 * SummaryCards and CashFlowCharts. Used only for the non-interactive
 * login showcase preview.
 */
const PREVIEW_METRICS = {
  total_income: 4548780,
  total_spend: 3826410,
  savings: 722370,
  savings_rate: 15.9,
  credit_count: 14,
  debit_count: 128,
  avg_credit_amount: 324912,
  avg_debit_amount: 29894,
  opening_balance: 312450,
  closing_balance: 1034820,
  is_reconciled: true,
  reconciliation_delta: 0,
  daily_cash_flow: [
    { date: '2026-06-02', net: 420000, cumulative: 420000, credits: 580000, debits: 160000 },
    { date: '2026-06-05', net: -145000, cumulative: 275000, credits: 95000, debits: 240000 },
    { date: '2026-06-09', net: 310000, cumulative: 585000, credits: 490000, debits: 180000 },
    { date: '2026-06-12', net: -210000, cumulative: 375000, credits: 110000, debits: 320000 },
    { date: '2026-06-16', net: 540000, cumulative: 915000, credits: 760000, debits: 220000 },
    { date: '2026-06-19', net: -185000, cumulative: 730000, credits: 140000, debits: 325000 },
    { date: '2026-06-23', net: 265000, cumulative: 995000, credits: 455000, debits: 190000 },
    { date: '2026-06-27', net: -272630, cumulative: 722370, credits: 120000, debits: 392630 },
  ],
  top_payers: [
    { payer: 'Enterprise Settlement NEFT', count: 5, amount: 2450000, pct: 53.9 },
    { payer: 'Client Retainer Escrow', count: 4, amount: 1280000, pct: 28.1 },
    { payer: 'Treasury Sweep Credit', count: 5, amount: 818780, pct: 18.0 },
  ],
  top_payees: [
    { payee: 'Vendor & Cloud Infrastructure', count: 34, amount: 1640000, pct: 42.9 },
    { payee: 'Payroll & Statutory Remittance', count: 28, amount: 1420000, pct: 37.1 },
    { payee: 'Operational Utilities & Tax', count: 66, amount: 766410, pct: 20.0 },
  ],
}

export default function LoginShowcase() {
  return (
    <aside
      className="login-showcase-panel relative flex flex-col justify-between overflow-hidden px-8 py-6 xl:px-12 xl:py-9 text-white w-full lg:h-screen"
      aria-label="Smaatech AI Data Analysis Platform showcase"
    >
      {/* Subtle decorative radial glow */}
      <div className="pointer-events-none absolute -top-24 -right-24 h-80 w-80 rounded-full bg-indigo-400/20 blur-3xl" />
      <div className="pointer-events-none absolute -bottom-24 -left-24 h-80 w-80 rounded-full bg-blue-500/20 blur-3xl" />

      {/* Top Branding & Headline */}
      <div className="relative z-10 max-w-xl shrink-0">
        <div className="inline-flex items-center gap-3 mb-3 xl:mb-5">
          <div className="w-9 h-9 xl:w-10 xl:h-10 rounded-xl bg-white/95 p-1.5 shadow-lg shadow-indigo-950/30 flex items-center justify-center shrink-0">
            <img
              src="/sepl_logo.png"
              alt="Smaatech Engineering Pvt. Ltd. Logo"
              className="w-full h-full object-contain"
              onError={(e) => {
                e.currentTarget.style.display = 'none'
                e.currentTarget.parentElement.innerHTML = '<span class="text-indigo-700 font-black text-lg">S</span>'
              }}
            />
          </div>
          <div>
            <div className="text-xs xl:text-sm font-bold tracking-wide text-white">
              SMAATECH ENGINEERING PVT. LTD.
            </div>
            <div className="text-[11px] xl:text-xs text-indigo-200/90 font-medium">
              Smart Solutions. Better Tomorrow.
            </div>
          </div>
        </div>

        <div className="inline-flex items-center gap-2 rounded-full bg-white/10 border border-white/15 px-3 py-1 text-[10px] xl:text-[11px] font-semibold uppercase tracking-wider text-indigo-100 mb-2.5 xl:mb-3">
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
          <span>Enterprise Financial Intelligence</span>
        </div>

        <h2 className="text-2xl xl:text-4xl font-extrabold tracking-tight text-white leading-tight mb-2">
          AI Data Analysis{' '}
          <span className="text-transparent bg-clip-text bg-gradient-to-r from-sky-300 to-indigo-200">
            Platform
          </span>
        </h2>

        <p className="text-xs xl:text-[15px] text-indigo-100/85 leading-relaxed max-w-lg">
          Transform bank statements and multi-format financial datasets into reconciled audit
          deliverables, cash-flow trajectories, and AI-assisted executive insights.
        </p>
      </div>

      {/* Miniature Live Dashboard Preview */}
      <div
        className="relative z-10 mt-4 xl:mt-6 rounded-2xl border border-white/20 bg-white/10 p-2 xl:p-2.5 shadow-2xl shadow-indigo-950/50 backdrop-blur-sm shrink-0"
        aria-label="Financial analytics dashboard preview"
      >
        {/* Window Chrome */}
        <div className="flex items-center justify-between px-3 py-1.5 xl:py-2 mb-2 rounded-xl bg-slate-900/40 border border-white/10">
          <div className="flex items-center gap-1.5">
            <span className="w-2.5 h-2.5 rounded-full bg-rose-400/80" />
            <span className="w-2.5 h-2.5 rounded-full bg-amber-400/80" />
            <span className="w-2.5 h-2.5 rounded-full bg-emerald-400/80" />
            <span className="ml-2 text-[11px] font-semibold text-indigo-100/90">
              Executive Financial Overview
            </span>
          </div>
          <span className="text-[10px] font-medium px-2 py-0.5 rounded-md bg-white/10 text-indigo-100">
            Illustrative Sample Preview
          </span>
        </div>

        {/* Actual Dashboard Components inside a non-interactive light preview surface */}
        <div className="login-dashboard-preview pointer-events-none select-none rounded-xl bg-slate-50 text-slate-900 p-3 overflow-hidden">
          <div className="login-preview-scale space-y-3">
            <SummaryCards metrics={PREVIEW_METRICS} />
            <CashFlowCharts metrics={PREVIEW_METRICS} />
          </div>
        </div>
      </div>

      {/* Bottom Trust Strip */}
      <div className="relative z-10 mt-4 xl:mt-5 flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[11px] xl:text-xs text-indigo-200/85 shrink-0">
        <span className="flex items-center gap-1.5">
          <span className="w-1.5 h-1.5 rounded-full bg-sky-300" />
          Zero-Delta Reconciliation
        </span>
        <span className="flex items-center gap-1.5">
          <span className="w-1.5 h-1.5 rounded-full bg-sky-300" />
          Encrypted Session &amp; CSRF Protection
        </span>
        <span className="flex items-center gap-1.5">
          <span className="w-1.5 h-1.5 rounded-full bg-sky-300" />
          Excel, PDF &amp; HTML Deliverables
        </span>
      </div>
    </aside>
  )
}
