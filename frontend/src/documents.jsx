import { useRef, useState } from "react";
import { ArrowRight, Download, FileCheck2, FileUp, Search, Trash2, UploadCloud } from "lucide-react";
import { api, Badge, Button, Confirm, DataState, dateTime, Empty, fiscal, Modal, money, monthLabel,
  PageTitle, periodKey, quantity, RecordFields, Table, useAction, useData } from "./shared";

const samples = {
  purchase: [["invoice-pdf", "PDF invoice"], ["invoice-png", "Scanned invoice"], ["purchase-csv", "CSV register"], ["purchase-xlsx", "Excel register"]],
  return: [["return-json", "GSTR-2B JSON"], ["return-xlsx", "GSTR-2B Excel"]],
};

function ReportPeriod({ period, setPeriod, user }) {
  const [year, month] = period.split("-").map(Number);
  const start = month >= 4 ? year : year - 1;
  const current = new Date().getFullYear();
  const years = [...new Set([start, ...Array.from({ length: 11 }, (_, i) => current + 2 - i)])].sort((a, b) => b - a);
  const months = Array.from({ length: 12 }, (_, i) => {
    const m = (i + 3) % 12 + 1;
    return `${m >= 4 ? start : start + 1}-${String(m).padStart(2, "0")}`;
  });
  return <div className="form-grid period-grid">
    <label className="field">Financial year<select value={start} onChange={(e) => setPeriod(`${e.target.value}-04`)}>
      {years.map((value) => <option key={value} value={value}>{fiscal(`${value}-04`)}</option>)}</select></label>
    <label className="field">Return period<select value={period} onChange={(e) => setPeriod(e.target.value)}>
      {months.map((value) => <option key={value} value={value}>{monthLabel(value)}</option>)}</select></label>
    <label className="field">Recipient GSTIN<input value={user.gstin} readOnly /></label>
  </div>;
}

function Preview({ upload, onClose, notify, reload }) {
  const [rows, setRows] = useState(upload.rows);
  const [index, setIndex] = useState(0);
  const [discard, setDiscard] = useState(false);
  const [busy, act] = useAction(notify);
  const save = () => act(async () => {
    const result = await api(`/upload/${upload.id}/commit`, { method: "POST", body: { rows } });
    reload();
    onClose();
    return result;
  }, (result) => `Imported ${result.saved} record(s).`);
  if (discard) return <Confirm title="Discard this import preview?" label="Discard preview" danger busy={busy}
    onClose={() => setDiscard(false)} onConfirm={() => act(async () => {
      await api(`/upload/${upload.id}`, { method: "DELETE" });
      reload();
      onClose();
    }, "Preview discarded.")}>The extracted rows will be removed. You can upload the source file again.</Confirm>;
  return <Modal title="Review extracted records" onClose={onClose} wide>
    <div className="preview-heading"><span><b>{upload.filename}</b><small>{upload.method} · {monthLabel(upload.period)}</small></span><Badge>{upload.state}</Badge></div>
    {upload.confidence != null && <div className={`callout ${upload.confidence < 75 ? "warning" : ""}`}>
      OCR confidence {upload.confidence}%. Compare the values with the source invoice before saving.</div>}
    {upload.errors?.[index] && <div className="callout warning">Original validation finding · {upload.errors[index]}</div>}
    {rows.length > 1 && <div className="preview-controls">
      <label className="field row-select">Record <select value={index} onChange={(e) => setIndex(Number(e.target.value))}>
        {rows.map((row, i) => <option key={i} value={i}>{i + 1} · {row.invoice_number || "Unnamed invoice"}</option>)}</select></label>
      <Button icon={Trash2} onClick={() => {
        setRows(rows.filter((_, i) => i !== index));
        setIndex(Math.min(index, rows.length - 2));
      }}>Remove row</Button></div>}
    <form onSubmit={(event) => { event.preventDefault(); save(); }}>
      <RecordFields record={rows[index]} onChange={(key, value) => setRows(rows.map((row, i) => i === index ? { ...row, [key]: value } : row))} />
      <div className="dialog-actions spread"><Button icon={Trash2} onClick={() => setDiscard(true)}>Discard preview</Button>
        <Button icon={FileCheck2} kind="primary" busy={busy} type="submit">Import {quantity(rows.length)} record{rows.length !== 1 && "s"}</Button></div>
    </form>
  </Modal>;
}

export function Correction({ source, record, notify, reload, onClose }) {
  const [values, setValues] = useState(record);
  const [busy, act] = useAction(notify);
  return <Modal title="Correct invoice values" onClose={onClose} wide>
    <p className="muted">Save the corrected source data, then rerun reconciliation.</p>
    <form onSubmit={(event) => {
      event.preventDefault();
      act(async () => {
        await api(`/documents/${source}/${record.id}`, { method: "PATCH", body: values });
        reload();
        onClose();
      }, "Correction saved and recorded in the audit log.");
    }}><RecordFields record={values} onChange={(key, value) => setValues({ ...values, [key]: value })} />
      <div className="dialog-actions"><Button onClick={onClose}>Cancel</Button><Button kind="primary" busy={busy} type="submit">Save correction</Button></div>
    </form>
  </Modal>;
}

export function Documents({ source, period, refresh, notify, reload, user, setPeriod, navigate }) {
  const [query, setQuery] = useState("");
  const [failures, setFailures] = useState([]);
  const [preview, setPreview] = useState(null);
  const [correction, setCorrection] = useState(null);
  const [drag, setDrag] = useState(false);
  const input = useRef(null);
  const [busy, act] = useAction(notify);
  const returns = source === "return";
  const records = useData(`/documents/${source}${periodKey(period)}`, refresh);
  const history = useData(`/uploads/${source}${periodKey(period)}`, refresh, 5000);
  const accepted = returns ? ".json,.xlsx,.csv" : ".pdf,.png,.jpg,.jpeg,.xlsx,.csv";

  function add(files) {
    if (!files.length || busy) return;
    if (files.length > 10) { notify("Choose up to ten files in each batch.", "error"); return; }
    act(async () => {
      const body = new FormData();
      body.append("period", period);
      for (const file of files) body.append("files", file);
      const outcomes = await api(`/uploads/${source}`, { method: "POST", body });
      setFailures(outcomes.filter((item) => item.error));
      const first = outcomes.find((item) => item.state === "Preview");
      if (first) setPreview(first);
      if (outcomes.some((item) => item.state === "Imported")) notify("Previously imported files were skipped.");
      reload();
    });
  }

  const columns = [
    { key: "invoice_number", title: "Invoice number", sortKey: (d) => d.invoice_number, render: (d) => <span className="primary-cell">{d.invoice_number}{d.demo && <small>Demo</small>}</span> },
    { key: "supplier_name", title: "Supplier", sortKey: (d) => d.supplier_name, render: (d) => <span>{d.supplier_name || "—"}<small className="cell-sub">{d.supplier_gstin}</small></span> },
    { key: "invoice_date", title: "Invoice date", sortKey: (d) => d.invoice_date },
    { key: "document_type", title: "Document type", render: (d) => d.document_type.replaceAll("_", " ") },
    { key: "taxable", title: "Taxable value", numeric: true, sortKey: (d) => Number(d.taxable), render: (d) => money(d.taxable) },
    { key: "gst", title: "Total GST", numeric: true, sortKey: (d) => Number(d.gst), render: (d) => money(d.gst) },
    { key: "edit", title: "Actions", render: (d) => <button className="text-button" onClick={() => setCorrection(d)}>Review / edit</button> },
  ];
  return <>
    <PageTitle title={returns ? "GSTR-2B records" : "Purchase invoices"}
      description={returns ? "Import locally exported statements and confirm the return period before saving." : "Upload invoices or a purchase register, then review the extracted fields."}>
      <Button icon={ArrowRight} onClick={() => navigate(returns ? "reconciliation" : "gstr-2b")}>{returns ? "Open reconciliation" : "Import GSTR-2B"}</Button>
    </PageTitle>
    <section className="panel padded">
      {returns && <ReportPeriod period={period} setPeriod={setPeriod} user={user} />}
      <div className={`upload-zone ${drag ? "dragging" : ""}`} onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)} onDrop={(e) => { e.preventDefault(); setDrag(false); add(e.dataTransfer.files); }}>
        <div className="upload-icon"><UploadCloud size={27} /></div><h2>{returns ? "Upload statements" : "Upload purchase files"}</h2>
        <p>{returns ? "JSON, Excel, and CSV" : "PDF, PNG, JPG, Excel, and CSV"} · Up to 10 files, 15 MB each</p>
        <input ref={input} type="file" multiple accept={accepted} className="sr-only" tabIndex={-1} aria-label="Select files"
          onChange={(e) => { add(e.target.files); e.target.value = ""; }} />
        <Button icon={FileUp} kind="primary" busy={busy} onClick={() => input.current.click()}>Choose files</Button>
      </div>
      {failures.map((item, index) => <div className="callout error" key={index}>{item.filename} · {item.error}</div>)}
      <div className="sample-links"><span>Demonstration files</span>{samples[source].map(([id, label]) =>
        <button className="text-button" key={id} onClick={() => act(() => api(`/samples/${id}${periodKey(period)}`, { download: true }))}><Download size={14} />{label}</button>)}</div>
    </section>
    <section className="panel"><header className="panel-header"><div><h2>{returns ? "Imported statement records" : "Purchase register"}</h2><p>{monthLabel(period)}</p></div>
      <label className="search-input"><Search size={17} /><input aria-label="Search records" placeholder="Search invoices or suppliers" value={query} onChange={(e) => setQuery(e.target.value)} /></label>
    </header>
      <DataState state={records}>{(data) => <Table columns={columns} rows={data.filter((d) => Object.entries(d).some(([key, v]) => key !== "version" && String(v ?? "").toLowerCase().includes(query.toLowerCase())))}
        caption={returns ? "GSTR-2B statement records" : "Purchase invoice records"} empty={query ? "No matching records" : "No imported records this period"} />}</DataState>
    </section>
    <section className="panel"><header className="panel-header"><div><h2>Import history</h2><p>Open pending previews or check previously imported files.</p></div></header>
      <DataState state={history}>{(data) => !data.length ? <Empty title="No files uploaded" /> : <Table rows={data}
        columns={[
          { key: "filename", title: "File" }, { key: "method", title: "Extraction" },
          { key: "created", title: "Uploaded", render: (r) => dateTime(r.created) },
          { key: "record_count", title: "Records", sortKey: (r) => r.record_count },
          { key: "state", title: "Status", render: (r) => <Badge>{r.state}</Badge> },
          { key: "action", title: "Actions", render: (r) => r.state === "Preview" ? <button className="text-button" onClick={() =>
            act(async () => setPreview(await api(`/upload/${r.id}`)))}>Open preview</button> : "—" },
        ]} />}</DataState>
    </section>
    {preview && <Preview key={preview.id} upload={preview} onClose={() => setPreview(null)} notify={notify} reload={reload} />}
    {correction && <Correction source={source} record={correction} notify={notify} reload={reload} onClose={() => setCorrection(null)} />}
  </>;
}
