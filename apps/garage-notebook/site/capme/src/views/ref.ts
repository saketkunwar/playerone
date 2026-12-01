// Vendored EXCERPT of src/desktop/src/views/ref.ts from the CAPME repository (see ../audit/VENDORED.json).
// Only the RefTarget type is kept, because the vendored target.ts imports it. The rest of that file
// (parseRef, formatRef and so on) is not used here and is not copied.
export type RefTarget =
  | { kind: "session"; sessionId: string }
  | { kind: "turn"; sessionId: string; turn: number }
  | { kind: "diff"; sessionId: string; turn: number; path: string }
  | { kind: "check"; sessionId: string; checkRunId: string }
  | { kind: "ledger"; sessionId: string; turn: number; id: string }
  | { kind: "claim"; messageId: string; index: number };
