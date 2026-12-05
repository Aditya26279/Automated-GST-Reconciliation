import { useDeferredValue, useEffect, useState } from "react";
import { ArrowUpRight, Check, ClipboardList, Download, Play, Search, X } from "lucide-react";
import { Correction } from "./documents";
import { api, Badge, Button, DataState, dateTime, Empty, FIELDS, Modal, money, MONEY_FIELDS, PageTitle, periodKey, STATUSES, Table, useAction, useData } from "./shared";

const identity = (record) => record.purchase || record.statement;

function Comparison({ record, historical, onClose, onCorrect, notify, reload }) {
  const [decision, setDecision] = useState(record.decision);
  const [busy, act] = useAction(notify);
  const eligible = !historical && record.purchase_id && record.return_id && ["GSTIN Mismatch — Possible Match", "Partial Match"].includes(record.status);
  const decide = (value) => act(async () => {
    await api(`/results/${record.id}`, { method: "PATCH", body: { decision: value } });
    setDecision(value);
    reload();
  }, `Suggested match ${value.toLowerCase()}.`);
  return <Modal title={`Invoice ${identity(record).invoice_number}`} onClose={onClose} wide>
    <div className="preview-heading"><span><b>{identity(record).supplier_name || identity(record).supplier_gstin}</b>
      <small>{record.confidence}% classification confidence</small></span><Badge>{record.status}</Badge></div>
    <div className="callout"><ClipboardList size={18} /><div><strong>{record.reason}</strong><br />{record.action}</div></div>
    {decision && <p className="review-decision">Reviewer decision <Badge>{decision}</Badge></p>}
    <div className="table-wrap compare-table"><table><thead><tr><th scope="col">Field</th><th scope="col">Purchase register</th><th scope="col">GSTR-2B</th><th scope="col">Difference</th></tr></thead>
      <tbody>{FIELDS.map(([key, label]) => {
        const financial = MONEY_FIELDS.includes(key);
        const format = (value) => financial ? money(value) : value || "—";
        return <tr key={key}><th scope="row">{label}</th><td>{format(record.purchase?.[key])}</td><td>{format(record.statement?.[key])}</td>
          <td>{financial ? money(record.differences[key]) : "—"}</td></tr>;
      })}</tbody></table></div>
    <div className="dialog-actions spread"><div className="button-row">
      {!historical && record.purchase_id && <Button onClick={() => onCorrect("purchase", { id: record.purchase_id, ...record.purchase })}>Correct purchase</Button>}
      {!historical && record.return_id && <Button onClick={() => onCorrect("return", { id: record.return_id, ...record.statement })}>Correct GSTR-2B</Button>}</div>
      {eligible && <div className="button-row"><Button icon={X} disabled={busy || decision === "Rejected"} onClick={() => decide("Rejected")}>Reject</Button>
        <Button icon={Check} kind="primary" disabled={busy || decision === "Approved"} onClick={() => decide("Approved")}>Approve pair</Button></div>}</div>
  </Modal>;
}

export function Reconciliation({ period, refresh, notify, reload, navigate, initialStatus = "" }) {
  const [selection, setSelection] = useState({ run: null, ids: new Set() });
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState(() => STATUSES.includes(initialStatus) ? initialStatus : "");
  const [supplier, setSupplier] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [view, setView] = useState(null);
  const [edit, setEdit] = useState(null);
  const [runId, setRunId] = useState("");
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState({ key: "id", direction: "asc" });
  const [options, setOptions] = useState([]);
  const deferredSearch = useDeferredValue(search);
  const params = new URLSearchParams({ period, search: deferredSearch, status, supplier, from, to, page,
    sort: sort.key, direction: sort.direction });
  if (runId) params.set("run_id", runId);
  const history = useData(`/results/runs${periodKey(period)}`, refresh, 2500);
  const state = useData(`/results/query?${params}`, refresh, runId ? 0 : 2500);
  const data = state.data;
  useEffect(() => {
    if (data) setOptions(data.suppliers);
  }, [data]);
  const [busy, act] = useAction(notify);

  function toggle(id) {
    setSelection((existing) => {
      const next = new Set(existing.run === data.run_id ? existing.ids : []);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return { run: data.run_id, ids: next };
    });
  }
  const currentSelection = data && selection.run === data.run_id ? selection.ids : new Set();
  const selected = Array.from(currentSelection);
  const changeFilter = (setter) => (event) => { setter(event.target.value); setPage(1); };
  const run = () => act(async () => {
    await api("/jobs/reconcile", { method: "POST", body: { period } });
    reload();
  }, "Reconciliation queued. Results update when the job completes.");

  const columns = [
    { key: "selection", title: <span className="sr-only">Select row</span>, render: (r) =>
      <input type="checkbox" aria-label={`Select ${identity(r).invoice_number}`} checked={currentSelection.has(r.id)} onChange={() => toggle(r.id)} /> },
    { key: "invoice", title: "Invoice number", sortKey: (r) => identity(r).invoice_number,
      render: (r) => <span className="primary-cell">{identity(r).invoice_number}{r.demo && <small>Demo</small>}</span> },
    { key: "supplier", title: "Supplier", sortKey: (r) => identity(r).supplier_name, render: (r) => identity(r).supplier_name || "—" },
    { key: "identifier", title: "GSTIN", sortKey: (r) => identity(r).supplier_gstin, render: (r) => <span className="mono">{identity(r).supplier_gstin}</span> },
    { key: "date", title: "Invoice date", sortKey: (r) => identity(r).invoice_date, render: (r) => identity(r).invoice_date || "—" },
    { key: "purchase", title: "Purchase GST", numeric: true, sortKey: (r) => Number(r.purchase?.gst), render: (r) => money(r.purchase?.gst) },
    { key: "statement", title: "GSTR-2B GST", numeric: true, sortKey: (r) => Number(r.statement?.gst), render: (r) => money(r.statement?.gst) },
    { key: "difference", title: "Difference", numeric: true, sortKey: (r) => Number(r.difference),
      render: (r) => <span className={Number(r.difference) !== 0 ? "difference" : ""}>{money(r.difference)}</span> },
    { key: "status", title: "Status", sortKey: (r) => r.status, render: (r) => <><Badge>{r.status}</Badge>{r.decision && <small className="cell-sub">{r.decision}</small>}</> },
    { key: "confidence", title: "Confidence", numeric: true, sortKey: (r) => r.confidence, render: (r) => `${r.confidence}%` },
    { key: "action", title: "Actions", render: (r) => <button className="text-button" onClick={() => setView(r)}>Compare <ArrowUpRight size={13} /></button> },
  ];
  return <>
    <PageTitle title="Reconciliation results" description="Compare source records, review suggested pairs, and export discrepancies.">
      <Button icon={Download} disabled={!selected.length} busy={busy} onClick={() => act(() => api(`/reports/selected${periodKey(period)}`, {
        method: "POST", body: { ids: selected, run_id: data.run_id }, download: true,
      }))}>Export selected{selected.length > 0 && ` (${selected.length})`}</Button>
      <Button icon={Play} kind="primary" busy={busy} onClick={run}>Run reconciliation</Button>
    </PageTitle>
    <section className="panel">
      {history.data?.length > 0 && <header className="panel-header"><label className="field">Reconciliation run
        <select value={runId} onChange={(event) => { changeFilter(setRunId)(event); setSupplier(""); setSelection({ run: null, ids: new Set() }); }}>
          <option value="">Latest published run</option>
          {history.data.slice(1).map((job) => <option key={job.id} value={job.id}>Job #{job.id} · {dateTime(job.finished)}</option>)}
        </select></label></header>}
      <div className="table-filters">
        <label className="field">Search<span className="search-input"><Search size={16} /><input aria-label="Search reconciliation" value={search}
          onChange={changeFilter(setSearch)} maxLength={160} placeholder="Invoice, supplier, or GSTIN" /></span></label>
        <label className="field">Status<select value={status} onChange={changeFilter(setStatus)}>
          <option value="">All statuses</option>{STATUSES.map((value) => <option key={value}>{value}</option>)}</select></label>
        <label className="field">Supplier<select value={supplier} onChange={changeFilter(setSupplier)}>
          <option value="">All suppliers</option>{options.map(({ gstin, name }) => <option key={gstin} value={gstin}>{name}</option>)}</select></label>
        <label className="field">From<input type="date" value={from} max={to || undefined} onChange={changeFilter(setFrom)} /></label>
        <label className="field">To<input type="date" value={to} min={from || undefined} onChange={changeFilter(setTo)} /></label>
      </div>
      <DataState state={state}>{(data) => !data.unfiltered_total ? <Empty title="No results in this run"
        description="Import your purchase register and GSTR-2B, then run reconciliation." icon={ClipboardList}>
        <Button icon={ArrowUpRight} onClick={() => navigate("purchase")}>Open purchase invoices</Button></Empty> :
        <Table columns={columns} caption="Reconciliation results" rows={data.items} pageSize={data.page_size}
          pagination={{ total: data.total, page: data.page, sort: sort.key, direction: sort.direction, onPage: setPage,
            onSort: (key, direction) => { setSort({ key, direction }); setPage(1); } }} />}</DataState>
    </section>
    <p className="footnote">GST difference = purchase GST minus GSTR-2B GST. Review decisions carry forward while both source records and the classification stay the same.</p>
    {view && <Comparison record={view} historical={Boolean(runId)} onClose={() => setView(null)} notify={notify} reload={reload}
      onCorrect={(source, snapshot) => act(async () => {
        const record = await api(`/documents/${source}/${snapshot.id}`);
        setView(null);
        setEdit({ source, record });
      })} />}
    {edit && <Correction {...edit} notify={notify} reload={reload} onClose={() => setEdit(null)} />}
  </>;
}
