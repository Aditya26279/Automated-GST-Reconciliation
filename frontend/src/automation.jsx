import { useState } from "react";
import { Activity, CalendarClock, CheckCircle2, Clock3, Copy, Download, FolderInput, ListChecks, Play, RotateCcw, Square, Terminal, TriangleAlert } from "lucide-react";
import { api, Badge, Button, Confirm, DataState, dateTime, duration, Empty, Modal, monthLabel, PageTitle,
  periodKey, quantity, Table, useAction, useData } from "./shared";

const jobName = { watch: "Folder watch", retry: "Retry failed files", reconcile: "Reconciliation" };

export function Automation({ period, refresh, notify, reload, user }) {
  const state = useData(`/jobs${periodKey(period)}`, refresh, 1800);
  const [logJob, setLogJob] = useState(null);
  const [schedule, setSchedule] = useState(false);
  const [stop, setStop] = useState(false);
  const [interval, setInterval] = useState(60);
  const logs = useData(logJob ? `/jobs/${logJob.id}/logs` : null, refresh, 1800);
  const [busy, act] = useAction(notify);
  const admin = user.role === "admin";
  const command = (action, body, message, callback) => act(async () => {
    const result = await api(`/jobs/${action}`, { method: "POST", body: { period, ...body } });
    reload();
    callback?.();
    return result;
  }, message);

  return <>
    <PageTitle title="RPA automation" description="Watch local folders, import new files, and generate reconciliation reports automatically.">
      <Button icon={Play} kind="primary" busy={busy} onClick={() => command("reconcile", {}, "Reconciliation queued.")}>Run reconciliation</Button>
    </PageTitle>
    <DataState state={state}>{(data) => {
      const latest = data.jobs[0];
      const hasActive = Boolean(data.active);
      const botEnabled = data.schedule.bot_enabled;
      const current = data.active?.period === period ? data.active : latest;
      return <>
        <section className="panel automation-control"><div className="automation-icon"><Activity size={32} /></div>
          <div className="automation-content"><h2>Folder automation</h2><p>{botEnabled
            ? `Watching ${monthLabel(data.schedule.period)} every ${data.schedule.interval} seconds`
            : "Monitoring is paused. Start the bot or configure a recurring schedule."}</p>
            <div className="automation-state"><Badge>{data.status}</Badge>
              {data.retry_at ? <span>Automatic retry {dateTime(data.retry_at)}</span> :
                data.schedule.next_run && botEnabled && <span>Next check {dateTime(data.schedule.next_run)}</span>}</div>
          </div><div className="button-row">
            {admin && <>
              <Button icon={Play} kind="primary" busy={busy} disabled={botEnabled} onClick={() => command("start", { interval: data.schedule.interval }, "Folder bot enabled.")}>Start bot</Button>
              <Button icon={Square} disabled={busy || (!botEnabled && !hasActive)} onClick={() => setStop(true)}>Stop bot</Button>
              <Button icon={CalendarClock} disabled={busy} onClick={() => { setInterval(data.schedule.interval); setSchedule(true); }}>Schedule automation</Button>
              <Button icon={RotateCcw} disabled={busy || hasActive} onClick={() => command("retry", {}, "Retry job queued.")}>Retry failed tasks</Button>
            </>}
          </div>
        </section>
        <div className="finance-grid">{[
          [FolderInput, "Files processed", quantity(current?.processed), "blue"],
          [CheckCircle2, "Successful imports", quantity(current?.succeeded), "green"],
          [TriangleAlert, "Failed tasks", quantity(current?.failed), "orange"],
          [Clock3, "Latest job time", duration(current?.finished ? current.duration : null), "purple"],
        ].map(([Icon, label, value, color]) => <div className="metric" key={label}><div className={`metric-icon ${color}`}><Icon size={18} /></div>
          <p>{label}</p><strong>{value}</strong></div>)}</div>
        <section className="panel"><header className="panel-header"><div><h2>Watch folders</h2>
          <p>Place finalized files in the server’s input folders for {monthLabel(period)}.</p></div>
          <div className="button-row">
            <Button icon={Download} disabled={busy} onClick={() => act(() => api(`/samples/invoice-pdf${periodKey(period)}`, { download: true }))}>Sample invoice</Button>
            <Button icon={Download} disabled={busy} onClick={() => act(() => api(`/samples/matching-return-json${periodKey(period)}`, { download: true }))}>Matching sample statement</Button>
          </div></header>
          <div className="folder-grid">{Object.entries(data.folders).map(([key, value]) => <div key={key}>
            <b>{{ purchase: "Purchase input", gstr2b: "GSTR-2B input", completed: "Completed archive",
              failed: "Failed and review archive", reports: "Generated reports" }[key]}</b>
            <div><code>{value}</code><button className="icon-button" aria-label={`Copy ${key} folder path`} onClick={() => act(async () => {
              await navigator.clipboard.writeText(value);
            }, "Folder path copied.")}><Copy size={16} /></button></div>
          </div>)}</div>
        </section>
        <section className="panel"><header className="panel-header"><div><h2>Execution history</h2><p>Persistent jobs for the selected period</p></div></header>
          <Table caption="Automation execution history" empty="No jobs have run for this period" rows={data.jobs} columns={[
            { key: "id", title: "Job", sortKey: (r) => r.id, render: (r) => `#${r.id} · ${jobName[r.kind]}` },
            { key: "status", title: "Status", render: (r) => <Badge>{r.status}</Badge> },
            { key: "started", title: "Started", render: (r) => dateTime(r.started || r.created) },
            { key: "finished", title: "Finished", render: (r) => dateTime(r.finished) },
            { key: "duration", title: "Elapsed", render: (r) => duration(r.finished ? r.duration : null) },
            { key: "processed", title: "Processed" }, { key: "succeeded", title: "Succeeded" }, { key: "failed", title: "Failed" },
            { key: "review", title: "Review" }, { key: "skipped", title: "Already imported" },
            { key: "actions", title: "Actions", render: (r) => <div className="button-row">
              <button className="text-button" onClick={() => setLogJob(r)}><Terminal size={15} /> Logs</button>
              {r.report && <button className="text-button" onClick={() => act(() => api(`/jobs/${r.id}/report`, { download: true }))}><Download size={15} /> PDF</button>}</div> },
          ]} />
        </section>
      </>;
    }}</DataState>
    {stop && <Confirm title="Stop automation?" label="Stop bot" onClose={() => setStop(false)} busy={busy} onConfirm={() =>
      command("stop", {}, "Monitoring disabled. Active jobs stop at a safe boundary.", () => setStop(false))}>
      Folder monitoring will pause. An active job will finish its current file before stopping.</Confirm>}
    {schedule && <Modal title="Schedule folder automation" onClose={() => setSchedule(false)}>
      <p className="muted">The bot checks the {monthLabel(period)} input folders at the interval you choose while the application is running.</p>
      <form onSubmit={(e) => { e.preventDefault(); command("schedule", { interval: Number(interval) }, "Schedule saved.", () => setSchedule(false)); }}>
        <label className="field">Check interval in seconds<input type="number" min={5} max={86400} value={interval}
          onChange={(e) => setInterval(e.target.value)} required /></label>
        <div className="dialog-actions"><Button onClick={() => setSchedule(false)}>Cancel</Button>
          <Button icon={CalendarClock} kind="primary" busy={busy} type="submit">Save schedule</Button></div>
      </form></Modal>}
    {logJob && <Modal title={`Execution logs · Job #${logJob.id}`} onClose={() => setLogJob(null)} wide>
      <DataState state={logs}>{(rows) => rows.length ? <ol className="log-list">{rows.map((row) => <li key={row.id}>
        <span>{dateTime(row.created)}</span><b className={row.level}>{row.level}</b><p>{row.message}</p></li>)}</ol> :
        <Empty title="No log entries yet" icon={ListChecks} />}</DataState>
    </Modal>}
  </>;
}
