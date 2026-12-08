export type Data = Record<string, any>;
export type Submit = (action: string, values: Data, message?: string) => Promise<boolean>;
export const label = (key: string) => key.replaceAll("_", " ");
export function describe(value: unknown): string {
  if (value == null || value === "") return "Unavailable";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString("en-US", { maximumFractionDigits: 4 });
  return String(value);
}
export async function request(path: string, init?: RequestInit) {
  const response = await fetch("/api/" + path, init);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed.");
  return data;
}

