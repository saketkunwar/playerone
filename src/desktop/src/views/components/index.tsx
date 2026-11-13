import type { ComponentType, ReactNode } from "react";
import type { ViewComponentSpec, ViewPlan } from "../types";
import { BarChartView } from "./BarChartView";
import { FallbackView } from "./FallbackView";
import { FileListView } from "./FileListView";
import { GraphView } from "./GraphView";
import { GridView } from "./GridView";
import { ItemListView } from "./ItemListView";
import { LineChartView, SparklineView } from "./LineChartView";
import { MetricTilesView } from "./MetricTilesView";
import { MetricView } from "./MetricView";
import { SectionView, StackView } from "./StackView";
import { TableView } from "./TableView";
import { TextView } from "./TextView";
import { TimelineView } from "./TimelineView";
import { UnavailableView } from "./UnavailableView";
import type { ComponentProps, ViewActionHandler } from "./shared";

/** One component per registry kind, plus `unavailable` and the `fallback` table. */
export const VIEW_COMPONENTS: Readonly<Record<string, ComponentType<ComponentProps>>> = {
  stack: StackView,
  section: SectionView,
  grid: GridView,
  metric: MetricView,
  metric_tiles: MetricTilesView,
  table: TableView,
  file_list: FileListView,
  timeline: TimelineView,
  bar_chart: BarChartView,
  line_chart: LineChartView,
  sparkline: SparklineView,
  graph: GraphView,
  text: TextView,
  item_list: ItemListView,
  fallback: FallbackView,
  unavailable: UnavailableView,
};

export function ViewNodeView({ spec, onAction }: { spec: ViewComponentSpec; onAction?: ViewActionHandler }): ReactNode {
  const Component = VIEW_COMPONENTS[spec.kind] ?? FallbackView;
  const renderChild = (child: ViewComponentSpec): ReactNode => (
    <ViewNodeView key={child.key} spec={child} onAction={onAction} />
  );
  return <Component spec={spec} onAction={onAction} renderChild={renderChild} />;
}

export function ViewPlanView({ plan, onAction }: { plan: ViewPlan; onAction?: ViewActionHandler }) {
  return (
    <div data-view-template={plan.template_id}>
      {plan.components.map((c) => (
        <ViewNodeView key={c.key} spec={c} onAction={onAction} />
      ))}
    </div>
  );
}
