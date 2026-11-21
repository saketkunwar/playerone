// Ties the page state to the browser history so the browser Back and Forward buttons move between
// pages instead of leaving the app. The URL is never changed (`pushState` without a URL), so the
// `#token=` fragment stays as it is.
import { useCallback, useEffect, useRef, useState } from "react";

interface Entry<P> {
  capme: true;
  index: number;
  page: P;
}

function isEntry<P>(v: unknown): v is Entry<P> {
  return typeof v === "object" && v !== null && (v as { capme?: unknown }).capme === true;
}

export interface PageHistory<P> {
  page: P;
  /** Open a page and add a history entry. `replace` swaps the current entry instead. */
  go: (page: P, opts?: { replace?: boolean }) => void;
  /** Step back one entry, or open `fallback` when this is the first entry. */
  back: (fallback: P) => void;
  canGoBack: boolean;
}

export function usePageHistory<P>(initial: P): PageHistory<P> {
  const hasHistory = typeof window !== "undefined" && typeof window.history !== "undefined";
  const [state, setState] = useState<{ page: P; index: number }>({ page: initial, index: 0 });
  const index = useRef(0);
  const current = useRef(JSON.stringify(initial));

  useEffect(() => {
    if (!hasHistory) return;
    // Start every load on a fresh first entry: a reload may hold a page whose data is not loaded yet.
    window.history.replaceState({ capme: true, index: 0, page: initial } satisfies Entry<P>, "");
    const onPop = (e: PopStateEvent): void => {
      if (!isEntry<P>(e.state)) return;
      index.current = e.state.index;
      current.current = JSON.stringify(e.state.page);
      setState({ page: e.state.page, index: e.state.index });
    };
    window.addEventListener("popstate", onPop);
    return () => { window.removeEventListener("popstate", onPop); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const go = useCallback((page: P, opts?: { replace?: boolean }): void => {
    const key = JSON.stringify(page);
    if (key === current.current && opts?.replace !== true) return; // already here
    current.current = key;
    const next = opts?.replace === true ? index.current : index.current + 1;
    index.current = next;
    if (hasHistory) {
      const entry: Entry<P> = { capme: true, index: next, page };
      if (opts?.replace === true) window.history.replaceState(entry, "");
      else window.history.pushState(entry, "");
    }
    setState({ page, index: next });
  }, [hasHistory]);

  const back = useCallback((fallback: P): void => {
    if (hasHistory && index.current > 0) window.history.back();
    else go(fallback, { replace: true });
  }, [hasHistory, go]);

  return { page: state.page, go, back, canGoBack: state.index > 0 };
}
