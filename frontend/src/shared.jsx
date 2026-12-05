import { useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUpDown, ChevronLeft, ChevronRight, CircleAlert, Inbox, LoaderCircle, X } from "lucide-react";

export const periodKey = (period) => `?period=${encodeURIComponent(period)}`;
const moneyFormat = new Intl.NumberFormat("en-IN", {
  style: "currency", currency: "INR", maximumFractionDigits: 2,
});
const quantityFormat = new Intl.NumberFormat("en-IN");
export const money = (value) => value == null || value === "" ? "—" : moneyFormat.format(value);
export const quantity = (value) => quantityFormat.format(value || 0);
export const dateTime = (value) => value ? new Date(value).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—";
export const monthLabel = (value, short = false) => new Date(`${value}-01T00:00:00`).toLocaleDateString("en-IN", {
  month: short ? "short" : "long", year: short ? "2-digit" : "numeric",
});
export const fiscal = (period) => {
  const [year, month] = period.split("-").map(Number);
  const start = month >= 4 ? year : year - 1;
  return `FY ${start}–${String(start + 1).slice(-2)}`;
};
export const duration = (seconds) => seconds == null ? "—" : seconds < 60 ? `${seconds.toFixed(2)}s` :
  seconds < 3600 ? `${Math.round(seconds / 60)} min` : `${(seconds / 3600).toFixed(1)} hr`;

export function formatError(data, status) {
  if (typeof data?.detail === "string") return data.detail;
  if (Array.isArray(data?.detail)) {
    return data.detail.map((item) => `${item.loc.at(-1)} · ${item.msg}`).join("; ");
  }
  return `Request failed (${status}).`;
}

export async function api(path, options = {}) {
  const token = sessionStorage.getItem("gst-token");
  const anonymous = ["/auth/login", "/auth/register", "/auth/demo"].includes(path);
  const response = await fetch(`/api${path}`, {
    ...options,
    headers: {
      ...(!(options.body instanceof FormData) && options.body ? { "Content-Type": "application/json" } : {}),
      ...(token && !anonymous ? { Authorization: `Bearer ${token}` } : {}),
      ...options.headers,
    },
    body: options.body && !(options.body instanceof FormData) ? JSON.stringify(options.body) : options.body,
  });
  if (!response.ok) {
    if (response.status === 401 && !anonymous && token && sessionStorage.getItem("gst-token") === token) {
      window.dispatchEvent(new Event("gst-session-expired"));
    }
    const data = await response.json().catch(() => null);
    throw new Error(formatError(data, response.status));
  }
  if (options.download) {
    const url = URL.createObjectURL(await response.blob());
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = response.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1] || "gst-recon";
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    return;
  }
  return response.json();
}

export function useData(path, refresh = 0, interval = 0) {
  const [state, setState] = useState({ data: null, loading: Boolean(path), error: "" });
  useEffect(() => {
    if (!path) {
      setState({ data: null, loading: false, error: "" });
      return;
    }
    const controller = new AbortController();
    let busy = false;
    async function load() {
      if (busy) return;
      busy = true;
      try {
        const data = await api(path, { signal: controller.signal });
        if (!controller.signal.aborted) setState({ data, loading: false, error: "" });
      } catch (error) {
        if (!controller.signal.aborted) setState({ data: null, loading: false, error: error.message });
      } finally {
        busy = false;
      }
    }
    setState({ data: null, loading: true, error: "" });
    load();
    const timer = interval && setInterval(load, interval);
    return () => {
      controller.abort();
      if (timer) clearInterval(timer);
    };
  }, [path, refresh, interval]);
  return state;
}

export function PageTitle({ title, description, children }) {
  return <div className="page-title"><div><h1>{title}</h1>{description && <p>{description}</p>}</div>{children && <div className="page-actions">{children}</div>}</div>;
}

export function Empty({ title = "No records yet", description, icon: Icon = Inbox, children }) {
  return <div className="empty"><div className="empty-icon"><Icon size={22} /></div><strong>{title}</strong>{description && <p>{description}</p>}{children}</div>;
}

export function DataState({ state, children }) {
  if (state.loading) return <div className="skeleton-group" role="status" aria-label="Loading"><div /><div /><div /></div>;
  if (state.error) return <div className="callout error" role="alert"><CircleAlert size={18} />{state.error}</div>;
  return children(state.data);
}

export function Button({ children, icon: Icon, kind = "secondary", busy, ...props }) {
  return <button type="button" className={`button ${kind}`} {...props} disabled={props.disabled || busy}>
    {busy ? <LoaderCircle className="spin" size={16} /> : Icon && <Icon size={16} />} {children}
  </button>;
}

export const STATUSES = [
  "Fully Matched", "Tax Amount Mismatch", "Taxable Value Mismatch", "Invoice Date Mismatch",
  "GSTIN Mismatch — Possible Match", "Missing in GSTR-2B", "Missing in Purchase Register",
  "Duplicate Invoice", "Partial Match", "Manual Review Required",
];

export function badgeColor(status = "") {
  if (["Fully Matched", "Completed", "Imported", "Approved"].includes(status)) return "green";
  if (["Missing in GSTR-2B", "Missing in Purchase Register"].includes(status)) return "orange";
  if (status === "Duplicate Invoice") return "purple";
  if (["Awaiting Manual Review", "Manual Review Required", "Partial Match", "Preview"].includes(status)) return "yellow";
  if (status.includes("Mismatch") || status === "Failed" || status === "Rejected") return "red";
  if (["Running", "Queued"].includes(status)) return "blue";
  return "neutral";
}

export function Badge({ children, color }) {
  return <span className={`badge ${color || badgeColor(children)}`}><i />{children}</span>;
}

export function Modal({ title, children, onClose, wide = false }) {
  const dialog = useRef(null);
  useEffect(() => {
    const node = dialog.current;
    if (!node.open) node.showModal();
    return () => node.close();
  }, []);
  return <dialog ref={dialog} className={wide ? "dialog wide" : "dialog"} aria-labelledby="dialog-title"
    onCancel={(event) => { event.preventDefault(); onClose(); }} onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="dialog-body"><header><h2 id="dialog-title">{title}</h2><button className="icon-button" onClick={onClose} aria-label="Close dialog"><X size={20} /></button></header>{children}</div>
  </dialog>;
}

export function Confirm({ title, children, onClose, onConfirm, label = "Confirm", busy, danger = false }) {
  return <Modal title={title} onClose={onClose}><p className="muted">{children}</p><div className="dialog-actions">
    <Button onClick={onClose}>Cancel</Button><Button kind={danger ? "danger" : "primary"} busy={busy} onClick={onConfirm}>{label}</Button>
  </div></Modal>;
}

export function Table({ columns, rows, pageSize = 10, empty = "No matching records", caption, pagination }) {
  const [page, setPage] = useState(0);
  const [sort, setSort] = useState(null);
  const sorted = sort ? [...rows].sort((a, b) => {
    const left = sort.key(a), right = sort.key(b);
    return sort.direction * (typeof left === "number" && typeof right === "number" ? left - right :
      String(left ?? "").localeCompare(String(right ?? ""), undefined, { numeric: true }));
  }) : rows;
  const total = pagination?.total ?? sorted.length;
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const current = pagination ? pagination.page - 1 : Math.min(page, pages - 1);
  const displayed = pagination ? rows : sorted.slice(current * pageSize, (current + 1) * pageSize);
  const currentSort = pagination ? pagination.sort : sort?.name;
  const sortDirection = pagination ? pagination.direction : sort?.direction === -1 ? "desc" : "asc";
  const movePage = (index) => pagination ? pagination.onPage(index + 1) : setPage(index);
  function changeSort(key, sortKey) {
    const next = currentSort === key && sortDirection === "asc" ? "desc" : "asc";
    if (pagination) pagination.onSort(key, next);
    else {
      setSort({ name: key, key: sortKey, direction: next === "asc" ? 1 : -1 });
      setPage(0);
    }
  }
  if (!rows.length) return <Empty title={empty} />;
  return <><div className="table-wrap" role={caption ? "region" : undefined} aria-label={caption} tabIndex={caption ? 0 : undefined}><table>
    {caption && <caption className="sr-only">{caption}</caption>}
    <thead><tr>{columns.map(({ title, key, sortKey, numeric }) => <th scope="col" key={key} className={numeric ? "numeric-cell" : undefined} aria-sort={currentSort === key ? (sortDirection === "asc" ? "ascending" : "descending") : undefined}>
      {sortKey ? <button className="sort" onClick={() => changeSort(key, sortKey)}>
        {title} {currentSort === key ? <ArrowDown size={13} style={{ rotate: sortDirection === "asc" ? "180deg" : undefined }} /> : <ArrowUpDown size={13} />}
      </button> : title}</th>)}</tr></thead>
    <tbody>{displayed.map((row, index) => <tr key={row.id ?? index}>
      {columns.map(({ key, render, numeric }) => <td key={key} className={numeric ? "numeric-cell" : undefined}>{render ? render(row) : row[key] ?? "—"}</td>)}</tr>)}</tbody>
  </table></div><div className="pagination"><span>{current * pageSize + 1}–{Math.min((current + 1) * pageSize, total)} of {quantity(total)}</span>
    <div><button className="icon-button" aria-label="Previous page" disabled={!current} onClick={() => movePage(current - 1)}><ChevronLeft size={17} /></button>
      <span>{current + 1} / {pages}</span>
      <button className="icon-button" aria-label="Next page" disabled={current >= pages - 1} onClick={() => movePage(current + 1)}><ChevronRight size={17} /></button></div>
  </div></>;
}

export const FIELDS = [
  ["supplier_name", "Supplier name"], ["supplier_gstin", "Supplier GSTIN"], ["recipient_gstin", "Recipient GSTIN"],
  ["invoice_number", "Invoice number"], ["invoice_date", "Invoice date"], ["document_type", "Document type"],
  ["taxable", "Taxable value"], ["cgst", "CGST"], ["sgst", "SGST"], ["igst", "IGST"], ["cess", "Cess"],
  ["gst", "Total GST"], ["total", "Invoice value"],
];
export const MONEY_FIELDS = FIELDS.slice(6).map(([name]) => name);

export function RecordFields({ record, onChange }) {
  return <div className="form-grid">{FIELDS.map(([key, label]) =>
    <label className="field" key={key}>{label}
      {key === "document_type" ? <select value={record[key] || "INVOICE"} onChange={(e) => onChange(key, e.target.value)}>
        <option value="INVOICE">Invoice</option><option value="CREDIT_NOTE">Credit note</option>
        <option value="DEBIT_NOTE">Debit note</option><option value="AMENDMENT">Amendment</option>
      </select> : <input value={record[key] ?? ""} onChange={(e) => onChange(key, e.target.value)}
        placeholder={key === "invoice_date" ? "YYYY-MM-DD" : undefined} inputMode={MONEY_FIELDS.includes(key) ? "decimal" : undefined}
        required={["supplier_gstin", "invoice_number"].includes(key)} />}
    </label>)}</div>;
}

export function useAction(notify) {
  const [busy, setBusy] = useState(false);
  async function act(callback, message) {
    setBusy(true);
    try {
      const value = await callback();
      if (message) notify(typeof message === "function" ? message(value) : message);
      return value;
    } catch (error) {
      notify(error.message, "error");
      return undefined;
    } finally {
      setBusy(false);
    }
  }
  return [busy, act];
}
