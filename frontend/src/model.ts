// Dynamic project properties use the server's Pydantic JSON schema for form controls.
export type Data = Record<string, any>;
export type View = {
  status: string;
  checkpoint: Data;
  interrupt: Data | null;
  recovery_note?: string;
};
export type FieldInfo = { schema: Data; editable: string[] };
export const label = (s: string) =>
  ({
    interface: "Work type",
    affected_locations: "Affected locations",
    construction_start: "Construction start date",
    target_ifc: "Target IFC",
    voltage_kv: "Voltage (kV)",
  })[s] ?? s.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
export async function api<T>(path: string, body?: object | File): Promise<T> {
  const isFile = body instanceof File;
  const response = await fetch(
    "/api/" + path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: {
            "Content-Type": isFile ? "application/pdf" : "application/json",
          },
          body: isFile ? body : JSON.stringify(body),
        },
  );
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(
      error.error ||
        "The forecast service is unavailable. Please reopen the project.",
    );
  }
  return response.json();
}
export function artifact(id: string, revision: number, ext: string) {
  return "/api/sessions/" + id + "/reports/" + revision + "/" + ext;
}
export const statusLabel = (s: string) =>
  ({
    awaiting_initial_confirmation: "Confirm project inputs",
    awaiting_blocker_resolution: "Engineer input needed",
    awaiting_review: "Draft ready for review",
    finalized: "Accepted forecast",
    unsupported_scope: "Unsupported project type",
    diagnostic: "Forecast stopped",
    error: "Recovery needed",
    running: "Processing",
    ready: "Inputs assembled",
  })[s] ?? s;
