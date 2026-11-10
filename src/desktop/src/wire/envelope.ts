/** Wire_Protocol envelope (Req 3.1, 3.12). */
export const PROTOCOL_VERSION = 1;

export interface Envelope {
  v: number;
  id: string;
  type: string;
  ts: number;
  payload: Record<string, unknown>;
}

const UUID4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function isUuid4(value: unknown): value is string {
  return typeof value === "string" && UUID4.test(value);
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Parse a text frame. Returns null when it is not a valid envelope (Req 3.12: no ack). */
export function parseEnvelope(raw: unknown): Envelope | null {
  if (typeof raw !== "string") return null;
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!isPlainObject(data)) return null;
  const { v, id, type, ts, payload } = data;
  if (typeof v !== "number" || !Number.isInteger(v)) return null;
  if (!isUuid4(id)) return null;
  if (typeof type !== "string" || type.length < 1 || type.length > 64) return null;
  if (typeof ts !== "number" || !Number.isInteger(ts)) return null;
  if (!isPlainObject(payload)) return null;
  return { v, id, type, ts, payload };
}

export function serializeEnvelope(env: Envelope): string {
  return JSON.stringify(env);
}
