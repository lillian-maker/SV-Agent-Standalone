import { lazy, type ComponentType, type LazyExoticComponent } from "react";

import { trackLazyLoad } from "./navigationProgress";

export interface StudioLazyRoute {
  path: string;
  Component: LazyExoticComponent<ComponentType>;
  preload: () => Promise<unknown>;
}

/**
 * Wrap a dynamic import so route matching can trigger `preload()` in parallel with
 * the protected shell chunk instead of creating a serial waterfall.
 */
export function createLazyRoute(
  path: string,
  load: () => Promise<{ default: ComponentType }>,
): StudioLazyRoute {
  let pending: Promise<{ default: ComponentType }> | null = null;
  const loadOnce = () => {
    if (!pending) {
      pending = trackLazyLoad(load()).catch((err: unknown) => {
        pending = null;
        throw err;
      });
    }
    return pending;
  };
  return {
    path,
    Component: lazy(loadOnce),
    preload: () => loadOnce().catch(() => undefined),
  };
}
