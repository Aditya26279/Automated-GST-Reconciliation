import { Activity, ArrowRight, BadgeIndianRupee, CalendarDays, CheckCircle2, CircleAlert, ClipboardCheck,
  Copy, FileStack, FileText, FlaskConical, Play, ScanLine, ShieldCheck } from "lucide-react";
import { GstComparison, MonthlyTrend, StatusChart, SupplierChart } from "./dashboard-charts";
import { api, Badge, Button, DataState, dateTime, duration, Empty, fiscal, money, monthLabel,
  PageTitle, periodKey, quantity, useAction, useData } from "./shared";
import "./dashboard.css";

const countFormat = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 1 });
const formatPercent = (value) => value == null ? "—" : `${countFormat.format(value)}%`;

function LinkButton({ children, onClick }) {
  return <button type="button" className="text-button" onClick={onClick}>{children}<ArrowRight size={15} /></button>;
}

function Panel({ title, description, children, extra, className = "" }) {
  return <section className={`panel dashboard-panel ${className}`}>
    <header className="panel-header"><div><h2>{title}</h2>{description && <p>{description}</p>}</div>{extra}</header>
    {children}
  </section>;
}

function PeriodSummary({ period, data, navigate }) {
  const { progress } = data;
  const lastRun = data.jobs.find((job) => job.id === progress.run_id);
  return <section className="period-banner" aria-label="Return period and reconciliation status">
    <div className="period-banner-graphic" aria-hidden="true" />
    <div className="period-banner-content">
      <div className="period-banner-icon"><CalendarDays size={22} /></div>
      <div className="period-banner-caption">
        <p>Return period</p>
        <h2>{monthLabel(period)}</h2>
      </div>
      <span className="fiscal-pill">{fiscal(period)}</span>
      {data.demo && <span className="demo-period-label">Demonstration data</span>}
    </div>
    <div className="period-banner-run">
      <div className="period-banner-run-info">
        <span>{progress.active_job_id ? "Active reconciliation" : "Latest published run"}</span>
        {progress.active_job_id
          ? <strong><i className="banner-dot active" />{progress.active_status} · Job #{progress.active_job_id}</strong>
          : progress.run_id
            ? <strong><i className="banner-dot complete" />{lastRun?.finished ? dateTime(lastRun.finished) : `Job #${progress.run_id}`}</strong>
            : <strong><i className="banner-dot" />No published run</strong>}
      </div>
      <button type="button" className="banner-link" aria-label="Open automation activity" onClick={() => navigate("automation")}>
        <ArrowRight size={19} />
      </button>
    </div>
  </section>;
}

function OverviewMetric({ title, value, note, icon: Icon, color, progress }) {
  return <article className={`panel overview-metric ${color}`}>
    <div className="overview-metric-top"><p>{title}</p><span className={`metric-icon ${color}`}><Icon size={18} /></span></div>
    <strong>{value}</strong>
    {progress != null && <div className="metric-progress" aria-hidden="true"><span style={{ width: `${Math.min(progress, 100)}%` }} /></div>}
    <small>{note}</small>
  </article>;
}

function InvoiceActivity({ data, matched }) {
  const { counts } = data;
  const missing = (counts["Missing in GSTR-2B"] || 0) + (counts["Missing in Purchase Register"] || 0);
  const duplicate = counts["Duplicate Invoice"] || 0;
  const items = [
    [FileText, "Purchase invoices", data.purchase_count, "blue"],
    [FileStack, "GSTR-2B records", data.statement_count, "teal"],
    [CheckCircle2, "Fully matched", matched, "green"],
    [CircleAlert, "Mismatches and reviews", data.total_results - matched - missing - duplicate, "red"],
    [ClipboardCheck, "Missing invoices", missing, "orange"],
    [Copy, "Duplicate entries", duplicate, "purple"],
  ];
  return <Panel className="invoice-activity" title="Invoice activity" description="Source records and latest reconciliation results">
    <dl className="invoice-stat-grid">{items.map(([Icon, label, value, color]) =>
      <div key={label}><span className={`metric-icon ${color}`}><Icon size={17} /></span><div>
        <dt>{label}</dt><dd>{quantity(value)}</dd>
      </div></div>)}</dl>
  </Panel>;
}

const jobNames = { reconcile: "Reconciliation", retry: "Retry failed files", watch: "Folder watch" };

function JobActivity({ jobs, progress, navigate }) {
  return <Panel title="Recent automation" description="Processing jobs for the selected period"
    extra={<LinkButton onClick={() => navigate("automation")}>Job history</LinkButton>}>
    {jobs.length ? <ul className="activity-list">{jobs.map((job) => <li key={job.id}>
      <div className="metric-icon teal"><Activity size={16} /></div>
      <div><b>{jobNames[job.kind] || "Automation"} · #{job.id}</b>
        <small>{dateTime(job.started || job.created)}{job.finished ? ` · ${duration(job.duration)}` : ""}</small></div>
      <Badge>{job.status}</Badge>
    </li>)}</ul> : <Empty icon={Activity} title="No jobs in this period" />}
    {progress.run_id && <div className="run-summary"><ClipboardCheck size={17} /> Job #{progress.run_id} compared {quantity(progress.purchases_compared)} purchase invoices.</div>}
  </Panel>;
}

function Evaluation({ evaluation, busy, testOcr }) {
  const metrics = [
    ["Invoices processed", quantity(evaluation.processed)],
    ["Measured job time", duration(evaluation.automation_seconds)],
    ["Estimated manual time", duration(evaluation.estimated_manual_seconds)],
    ["Estimated time saved", duration(evaluation.estimated_saved_seconds)],
    [`Reconciliation accuracy${evaluation.labeled_records ? ` · ${quantity(evaluation.labeled_records)} labeled` : ""}`, formatPercent(evaluation.accuracy)],
    [`OCR accuracy${evaluation.ocr_total ? ` · ${quantity(evaluation.ocr_total)} fields` : ""}`, formatPercent(evaluation.ocr_accuracy)],
    ["Successful automation jobs", formatPercent(evaluation.success_rate)],
    ["Failed automation jobs", formatPercent(evaluation.failure_rate)],
  ];
  return <Panel title="Processing performance" description="Latest run and benchmark measurements"
    extra={<Button icon={ScanLine} busy={busy} onClick={testOcr}>Test OCR</Button>}>
    <dl className="evaluation-list">{metrics.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
  </Panel>;
}

export function Dashboard({ period, refresh, notify, reload, navigate }) {
  const state = useData(`/dashboard${periodKey(period)}`, refresh, 2500);
  const [busy, act] = useAction(notify);
  const run = () => act(async () => {
    await api("/jobs/reconcile", { method: "POST", body: { period } });
    reload();
  }, "Reconciliation queued.");
  const demo = () => act(async () => {
    const response = await api(`/demo${periodKey(period)}`, { method: "POST" });
    reload();
    return response;
  }, ({ saved }) => saved ? `Loaded ${quantity(saved)} demonstration records. Reconciliation queued.` :
    "Demonstration records already exist for this period. Reconciliation queued.");
  const testOcr = () => act(async () => {
    await api(`/evaluation/ocr${periodKey(period)}`, { method: "POST" });
    reload();
  }, "OCR benchmark completed.");

  return <>
    <PageTitle title="Reconciliation overview" description="Track GST balances, invoice matches, and exceptions for the selected return period.">
      <Button icon={FlaskConical} disabled={busy} onClick={demo}>Load demo data</Button>
      <Button icon={Play} kind="primary" busy={busy} onClick={run}>Run reconciliation</Button>
    </PageTitle>
    <DataState state={state}>{(data) => {
      const { counts, evaluation, progress } = data;
      const matched = counts["Fully Matched"] || 0;
      const hasSources = Boolean(data.purchase_count || data.statement_count);
      const hasRun = Boolean(progress.run_id);
      return <div className="dashboard-body">
        <PeriodSummary period={period} data={data} navigate={navigate} />
        {data.stale && <div className="callout warning"><CircleAlert size={17} />
          Source records or the monetary tolerance changed after the last run. Run reconciliation to refresh the results.
        </div>}
        <section className="overview-grid" aria-label="Key reconciliation figures">
          <OverviewMetric title="Total purchase GST" value={money(data.purchase_gst)} note="Live purchase register" icon={BadgeIndianRupee} color="blue" />
          <OverviewMetric title="Matched GST / ITC candidate" value={hasRun ? money(data.matched_gst) : "—"} note="GST on fully matched results" icon={ShieldCheck} color="green" />
          <OverviewMetric title="Potential ITC discrepancies" value={hasRun ? money(data.potential) : "—"} note="Known differences on flagged purchases" icon={CircleAlert} color="orange" />
          <OverviewMetric title="Purchase match rate" value={formatPercent(progress.matched_share)} progress={progress.matched_share}
            note={hasRun ? `${quantity(matched)} of ${quantity(progress.purchases_compared)} purchases compared` : "Available after the first run"}
            icon={CheckCircle2} color="purple" />
        </section>
        <div className="dashboard-chart-grid">
          <Panel title="Reconciliation status" description="Latest published results by classification"
            extra={<LinkButton onClick={() => navigate("reconciliation")}>View results</LinkButton>}>
            <StatusChart counts={counts} total={data.total_results} openStatus={(status) => navigate("reconciliation", { status })} />
          </Panel>
          <Panel title="GST comparison" description="Tax totals from the purchase register and GSTR-2B"
            extra={<span className="chart-unit">INR</span>}>
            <GstComparison purchase={data.purchase_gst} statement={data.statement_gst} hasData={hasSources} />
          </Panel>
        </div>
        <InvoiceActivity data={data} matched={matched} />
        <div className="dashboard-chart-grid">
          <Panel title="Monthly reconciliation" description="Latest published run per month in the last 12 periods">
            <MonthlyTrend timeline={data.timeline} period={period} />
          </Panel>
          <Panel title="Supplier exceptions" description="Suppliers with the most flagged results">
            <SupplierChart suppliers={data.suppliers} />
          </Panel>
        </div>
        <div className="dashboard-chart-grid">
          <JobActivity jobs={data.jobs} progress={progress} navigate={navigate} />
          <Evaluation evaluation={evaluation} busy={busy} testOcr={testOcr} />
        </div>
        <p className="footnote"><ShieldCheck size={15} /> GST and ITC discrepancy amounts are reconciliation indicators. Legal ITC eligibility requires separate review.</p>
      </div>;
    }}</DataState>
  </>;
}
