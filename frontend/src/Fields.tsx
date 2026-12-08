import { useState } from "react";
import { label, type Data } from "./model";
export function resolved(schema: Data, defs: Data): Data {
  if (schema.anyOf)
    return resolved(
      schema.anyOf.find((s: Data) => s.type !== "null"),
      defs,
    );
  if (schema.$ref) return defs[schema.$ref.split("/").pop()];
  return schema;
}
const workLabels: Record<string, string> = {
  transmission: "Transmission only",
  distribution: "Transmission and distribution",
  distribution_fiber: "Transmission, distribution, and fiber",
};
export function Field({
  name,
  schema,
  defs,
  value,
  change,
}: {
  name: string;
  schema: Data;
  defs: Data;
  value: any;
  change: (v: any) => void;
}) {
  const [newKey, key] = useState("");
  const s = resolved(schema, defs),
    title = label(name);
  if (s.type === "array") {
    const rows: any[] = value || [],
      item = resolved(s.items, defs);
    return (
      <fieldset>
        <legend>{title}</legend>
        {rows.map((row, i) => (
          <div className="entry" key={i}>
            <Field
              name={"Item " + (i + 1)}
              schema={item}
              defs={defs}
              value={row}
              change={(v) => change(rows.map((old, j) => (i === j ? v : old)))}
            />
            <button
              type="button"
              onClick={() => change(rows.filter((_, j) => j !== i))}
            >
              Remove item
            </button>
          </div>
        ))}
        <button
          type="button"
          disabled={s.maxItems != null && rows.length >= s.maxItems}
          onClick={() => change([...rows, item.type === "object" ? {} : ""])}
        >
          Add item
        </button>
      </fieldset>
    );
  }
  if (s.type === "object") {
    const values = value || {},
      map = s.additionalProperties;
    const names = s.properties
      ? Object.keys(s.properties).filter((n) => n !== "schema_version")
      : Object.keys(values);
    return (
      <fieldset>
        <legend>{title}</legend>
        {names.map((n) => (
          <div key={n}>
            <Field
              name={n}
              schema={s.properties?.[n] || map}
              defs={defs}
              value={values[n]}
              change={(v) => change({ ...values, [n]: v })}
            />
            {!s.properties && (
              <button
                type="button"
                onClick={() => {
                  const next = { ...values };
                  delete next[n];
                  change(next);
                }}
              >
                Remove {n}
              </button>
            )}
          </div>
        ))}
        {!s.properties && (
          <div>
            <label>
              New entry name
              <input value={newKey} onChange={(e) => key(e.target.value)} />
            </label>
            <button
              type="button"
              disabled={!newKey.trim() || Object.hasOwn(values, newKey.trim())}
              onClick={() => {
                const t = resolved(map, defs);
                change({
                  ...values,
                  [newKey.trim()]:
                    t.enum?.[0] ??
                    (t.type === "number" || t.type === "integer" ? 0 : null),
                });
                key("");
              }}
            >
              Add entry
            </button>
          </div>
        )}
      </fieldset>
    );
  }
  if (s.enum || s.type === "boolean") {
    const choices = s.enum ?? [true, false];
    return (
      <label>
        {title}
        <select
          value={value == null ? "" : String(value)}
          onChange={(e) =>
            change(
              choices.find((v: any) => String(v) === e.target.value) ?? null,
            )
          }
        >
          <option value="">Unspecified</option>
          {choices.map((v: any) => (
            <option key={String(v)} value={String(v)}>
              {workLabels[String(v)] ??
                (v === true ? "Yes" : v === false ? "No" : label(String(v)))}
            </option>
          ))}
        </select>
      </label>
    );
  }
  const number = ["number", "integer"].includes(s.type);
  return (
    <label>
      {title}
      <input
        type={s.format === "date" ? "date" : number ? "number" : "text"}
        value={value ?? ""}
        step={s.type === "integer" ? 1 : "any"}
        min={s.minimum}
        max={s.maximum}
        onChange={(e) =>
          change(
            e.target.value === ""
              ? schema.anyOf
                ? null
                : ""
              : number
                ? Number(e.target.value)
                : e.target.value,
          )
        }
      />
    </label>
  );
}
