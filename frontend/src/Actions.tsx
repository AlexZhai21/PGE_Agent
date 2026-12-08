import { useEffect, useRef, useState } from "react";
import { Field, resolved } from "./Fields";
import { label, type Data, type View, type FieldInfo, artifact } from "./model";
export type Send = (kind: string, data: Data) => Promise<boolean>;
export function Confirmation({ view, send }: { view: View; send: Send }) {
  const q = view.interrupt!,
    cp = view.checkpoint;
  return (
    <form
      className="panel details"
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        void send("confirm", {
          actor: f.get("actor"),
          construction_start: f.get("start"),
          affected_locations: Number(f.get("count")),
          ...(q.allowed_fields.includes("project_type")
            ? { project_type: f.get("kind") }
            : {}),
        });
      }}
    >
      <div className="summary">
        <strong>{cp.project.project_name || "Project details"}</strong>
        <span>
          {[
            cp.project.voltage_kv && cp.project.voltage_kv + " kV",
            cp.project.project_type,
            q.circuit_structures != null &&
              q.circuit_structures + " total structures on the circuit",
          ]
            .filter(Boolean)
            .join(" · ")}
        </span>
      </div>
      <div className="fields">
        <label>
          Construction start date
          <input
            required
            type="date"
            name="start"
            defaultValue={q.construction_start || ""}
          />
        </label>
        <label>
          Locations affected by this project
          <input
            required
            type="number"
            min="1"
            step="1"
            name="count"
            defaultValue={q.affected_locations || ""}
          />
        </label>
        {q.allowed_fields.includes("project_type") && (
          <label>
            Project type
            <select required name="kind" defaultValue="">
              <option value="">Select project type</option>
              {[
                "Transmission line",
                "Pole replacement",
                "Reconductor",
                "Line rebuild",
              ].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </label>
        )}
        <label>
          Confirming engineer
          <input name="actor" required />
        </label>
      </div>
      <label className="check">
        <input type="checkbox" required />I confirm the construction start and
        affected location count.
      </label>
      <button className="primary">Confirm &amp; generate forecast</button>
    </form>
  );
}
export function Actions({
  view,
  fields,
  send,
  serviceError,
  onClose,
}: {
  view: View;
  fields: FieldInfo;
  send: Send;
  serviceError: string;
  onClose: () => void;
}) {
  const cp = view.checkpoint,
    p = cp.project,
    q = view.interrupt,
    blocker = q?.kind === "engineering_blocker";
  const [changes, set] = useState<Data>({}),
    [materials, setMaterials] = useState<Data>({}),
    [actor, setActor] = useState(""),
    [reason, setReason] = useState("");
  const [confirmed, confirm] = useState(false),
    [error, fail] = useState(""),
    [pending, wait] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = dialog.current!;
    d.showModal();
    return () => d.close();
  }, []);
  const defs = fields.schema.$defs,
    props = fields.schema.properties;
  function edit(path: string) {
    const nested = path.split("."),
      spec =
        nested.length === 2
          ? resolved(props[nested[0]], defs).properties[nested[1]]
          : props[path];
    const old = nested.length === 2 ? p[nested[0]]?.[nested[1]] : p[path];
    return (
      <Field
        key={path}
        name={nested.at(-1)!}
        schema={spec}
        defs={defs}
        value={Object.hasOwn(changes, path) ? changes[path] : old}
        change={(v) =>
          set((prev) => {
            const next = { ...prev };
            if (JSON.stringify(v) === JSON.stringify(old)) delete next[path];
            else next[path] = v;
            return next;
          })
        }
      />
    );
  }
  const keyFields = [
    "interface",
    "construction_start",
    "affected_locations",
    "complexity",
    "engineer_risks",
  ];
  const canConfirmWork = !blocker && !!p.interface && !p.interface_confirmed;
  const needsConfirmation = [
    "construction_start",
    "affected_locations",
    "interface",
  ].some((k) => Object.hasOwn(changes, k));
  async function submit(action: string) {
    fail("");
    if (!actor.trim() || !reason.trim()) {
      fail("Enter your name and a reason.");
      return;
    }
    if (
      action !== "revise" &&
      action !== "correct" &&
      (Object.keys(changes).length || Object.keys(materials).length)
    ) {
      fail("Apply or discard your edits first.");
      return;
    }
    if (needsConfirmation && !confirmed) {
      fail("Confirm the changed engineering inputs.");
      return;
    }
    wait(true);
    const common = {
      action,
      actor,
      reason,
      changes,
      confirm_count: confirmed,
      confirm_interface:
        confirmed && (Object.hasOwn(changes, "interface") || canConfirmWork),
    };
    const data = blocker
      ? {
          ...common,
          changes: Object.fromEntries(
            Object.entries(changes).filter(([k]) => k !== "construction_start"),
          ),
          construction_start: changes.construction_start,
          confirm_construction_start: confirmed,
          materials,
        }
      : {
          ...common,
          confirm_start: confirmed,
          report_pdf_sha256: q?.report?.pdf ?? cp.acceptance?.pdf,
        };
    const success = await send(
      blocker ? "blocker" : cp.acceptance ? "amend" : "review",
      data,
    );
    if (success) onClose();
    else {
      wait(false);
      fail("The submission was not applied. See the service message below.");
    }
  }
  const matSchema = resolved(
    resolved(props.materials, defs).items,
    defs,
  ).properties;
  return (
    <dialog
      ref={dialog}
      aria-labelledby="editor-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!pending) onClose();
      }}
    >
      <div className="row">
        <h2 id="editor-title">
          {blocker
            ? "Resolve engineering issue"
            : cp.acceptance
              ? "Amend accepted forecast"
              : "Edit forecast inputs"}
        </h2>
        <button disabled={pending} onClick={onClose}>
          Close
        </button>
      </div>
      <p>
        {p.project_name} · Revision {cp.revision}
      </p>
      <div className="editFields">
        {(blocker
          ? [
              ...q!.editable_paths,
              ...(q!.can_change_start ? ["construction_start"] : []),
            ]
          : keyFields
        ).map(edit)}
        {blocker &&
          Object.entries(q!.material_fields as Record<string, string[]>).map(
            ([id, keys]) => (
              <fieldset key={id}>
                <legend>{id}</legend>
                {keys.map((k) => (
                  <Field
                    key={k}
                    name={k}
                    schema={matSchema[k]}
                    defs={defs}
                    value={materials[id]?.[k]}
                    change={(v) =>
                      setMaterials({
                        ...materials,
                        [id]: { ...materials[id], [k]: v },
                      })
                    }
                  />
                ))}
              </fieldset>
            ),
          )}
        {!blocker && (
          <details>
            <summary>Additional engineering inputs</summary>
            {fields.editable.filter((k) => !keyFields.includes(k)).map(edit)}
          </details>
        )}
        <label>
          Reviewing engineer
          <input value={actor} onChange={(e) => setActor(e.target.value)} />
        </label>
        <label>
          Reason for change
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
        {(needsConfirmation || canConfirmWork) && (
          <label className="check">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => confirm(e.target.checked)}
            />
            I confirm the displayed work type and any changed start date or
            affected count.
          </label>
        )}
        {Object.keys(changes).length > 0 && (
          <details>
            <summary>Preview changes</summary>
            {Object.entries(changes).map(([k, v]) => (
              <p key={k}>
                {label(k)}:{" "}
                {JSON.stringify(k.split(".").reduce((o, n) => o?.[n], p))} →{" "}
                {JSON.stringify(v)}
              </p>
            ))}
          </details>
        )}
        {(serviceError || error) && <p role="alert">{serviceError || error}</p>}
        <button
          disabled={pending}
          className="primary"
          onClick={() => void submit(blocker ? "correct" : "revise")}
        >
          {pending
            ? "Processing…"
            : blocker
              ? "Apply corrections and recheck"
              : "Update forecast"}
        </button>
        {!cp.acceptance && (
          <button disabled={pending} onClick={() => void submit("recheck")}>
            Revalidate current inputs
          </button>
        )}
        {blocker && (
          <button
            disabled={pending}
            onClick={() => void submit("save_diagnostic")}
          >
            Save blocked diagnostic and stop
          </button>
        )}
      </div>
    </dialog>
  );
}
export function Acceptance({ view, send }: { view: View; send: Send }) {
  const report = view.interrupt!.report;
  return (
    <form
      className="panel details"
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        void send("review", {
          actor: f.get("actor"),
          action: "accept",
          report_pdf_sha256: report.pdf,
        });
      }}
    >
      <h2>Accept reviewed forecast</h2>
      <a
        href={artifact(view.checkpoint.session_id, report.revision, "pdf")}
        target="_blank"
        rel="noreferrer"
      >
        Open revision {report.revision} PDF
      </a>
      <label>
        Accepting engineer
        <input required name="actor" />
      </label>
      <label className="check">
        <input type="checkbox" required />I reviewed this revision’s PDF.
      </label>
      <button className="primary">Accept this PDF</button>
    </form>
  );
}
