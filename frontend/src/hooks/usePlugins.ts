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

/** Slugs of disabled plugins, for panel-level navigation. */
export function useDisabledPluginSlugs(): Set<string> {
  const { data } = usePlugins();
  return useMemo(
    () => new Set((data ?? []).filter((plugin) => !plugin.enabled).map((plugin) => plugin.slug)),
    [data],
  );
}
