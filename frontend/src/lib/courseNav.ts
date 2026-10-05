import type { Location, NavigateFunction } from 'react-router-dom';

/**
 * COURSE-DETAIL-VIEW-SPEC §1: every course opens the Course Detail View as a
 * full-screen overlay that overshadows the previous screen. The overlay is
 * deep-linkable (/courses/{id}?tab=) and browser-back closes it.
 *
 * Opening a course passes the CURRENT location as `backgroundLocation` in
 * router state: the background page stays mounted (dimmed + inert) behind
 * the overlay, and closing restores it.
 */
export function openCourseDetail(
  navigate: NavigateFunction,
  courseId: number,
  backgroundLocation?: Partial<Location>,
) {
  navigate(`/courses/${courseId}`, {
    state: {
      backgroundLocation:
        backgroundLocation ??
        (typeof window !== 'undefined'
          ? {
              pathname: window.location.pathname,
              search: window.location.search,
              hash: window.location.hash,
            }
          : undefined),
    },
  });
}

/** True when the current router location carries a background screen. */
export function hasBackgroundLocation(state: unknown): boolean {
  return !!(state as { backgroundLocation?: unknown } | null)?.backgroundLocation;
}
