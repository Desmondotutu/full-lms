import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';

import { pluginsApi } from '@/api/plugins';

/** Read the plugin registry once per session. */
export function usePlugins() {
  return useQuery({
    queryKey: ['plugins'],
    queryFn: async () => (await pluginsApi.list()).data.plugins,
    staleTime: 5 * 60_000,
  });
}

/**
 * Navigation paths owned by disabled plugins. Empty while the registry is
 * loading or unreachable: the app keeps its normal nav rather than hiding it
 * on a failed request.
 */
export function useDisabledPluginNavPaths(): Set<string> {
  const { data } = usePlugins();
  return useMemo(
    () =>
      new Set(
        (data ?? [])
          .filter((plugin) => !plugin.enabled)
          .flatMap((plugin) => plugin.nav.map((entry) => entry.path)),
      ),
    [data],
  );
}

/**
 * True unless the plugin is known to be disabled. A failed registry request
 * keeps the surface visible: the API answers 404, but the app stays whole.
 */
export function usePluginEnabled(slug: string): boolean {
  const disabled = useDisabledPluginSlugs();
  return !disabled.has(slug);
}

/** Slugs of disabled plugins, for panel-level navigation. */
export function useDisabledPluginSlugs(): Set<string> {
  const { data } = usePlugins();
  return useMemo(
    () => new Set((data ?? []).filter((plugin) => !plugin.enabled).map((plugin) => plugin.slug)),
    [data],
  );
}
