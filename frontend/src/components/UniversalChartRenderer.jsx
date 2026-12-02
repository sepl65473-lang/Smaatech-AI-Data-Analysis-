import {
  BarChart, Bar, LineChart, Line, PieChart, Pie, AreaChart, Area,
  ScatterChart, Scatter, Treemap, Cell, Legend, ZAxis,
  XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid,
} from 'recharts'

const CHART_COLORS = ['#16a34a', '#2563eb', '#f59e0b', '#ec4899', '#8b5cf6', '#06b6d4', '#ef4444', '#64748b']

function fmtChartValue(v) {
  if (typeof v === 'number') return v.toLocaleString('en-IN', { maximumFractionDigits: 2 })
  if (v === null || v === undefined || v === '') return '—'
  return String(v)
}

function buildWaterfallData(items) {
  let running = 0
  return items.map((item) => {
    const val = Number(item.value) || 0
    if (item.step === 'total') {
      running = val
      return {
        name: item.name,
        base: 0,
        delta: Math.abs(val),
        rawValue: val,
        fill: val >= 0 ? '#2563eb' : '#ef4444',
      }
    }
    const start = running
    const end = running + val
    running = end
    return {
      name: item.name,
      base: Math.min(start, end),
      delta: Math.abs(val),
      rawValue: val,
      fill: val >= 0 ? '#16a34a' : '#ef4444',
    }
  })
}

function HeatmapGrid({ data }) {
  const xLabels = Array.from(new Set(data.map((d) => String(d.x))))
  const yLabels = Array.from(new Set(data.map((d) => String(d.y))))
  const lookup = new Map(data.map((d) => [`${d.y}__${d.x}`, Number(d.value) || 0]))
  const values = data.map((d) => Number(d.value) || 0)
  const maxVal = Math.max(...values, 1)

  return (
    <div className="overflow-x-auto h-64 flex flex-col justify-center">
      <table className="min-w-full text-xs border-collapse">
        <thead>
          <tr>
            <th className="px-2 py-1.5 text-left text-gray-500 font-medium" />
            {xLabels.map((x) => (
              <th key={x} className="px-2 py-1.5 text-center text-gray-600 font-semibold whitespace-nowrap">{x}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {yLabels.map((y) => (
            <tr key={y}>
              <td className="px-2 py-1.5 text-gray-700 font-medium whitespace-nowrap">{y}</td>
              {xLabels.map((x) => {
                const val = lookup.get(`${y}__${x}`) ?? 0
                const intensity = maxVal > 0 ? Math.max(0.12, val / maxVal) : 0.12
                return (
                  <td
                    key={x}
                    title={`${y} × ${x}: ${fmtChartValue(val)}`}
                    style={{ backgroundColor: `rgba(22, 163, 74, ${intensity.toFixed(2)})` }}
                    className={`px-2 py-2.5 text-center border border-white rounded font-semibold ${
                      intensity > 0.55 ? 'text-white' : 'text-gray-900'
                    }`}
                  >
                    {fmtChartValue(val)}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function TreemapCell(props) {
  const { x, y, width, height, name, value, index } = props
  if (width < 20 || height < 20) return null
  const fill = CHART_COLORS[(index || 0) % CHART_COLORS.length]
  return (
    <g>
      <rect x={x} y={y} width={width} height={height} fill={fill} stroke="#ffffff" strokeWidth={2} rx={4} />
      {width > 64 && height > 34 && (
        <>
          <text x={x + 8} y={y + 18} fill="#ffffff" fontSize={12} fontWeight={600}>
            {String(name).slice(0, 18)}
          </text>
          <text x={x + 8} y={y + 34} fill="#f1f5f9" fontSize={11}>
            {fmtChartValue(value)}
          </text>
        </>
      )}
    </g>
  )
}

export default function UniversalChartRenderer({ chart, onSelectFilter }) {
  if (!chart?.data?.length) return null
  const chartType = (chart.type || 'bar').toLowerCase()

  function handlePointClick(entry) {
    if (onSelectFilter && entry?.name) {
      onSelectFilter(String(entry.name))
    }
  }

  if (chartType === 'heatmap') {
    return <HeatmapGrid data={chart.data} />
  }

  if (chartType === 'waterfall') {
    const wfData = buildWaterfallData(chart.data)
    return (
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={wfData} margin={{ top: 4, right: 8, left: 0, bottom: 4 }}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e5e7eb" />
            <XAxis dataKey="name" tick={{ fontSize: 11 }} interval="preserveStartEnd" />
            <YAxis tick={{ fontSize: 11 }} width={52} />
            <Tooltip formatter={(_, __, item) => fmtChartValue(item?.payload?.rawValue)} />
            <Bar dataKey="base" stackId="wf" fill="transparent" isAnimationActive={false} />
            <Bar dataKey="delta" stackId="wf" radius={[4, 4, 0, 0]}>
              {wfData.map((entry, idx) => (
                <Cell key={idx} fill={entry.fill} />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    )
  }

  if (chartType === 'scatter') {
    return (
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          <ScatterChart margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
            <XAxis type="number" dataKey="x" name={chart.xLabel || 'X'} tick={{ fontSize: 11 }} />
            <YAxis type="number" dataKey="y" name={chart.yLabel || 'Y'} tick={{ fontSize: 11 }} width={52} />
            <ZAxis range={[60, 120]} />
            <Tooltip
              cursor={{ strokeDasharray: '3 3' }}
              formatter={(v, name) => [fmtChartValue(v), name]}
              labelFormatter={(_, payload) => payload?.[0]?.payload?.name || ''}
            />
            <Scatter name={chart.title} data={chart.data} fill="#2563eb" />
          </ScatterChart>
        </ResponsiveContainer>
      </div>
    )
  }

  if (chartType === 'treemap') {
    return (
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          <Treemap
            data={chart.data}
            dataKey="value"
            nameKey="name"
            stroke="#fff"
            content={<TreemapCell />}
            onClick={(node) => node?.name && handlePointClick(node)}
          >
            <Tooltip formatter={(v) => fmtChartValue(v)} />
          </Treemap>
        </ResponsiveContainer>
      </div>
    )
  }

  if (chartType === 'area') {
    return (
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={chart.data} margin={{ top: 4, right: 12, left: 0, bottom: 4 }}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e5e7eb" />
            <XAxis dataKey="name" tick={{ fontSize: 11 }} interval="preserveStartEnd" />
            <YAxis tick={{ fontSize: 11 }} width={52} />
            <Tooltip formatter={(v) => fmtChartValue(v)} />
            <Area type="monotone" dataKey="value" stroke="#16a34a" fill="#bbf7d0" strokeWidth={2} />
          </AreaChart>
        </ResponsiveContainer>
      </div>
    )
  }

  if (chartType === 'pie') {
    return (
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Pie
              data={chart.data}
              dataKey="value"
              nameKey="name"
              cx="50%"
              cy="50%"
              outerRadius={82}
              innerRadius={38}
              paddingAngle={2}
              onClick={(entry) => handlePointClick(entry)}
            >
              {chart.data.map((_, idx) => (
                <Cell key={idx} fill={CHART_COLORS[idx % CHART_COLORS.length]} className="cursor-pointer" />
              ))}
            </Pie>
            <Tooltip formatter={(v) => fmtChartValue(v)} />
            <Legend wrapperStyle={{ fontSize: '12px' }} />
          </PieChart>
        </ResponsiveContainer>
      </div>
    )
  }

  if (chartType === 'line') {
    return (
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={chart.data} margin={{ top: 4, right: 12, left: 0, bottom: 4 }}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e5e7eb" />
            <XAxis dataKey="name" tick={{ fontSize: 11 }} interval="preserveStartEnd" />
            <YAxis tick={{ fontSize: 11 }} width={52} />
            <Tooltip formatter={(v) => fmtChartValue(v)} />
            <Line type="monotone" dataKey="value" stroke="#2563eb" strokeWidth={2.5} dot={{ r: 4 }} activeDot={{ r: 6 }} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    )
  }

  const isHistogram = chartType === 'histogram'
  return (
    <div className="h-64">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart
          data={chart.data}
          barCategoryGap={isHistogram ? 1 : '15%'}
          margin={{ top: 4, right: 8, left: 0, bottom: 4 }}
        >
          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e5e7eb" />
          <XAxis dataKey="name" tick={{ fontSize: 11 }} interval="preserveStartEnd" />
          <YAxis tick={{ fontSize: 11 }} width={52} />
          <Tooltip formatter={(v) => fmtChartValue(v)} />
          <Bar
            dataKey="value"
            fill={isHistogram ? '#6366f1' : '#16a34a'}
            radius={isHistogram ? [2, 2, 0, 0] : [4, 4, 0, 0]}
            onClick={(entry) => !isHistogram && handlePointClick(entry)}
            className={isHistogram ? '' : 'cursor-pointer'}
          />
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
