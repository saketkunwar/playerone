import { bandScale, CHART_SIZES, linearScale, niceTicks } from "../charts/svg";
import type { ComponentProps } from "./shared";
import { Collapsed, Frame, prop } from "./shared";

export interface Point {
  x: string;
  y: number;
  yLabel: string;
}

export function BarChartView({ spec }: ComponentProps) {
  if (prop<boolean>(spec, "collapsed")) return <Collapsed spec={spec} />;
  const points = prop<Point[]>(spec, "points") ?? [];
  const { width, height } = CHART_SIZES.full;
  const max = Math.max(0, ...points.map((p) => p.y));
  const ticks = niceTicks(0, max);
  const top = ticks.length > 0 ? Math.max(max, ticks[ticks.length - 1] ?? max) : max;
  const y = linearScale(0, top, height - 20, 4);
  const band = bandScale(points.length, 30, width);
  return (
    <Frame spec={spec}>
      <svg role="img" aria-label={prop<string>(spec, "title") ?? "bar chart"} width={width} height={height}>
        {ticks.map((t) => (
          <text key={t} x={0} y={y(t)} fontSize={10}>
            {t}
          </text>
        ))}
        {points.map((p, i) => {
          const b = band(i);
          return (
            <g key={`${i}:${p.x}`}>
              <rect x={b.start} y={y(p.y)} width={b.size} height={y(0) - y(p.y)} fill="#1565c0">
                <title>{`${p.x}: ${p.yLabel}`}</title>
              </rect>
              <text x={b.start} y={height - 4} fontSize={10}>
                {p.x}
              </text>
            </g>
          );
        })}
      </svg>
    </Frame>
  );
}
