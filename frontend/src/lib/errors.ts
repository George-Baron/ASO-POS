import { ApiError } from "./api";

/** One readable line from an API error: field messages joined, or the server's message. */
export function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    const b = e.body as Record<string, unknown> | undefined;
    if (b && typeof b === "object") {
      const parts = Object.entries(b).filter(([k, v]) => !(k === "code" && typeof v === "string")).map(([k, v]) => (k === "detail" ? String(v) : `${k}: ${Array.isArray(v) ? v.join(" ") : String(v)}`));
      if (parts.length) return parts.join("; ");
    }
    return e.message;
  }
  return e instanceof Error ? e.message : "Failed";
}
