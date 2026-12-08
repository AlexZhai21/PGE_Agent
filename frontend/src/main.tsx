import { useEffect, useState, useRef } from "react";
import { createRoot } from "react-dom/client";
import {
  Plus,
  FolderOpen,
  UtilityPole,
  Check,
  ClipboardList,
  FileText,
  ChevronRight,
} from "lucide-react";
import {
  api,
  label,
  statusLabel,
  type Data,
  type FieldInfo,
  type View,
} from "./model";
import { Intro, UploadPage } from "./Upload";
import { Actions, Acceptance, Confirmation, type Send } from "./Actions";
import { Context, ArchivedReport } from "./Context";
import { Reports } from "./Reports";
import "./style.css";

function App() {
  const [view, setView] = useState<View | null>(null),
    [page, setPage] = useState("Upload"),
    [busy, wait] = useState(false),
    [error, fail] = useState("");
  const [fields, schema] = useState<FieldInfo>(),
    [list, setList] = useState<{ projects: Data[]; archive: string[][] }>(),
    [editing, edit] = useState(false);
  const [selectedReport, selectReport] = useState<number | null>(null);
  const lock = useRef(false);
  async function task(work: () => Promise<void>) {
    if (lock.current) return false;
    lock.current = true;
    wait(true);
    fail("");
    try {
      await work();
      return true;
    } catch (e) {
      fail(e instanceof Error ? e.message : String(e));
      return false;
    } finally {
      lock.current = false;
      wait(false);
    }
  }
  function display(v: View) {
    selectReport(null);
    setView(v);
    setPage(
      v.status === "awaiting_initial_confirmation" ? "Confirm" : "Review",
    );
    const hash = "#session/" + v.checkpoint.session_id;
    if (location.hash !== hash) history.pushState(null, "", hash);
  }
  async function open(id: string) {
    await task(async () =>
      display(await api<View>("sessions/" + encodeURIComponent(id.trim()))),
    );
  }
  function navigate(next: string) {
    location.hash = next.toLowerCase();
    setPage(next);
    fail("");
    edit(false);
  }
  useEffect(() => {
    function route() {
      const hash = location.hash.slice(1);
      if (hash.startsWith("session/")) {
        void open(hash.slice(8));
      } else {
        setPage(hash === "projects" ? "Projects" : "Upload");
        edit(false);
      }
    }
    route();
    window.addEventListener("hashchange", route);
    return () => window.removeEventListener("hashchange", route);
  }, []);
  useEffect(() => {
    if (page !== "Projects") return;
    let live = true;
    setList(undefined);
    api<{ projects: Data[]; archive: string[][] }>("projects")
      .then((v) => {
        if (live) setList(v);
      })
      .catch((e) => {
        if (live) fail(e.message);
      });
    return () => {
      live = false;
    };
  }, [page]);
  const cp = view?.checkpoint,
    q = view?.interrupt;
  async function begin(source: "sample" | "upload" | "manual", file?: File) {
    if (source === "manual") {
      setPage("Manual");
      return;
    }
    await task(async () =>
      display(
        await api<View>(
          "sessions/" +
            source +
            (file ? "?filename=" + encodeURIComponent(file.name) : ""),
          file ?? {},
        ),
      ),
    );
  }
  const send: Send = async (kind, data) =>
    task(async () => {
      const guard =
        kind === "recover"
          ? {}
          : {
              expected_revision: cp!.revision,
              interrupt_id: q?.interrupt_id ?? "amend-" + cp!.acceptance?.pdf,
              submission_id: crypto.randomUUID(),
            };
      const updated = await api<View>(
        "sessions/" + cp!.session_id + "/" + kind,
        { ...guard, ...data },
      );
      display(updated);
      edit(false);
    });
  async function editor() {
    await task(async () => {
      if (!fields) schema(await api<FieldInfo>("fields"));
      edit(true);
    });
  }
  const currentReport =
    selectedReport === null ||
    selectedReport === cp?.draft_reports.at(-1)?.revision;
  const step =
    busy && !editing ? "Generate" : page === "Manual" ? "Upload" : page;
  return (
    <>
      <header className="top">
        <div className="bar">
          <div className="brand">
            <img src="/pge.webp" alt="PG&E" />
            <span>T-Line Forecast</span>
          </div>
          <nav aria-label="Workspace">
            <button
              disabled={busy}
              className={page !== "Projects" ? "active" : ""}
              onClick={() => navigate("Upload")}
            >
              <Plus />
              New Forecast
            </button>
            <button
              disabled={busy}
              className={page === "Projects" ? "active" : ""}
              onClick={() => navigate("Projects")}
            >
              <FolderOpen />
              My Projects
            </button>
          </nav>
        </div>
      </header>
      <main>
        <div className="workspace">
          <span>
            <UtilityPole />
            Transmission planning
          </span>
          <span className="demo">
            <i />
            Local forecast workspace
          </span>
        </div>
        {page !== "Projects" && (
          <ol className="steps" aria-label="Forecast progress">
            {["Upload", "Confirm", "Generate", "Review"].map((s, i, a) => (
              <li
                key={s}
                className={
                  step === s ? "current" : i < a.indexOf(step) ? "done" : ""
                }
              >
                <b>{i < a.indexOf(step) ? <Check size={14} /> : i + 1}</b>
                {s}
              </li>
            ))}
          </ol>
        )}
        {error && !editing && (
          <div role="alert">
            {error}{" "}
            {cp && (
              <button onClick={() => open(cp.session_id)}>
                Reload saved session
              </button>
            )}
          </div>
        )}
        {busy && (
          <div role="status" className="summary">
            Processing your request…
          </div>
        )}
        <fieldset className="surface" disabled={busy}>
          {page === "Upload" && <UploadPage start={begin} />}
          {page === "Manual" && (
            <>
              <Intro
                title="Enter project information"
                detail="Start a saved forecast session and confirm its engineering inputs."
              />
              <form
                className="panel details"
                onSubmit={(e) => {
                  e.preventDefault();
                  const data = Object.fromEntries(
                    new FormData(e.currentTarget),
                  );
                  void task(async () =>
                    display(await api<View>("sessions/manual", data)),
                  );
                }}
              >
                <div className="fields">
                  <label>
                    Project name
                    <input name="project_name" required />
                  </label>
                  <label>
                    Project scope
                    <input name="scope" />
                  </label>
                  <label>
                    Project type
                    <select name="project_type">
                      {[
                        "Transmission line",
                        "Pole replacement",
                        "Reconductor",
                        "Line rebuild",
                      ].map((v) => (
                        <option key={v}>{v}</option>
                      ))}
                    </select>
                  </label>
                </div>
                <button className="primary">Continue to confirmation</button>
              </form>
            </>
          )}
          {page === "Projects" && (
            <>
              <Intro
                title="My projects"
                detail="Resume a saved forecast or retrieve an earlier assessment."
              />
              <section className="panel projectlist">
                {!list ? (
                  <p>Loading saved projects…</p>
                ) : list.projects.length === 0 ? (
                  <p>No saved forecast sessions yet.</p>
                ) : (
                  list.projects.map((p) => (
                    <button key={p.id} onClick={() => open(p.id)}>
                      <FileText />
                      <span>
                        <strong>{p.name}</strong>
                        <small>
                          {statusLabel(p.status)} · Revision {p.revision}
                        </small>
                      </span>
                      <ChevronRight />
                    </button>
                  ))
                )}
              </section>
              <details>
                <summary>Open by session ID</summary>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    void open(String(new FormData(e.currentTarget).get("id")));
                  }}
                >
                  <label>
                    Session ID
                    <input name="id" required />
                  </label>
                  <button>Open session</button>
                </form>
              </details>
              {!!list?.archive.length && (
                <details className="panel details">
                  <summary>Earlier report archive</summary>
                  {list.archive.map((entry) => (
                    <ArchivedReport key={entry[0]} entry={entry} />
                  ))}
                </details>
              )}
            </>
          )}
          {view && cp && ["Confirm", "Review"].includes(page) && (
            <div key={cp.session_id + "-" + cp.revision + "-" + view.status}>
              <Intro
                title={
                  page === "Confirm"
                    ? "Confirm project information"
                    : cp.project.project_name || "Forecast review"
                }
                detail={[
                  statusLabel(view.status),
                  "Revision " + cp.revision,
                  cp.aa_filename,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              />
              {cp.intake_warnings.map((w: string) => (
                <p className="notice" key={w}>
                  {w}
                </p>
              ))}
              {page === "Confirm" && <Confirmation view={view} send={send} />}
              {cp.draft_reports.length > 0 && (
                <Reports cp={cp} onSelect={selectReport} />
              )}
              {cp.draft_reports.length === 0 &&
                Object.values(cp.results).some(Boolean) && (
                  <details>
                    <summary>Engineering findings</summary>
                    <Context cp={cp} />
                  </details>
                )}
              {view.status === "awaiting_review" && !q?.acceptance_allowed && (
                <p className="notice">
                  This draft needs further review before acceptance. Check the
                  report for outstanding engineering or integrity findings.
                </p>
              )}
              {q?.findings?.map((f: Data, i: number) => (
                <div className="notice" key={i}>
                  <div>
                    <strong>{f.message}</strong>
                    <p>{f.resolution_options?.join(" ")}</p>
                    {(f.expected != null || f.observed != null) && (
                      <p>
                        Expected: {String(f.expected ?? "unknown")} · Observed:{" "}
                        {String(f.observed ?? "unknown")}
                      </p>
                    )}
                  </div>
                </div>
              ))}
              {cp.acceptance && (
                <p className="summary">
                  Revision {cp.acceptance.revision} accepted by{" "}
                  {cp.acceptance.actor}.
                </p>
              )}
              {((currentReport &&
                (q?.kind === "draft_review" || cp.acceptance)) ||
                q?.kind === "engineering_blocker") && (
                <button className="primary" onClick={editor}>
                  {cp.acceptance
                    ? "Amend accepted forecast"
                    : q?.kind === "engineering_blocker"
                      ? "Resolve engineering issue"
                      : "Edit forecast inputs"}
                </button>
              )}
              {currentReport && q?.acceptance_allowed && (
                <Acceptance view={view} send={send} />
              )}
              {cp.diagnostics.map((d: string, i: number) => (
                <p key={i} className="notice">
                  {d}
                </p>
              ))}
              {view.status === "unsupported_scope" && (
                <p>
                  This forecast supports transmission-line projects. The
                  uploaded project is outside that scope.
                </p>
              )}
              {(view.recovery_note || view.status === "running") && (
                <>
                  <p>{view.recovery_note}</p>
                  <button onClick={() => send("recover", {})}>
                    Recover forecast execution
                  </button>
                </>
              )}
              <details>
                <summary>Source evidence and session details</summary>
                {cp.evidence
                  .filter((e: Data) => e.origin === "document")
                  .map((e: Data, i: number) => (
                    <p key={i}>
                      <strong>
                        {label(e.field)} · Page {e.page}
                      </strong>{" "}
                      {e.original_text}
                    </p>
                  ))}
                <p>Session ID: {cp.session_id}</p>
                {cp.scope_status === "confirmed" && (
                  <a href={"/api/sessions/" + cp.session_id + "/group1"}>
                    Download reviewed Group 1 inputs
                  </a>
                )}
              </details>
            </div>
          )}
        </fieldset>
        {editing && view && fields && (
          <Actions
            view={view}
            fields={fields}
            send={send}
            serviceError={error}
            onClose={() => edit(false)}
          />
        )}
      </main>
      <footer>
        <ClipboardList size={15} /> T-Line Forecast
        <span>Transmission planning workspace</span>
      </footer>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
