import { ArrowUpRight, ChartColumn, Gauge, ReceiptText } from "lucide-react";
import { Bar, BarChart, CartesianGrid, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Empty, money, monthLabel, quantity } from "./shared";

const statusStyles = {
  "Fully Matched": ["Fully matched", "matched"],
  "Tax Amount Mismatch": ["Tax mismatch", "tax"],
  "Taxable Value Mismatch": ["Taxable value mismatch", "taxable"],
  "Invoice Date Mismatch": ["Date mismatch", "date"],
  "GSTIN Mismatch — Possible Match": ["GSTIN mismatch", "gstin"],
  "Missing in GSTR-2B": ["Missing in GSTR-2B", "missing-return"],
  "Missing in Purchase Register": ["Missing in purchases", "missing-purchase"],
  "Duplicate Invoice": ["Duplicates", "duplicate"],
  "Partial Match": ["Partial match", "partial"],
  "Manual Review Required": ["Manual review", "review"],
};
const axis = { fill: "var(--muted)", fontSize: 11 };
const compactCurrency = new Intl.NumberFormat("en-IN", {
  style: "currency", currency: "INR", notation: "compact", maximumFractionDigits: 1,
});
const series = [
  { key: "matched", name: "Fully matched", color: "var(--chart-matched)" },
  { key: "exceptions", name: "Exceptions", color: "var(--chart-tax)" },
];

function ChartTip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  const title = /^\d{4}-\d{2}$/.test(label) ? monthLabel(label) : null;
  return <div className="chart-tip">
    {title && <strong>{title}</strong>}
    {payload.map(({ name, value, color, payload: item }) =>
      <div key={name}><i style={{ background: color || item.fill }} /><span>{name}</span><b>{quantity(value)}</b></div>)}
  </div>;
}

export function StatusChart({ counts, total, openStatus }) {
  const entries = Object.entries(statusStyles).flatMap(([status, [name, color]]) =>
    counts[status] ? [{ status, name, value: counts[status], fill: `var(--chart-${color})` }] : []);
  if (!total) return <Empty icon={Gauge} title="No reconciliation results" description="Run reconciliation to see results by status." />;
  return <div className="status-visual">
    <div className="donut-visual">
      <ResponsiveContainer width="100%" height="100%">
        <PieChart accessibilityLayer>
          <Pie data={entries} dataKey="value" nameKey="name" innerRadius="68%" outerRadius="91%"
            paddingAngle={entries.length > 1 ? 2 : 0} cornerRadius={3} stroke="none" isAnimationActive={false} />
          <Tooltip content={<ChartTip />} />
        </PieChart>
      </ResponsiveContainer>
      <div className="donut-reading" aria-hidden="true"><strong>{quantity(total)}</strong><span>Total results</span></div>
    </div>
    <ul className="breakdown-list" aria-label={`Reconciliation status for ${quantity(total)} results`}>
      {entries.map(({ name, status, value, fill }) => <li key={status}>
        <button className="breakdown-link" title={status} aria-label={`View ${quantity(value)} results with status ${status}`} onClick={() => openStatus(status)}>
          <i style={{ background: fill }} /><span>{name}</span><b>{quantity(value)}</b><ArrowUpRight size={13} aria-hidden="true" />
        </button>
      </li>)}
    </ul>
  </div>;
}

export function GstComparison({ purchase, statement, hasData }) {
  if (!hasData) return <Empty icon={ReceiptText} title="No GST totals for this period" description="Import purchases or GSTR-2B records to compare the sources." />;
  const items = [
    { name: "Purchase register", amount: purchase, color: "var(--chart-matched)" },
    { name: "GSTR-2B statement", amount: statement, color: "var(--chart-statement)" },
  ];
  const figures = items.map((item) => Number(item.amount));
  const lower = Math.min(0, ...figures);
  const upper = Math.max(0, ...figures);
  const domain = upper - lower || 1;
  const position = (value) => (value - lower) * 100 / domain;
  const ticks = upper === lower ? [0] : [lower, (lower + upper) / 2, upper];
  return <div className="currency-comparison">
    <ul className="currency-bars">
      {items.map(({ name, amount, color }, index) => {
        const value = figures[index];
        return <li key={name}>
          <div className="currency-bar-label"><span><i style={{ background: color }} />{name}</span><strong>{money(amount)}</strong></div>
          <div className="currency-track" aria-hidden="true" style={{ "--zero": `${position(0)}%` }}>
            <span style={{ background: color, left: `${position(Math.min(0, value))}%`, width: `${Math.abs(value) * 100 / domain}%` }} />
          </div>
        </li>;
      })}
    </ul>
    <div className="currency-scale" aria-hidden="true">{ticks.map((value) => <span key={value}>{compactCurrency.format(value)}</span>)}</div>
  </div>;
}

export function MonthlyTrend({ timeline, period }) {
  if (!timeline.length) return <Empty icon={ChartColumn} title="No monthly history" description="Publish a reconciliation run to populate the trend." />;
  const months = new Map(timeline.map((item) => [item.period, item]));
  const [year, month] = period.split("-").map(Number);
  const end = year * 12 + month - 1;
  const data = Array.from({ length: 12 }, (_, offset) => {
    const index = end - 11 + offset;
    const key = `${Math.floor(index / 12)}-${String(index % 12 + 1).padStart(2, "0")}`;
    return months.get(key) || { period: key, matched: null, exceptions: null };
  });
  return <>
    <div className="trend-legend">{series.map(({ name, color }) => <span key={name}><i style={{ background: color }} />{name}</span>)}</div>
    <div className="trend-chart">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 5, right: 6, bottom: 3, left: 0 }} accessibilityLayer>
          <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="3 4" />
          <XAxis dataKey="period" tickFormatter={(value) => monthLabel(value, true)} axisLine={false} tickLine={false} tick={axis}
            interval="preserveStartEnd" minTickGap={19} tickMargin={9} />
          <YAxis allowDecimals={false} axisLine={false} tickLine={false} tick={axis} width={36} tickCount={4} />
          <Tooltip content={<ChartTip />} cursor={{ fill: "var(--surface-3)" }} />
          {series.map(({ key, name, color }) => <Bar key={key} dataKey={key} name={name} fill={color} stackId="monthly"
            maxBarSize={25} radius={key === "exceptions" ? [3, 3, 0, 0] : 0} isAnimationActive={false} />)}
        </BarChart>
      </ResponsiveContainer>
    </div>
    <table className="sr-only">
      <caption>Published reconciliation runs by month</caption>
      <thead><tr><th scope="col">Month</th><th scope="col">Fully matched</th><th scope="col">Exceptions</th></tr></thead>
      <tbody>{timeline.map(({ period: month, matched, exceptions }) => <tr key={month}><th scope="row">{monthLabel(month)}</th><td>{matched}</td><td>{exceptions}</td></tr>)}</tbody>
    </table>
  </>;
}

export function SupplierChart({ suppliers }) {
  if (!suppliers.length) return <Empty title="No supplier exceptions" description="Flagged results will appear after reconciliation." />;
  const highest = Math.max(...suppliers.map((supplier) => supplier.count), 1);
  return <ol className="supplier-chart" aria-label="Suppliers ranked by flagged results">
    {suppliers.map(({ gstin, name, count }) => <li key={gstin}>
      <div className="supplier-bar-heading"><span title={`${name} · ${gstin}`}>{name}</span><b>{quantity(count)}</b></div>
      <div className="supplier-track" aria-hidden="true"><span style={{ width: `${count * 100 / highest}%` }} /></div>
    </li>)}
  </ol>;
}
