import { useState } from "react";
import { label, type Data } from "./model";

function Values({ value }: { value: any }) {
  if (value == null) return <>Unavailable</>;
  if (typeof value !== "object")
    return (
      <>{typeof value === "boolean" ? (value ? "Yes" : "No") : String(value)}</>
    );
  if (Array.isArray(value))
    return value.length ? (
      <ul>
        {value.map((item, i) => (
          <li key={i}>
            <Values value={item} />
          </li>
        ))}
      </ul>
    ) : (
      <>None recorded</>
    );
  return (
    <dl className="contextValues">
      {Object.entries(value)
        .filter(([key]) => key !== "schema_version")
        .map(([key, v]) => (
          <div key={key}>
            <dt>{label(key)}</dt>
            <dd>
              <Values value={v} />
            </dd>
          </div>
        ))}
    </dl>
  );
}
export function Context({ cp }: { cp: Data }) {
  return (
    <>
      {Object.entries(cp.results as Data)
        .filter(([, v]) => v)
        .map(([k, v]) => (
          <details key={k}>
            <summary>{label(k)}</summary>
            <p>
              {v.status} {v.limitations?.join(" ")}
            </p>
            {v.findings?.map((f: Data, i: number) => (
              <p key={i}>{f.message}</p>
            ))}
            <Values value={k === "historical" ? v.comparables : v.data} />
          </details>
        ))}
      {cp.risks?.map((r: Data, i: number) => (
        <p key={i}>
          {r.description} {r.mitigation}
        </p>
      ))}
    </>
  );
}

export function ArchivedReport({ entry }: { entry: string[] }) {
  const [id, date, name] = entry,
    url = "/api/archive/" + encodeURIComponent(id);
  const [html, setHtml] = useState(""),
    [error, fail] = useState("");
  async function preview() {
    if (html) {
      setHtml("");
      return;
    }
    try {
      const res = await fetch(url + "/html");
      if (!res.ok) throw new Error("This archived report could not be loaded.");
      setHtml(await res.text());
    } catch (e) {
      fail(String(e));
    }
  }
  return (
    <section>
      <h3>{name}</h3>
      <p>{date}</p>
      <div className="actions">
        <button onClick={preview}>
          {html ? "Close preview" : "Preview assessment"}
        </button>
        <a href={url + "/html"}>Download HTML</a>
        <a href={url + "/json"}>Report data</a>
      </div>
      {error && <p role="alert">{error}</p>}
      {html && (
        <iframe
          title={name + " assessment"}
          sandbox=""
          srcDoc={html}
          width="100%"
          height="620"
        />
      )}
    </section>
  );
}
