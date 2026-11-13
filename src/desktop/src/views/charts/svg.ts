// Pure scale and tick helpers for SVG charts. No chart dependency.
export interface ChartSize {
  width: number;
  height: number;
}

export const CHART_SIZES: Record<"compact" | "full", ChartSize> = {
  compact: { width: 160, height: 48 },
  full: { width: 480, height: 200 },
};

export function linearScale(d0: number, d1: number, r0: number, r1: number): (v: number) => number {
  const span = d1 - d0;
  if (span === 0) return () => (r0 + r1) / 2;
  return (v) => r0 + ((v - d0) / span) * (r1 - r0);
}

export interface Band {
  start: number;
  size: number;
}

export function bandScale(count: number, r0: number, r1: number, padding = 0.2): (i: number) => Band {
  const step = count > 0 ? (r1 - r0) / count : 0;
  const size = step * (1 - padding);
  return (i) => ({ start: r0 + i * step + (step - size) / 2, size });
}

/** Rounded ticks (1, 2, 5 times a power of ten) covering [min, max]. */
export function niceTicks(min: number, max: number, target = 5): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [];
  if (min === max) return [min];
  const rough = (max - min) / Math.max(1, target);
  const pow = Math.pow(10, Math.floor(Math.log10(rough)));
  const frac = rough / pow;
  const step = (frac <= 1 ? 1 : frac <= 2 ? 2 : frac <= 5 ? 5 : 10) * pow;
  const first = Math.floor(min / step) * step;
  const out: number[] = [];
  for (let v = first, i = 0; v <= max + step * 1e-9 && i < 1000; i += 1, v = first + i * step) {
    out.push(Math.round(v / step) * step);
  }
  return out;
}
