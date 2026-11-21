// A local error boundary: a rendering error in one part of the page shows a message there and
// leaves the rest of the app running (React 18 unmounts the whole root otherwise).
import { Component } from "react";
import type { ErrorInfo, ReactNode } from "react";

interface Props {
  /** Changing this value clears a previous error (for example the id of the report shown). */
  resetKey?: string;
  label: string;
  children: ReactNode;
}

interface State {
  failed: boolean;
  key: string | undefined;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { failed: false, key: this.props.resetKey };

  static getDerivedStateFromError(): Partial<State> {
    return { failed: true };
  }

  static getDerivedStateFromProps(props: Props, state: State): Partial<State> | null {
    return props.resetKey !== state.key ? { failed: false, key: props.resetKey } : null;
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error(`${this.props.label} failed to render`, error, info.componentStack);
  }

  render(): ReactNode {
    if (this.state.failed) {
      return <p role="alert" data-testid="render-error">{this.props.label} could not be shown. The stored data may be damaged.</p>;
    }
    return this.props.children;
  }
}
