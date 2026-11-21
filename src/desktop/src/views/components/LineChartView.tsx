import { CHART_SIZES, linearScale } from "../charts/svg";
import type { ComponentProps } from "./shared";
import { Collapsed, Frame, prop } from "./shared";
import { PointLinks } from "./BarChartView";
import type { Point } from "./BarChartView";

export function LineChartView({ spec, onAction, compact = false }: ComponentProps & { compact?: boolean }) {
  if (prop<boolean>(spec, "collapsed")) return <Collapsed spec={spec} />;
  const points = prop<Point[]>(spec, "points") ?? [];
  const { width, height } = CHART_SIZES[compact ? "compact" : "full"];
  const ys = points.map((p) => p.y);
  const x = linearScale(0, Math.max(1, points.length - 1), 4, width - 4);
  const y = linearScale(Math.min(0, ...ys), Math.max(0, ...ys), height - 4, 4);
  const path = points.map((p, i) => `${i === 0 ? "M" : "L"}${x(i)} ${y(p.y)}`).join(" ");
  return (
    <Frame spec={spec}>
      <svg role="img" aria-label={prop<string>(spec, "title") ?? "line chart"} width={width} height={height}>
        <path d={path} fill="none" stroke="#1565c0" strokeWidth={compact ? 1 : 2} />
      </svg>
      {compact ? null : <PointLinks points={points} onAction={onAction} />}
    </Frame>
  );
}

export function SparklineView(props: ComponentProps) {
  return <LineChartView {...props} compact />;
}
