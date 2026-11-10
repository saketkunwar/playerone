import * as fc from "fast-check";
import { appendFileSync } from "node:fs";

export function checkProperty<Ts extends unknown[]>(
  id: string,
  property: fc.IProperty<Ts>,
  params: fc.Parameters<Ts> = {} as fc.Parameters<Ts>,
): void {
  const started = performance.now();
  const seedText = process.env.CAPME_SEED;
  const seed = seedText === undefined ? undefined : Number(seedText);
  const details = fc.check(property, {
    numRuns: 200,
    ...(seed === undefined || Number.isNaN(seed) ? {} : { seed }),
    ...params,
  });
  const telemetryPath = process.env.CAPME_TELEMETRY_PATH;
  if (telemetryPath !== undefined) {
    appendFileSync(
      telemetryPath,
      `${JSON.stringify({
        oracle_name: id,
        property_id: id,
        numRuns: details.numRuns,
        numShrinks: details.numShrinks,
        counterexample: details.counterexample,
        seed: details.seed,
        wall_clock_ms: performance.now() - started,
        outcome: details.failed ? "FAILED" : "PASSED",
      })}\n`,
    );
  }
  if (details.failed) {
    throw new Error(fc.defaultReportMessage(details));
  }
}
