import { useEffect, useState } from "react";
import { HardHat, MapPin, Clock3 } from "lucide-react";
import { Context } from "./Context";
import { api, artifact, label, type Data } from "./model";

function differences(before: any, after: any, path: string): string[] {
  if (JSON.stringify(before) === JSON.stringify(after)) return [];
  if (
    before &&
    after &&
    typeof before === "object" &&
    typeof after === "object" &&
    !Array.isArray(before) &&
    !Array.isArray(after)
  ) {
    return [
      ...new Set([...Object.keys(before), ...Object.keys(after)]),
    ].flatMap((k) => differences(before[k], after[k], path + " / " + label(k)));
  }
  const display = (v: any) =>
    v == null
      ? "Unavailable"
      : typeof v === "object"
        ? JSON.stringify(v)
        : String(v);
  return [path + ": " + display(before) + " → " + display(after)];
}
export function Reports({
  cp,
  onSelect,
}: {
  cp: Data;
  onSelect: (n: number) => void;
}) {
  const reports: Data[] = cp.draft_reports;
  const [revision, select] = useState<number>(reports.at(-1)!.revision);
  const [result, set] = useState<{ draft: Data; previous?: Data }>(),
    [error, fail] = useState("");
  const index = reports.findIndex((r) => r.revision === revision),
    r = reports[index],
    prior = index > 0 ? reports[index - 1] : null;
  const id = cp.session_id;
  useEffect(() => {
    let live = true;
    set(undefined);
    fail("");
    const load = (n: number) =>
      api<Data>("sessions/" + id + "/reports/" + n + "/json");
    Promise.all([load(revision), prior ? load(prior.revision) : undefined])
      .then(([draft, previous]) => {
        if (live) set({ draft, previous });
      })
      .catch((e) => {
        if (live) fail(e.message);
      });
    return () => {
      live = false;
    };
  }, [revision, id, prior?.revision]);
  const snap = result?.draft.session,
    p = snap?.project,
    hours = snap?.results.hours?.data?.expected;
  const old = result?.previous?.session,
    oldHours = old?.results.hours?.data?.expected;
  const event = cp.revisions.find((e: Data) => e.revision === revision);
  return (
    <section>
      <div className="row reportbar">
        <label>
          Report revision
          <select
            value={revision}
            onChange={(e) => {
              select(Number(e.target.value));
              onSelect(Number(e.target.value));
            }}
          >
            {[...reports].reverse().map((r) => (
              <option key={r.revision} value={r.revision}>
                Revision {r.revision}
              </option>
            ))}
          </select>
        </label>
        <div className="actions">
          {r.pdf && (
            <>
              <a
                className="actionLink"
                href={artifact(id, revision, "pdf")}
                target="_blank"
                rel="noreferrer"
              >
                Preview PDF
              </a>
              <a
                className="actionLink"
                href={artifact(id, revision, "pdf") + "?download=1"}
              >
                Download PDF
              </a>
            </>
          )}
        </div>
      </div>
      {error && <p role="alert">{error}</p>}
      {p && (
        <>
          <div className="metrics">
            {[
              [<HardHat />, "Engineering hours", hours ?? "Unavailable"],
              [
                <MapPin />,
                "Affected locations",
                p.affected_locations ?? "Unknown",
              ],
              [
                <Clock3 />,
                "Requested construction start",
                p.construction_start ?? "Pending",
              ],
            ].map(([icon, title, v]) => (
              <div className="metric" key={title}>
                {icon}
                <span>{title}</span>
                <strong>{v}</strong>
              </div>
            ))}
          </div>
          {old && (
            <div className="summary">
              <strong>Changes since revision {prior!.revision}</strong>
              <p>
                {event?.actor} · {event?.reason}
              </p>
              {oldHours !== hours && (
                <p>
                  Engineering hours: {oldHours ?? "Unavailable"} →{" "}
                  {hours ?? "Unavailable"}
                </p>
              )}
              <details>
                <summary>Input and forecast changes</summary>
                {[
                  ...differences(old.project, p, "Inputs"),
                  ...[
                    "material",
                    "conductor",
                    "hours",
                    "guardrails",
                    "schedule",
                    "validation",
                  ].flatMap((k) =>
                    ["status", "data", "findings"].flatMap((f) =>
                      differences(
                        old.results[k]?.[f],
                        snap.results[k]?.[f],
                        label(k) + " / " + label(f),
                      ),
                    ),
                  ),
                  ...differences(old.risks, snap.risks, "Risks"),
                ].map((s, i) => (
                  <p key={i}>{s}</p>
                ))}
              </details>
            </div>
          )}
          <details className="panel details">
            <summary>Forecast details and supporting evidence</summary>
            <Context cp={snap} />
            <a href={artifact(id, revision, "html")}>
              Download full HTML report
            </a>{" "}
            ·{" "}
            <a href={artifact(id, revision, "json") + "?download=1"}>
              Download report data
            </a>
          </details>
        </>
      )}
      {r.integrity_errors?.map((s: string) => (
        <p role="alert" key={s}>
          {s}
        </p>
      ))}
    </section>
  );
}
