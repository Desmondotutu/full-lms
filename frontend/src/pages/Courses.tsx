/**
 * Course catalogue — GLOBAL-VIEWS-SPEC §4 ("Courses").
 *
 * Toolbar: view toggle (grid/list) · search · Terms dropdown · Filters
 * (all/open/closed/favorites) · items-per-page (default 50) · result count.
 * Favorites section first (star toggle persists via /courses/{id}/favorite/),
 * then Others. Closed courses: grey overlay + lock, not clickable for
 * learners. Card click opens the Course Detail View overlay (spec §4.6).
 */
import { useMemo, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { coursesApi } from '@/api/courses';
import { useTerms } from '@/hooks/useTerms';
import { useCourses, COURSES_QUERY_KEY } from '@/hooks/useCourses';
import { platformApi } from '@/api/platform';
import { useAuth } from '@/hooks/useAuth';
import { CourseForm } from '@/components/CourseForm';
import { unpackList } from '@/api/pagination';
import { CardsSkeleton } from '@/components/Skeletons';
import { openCourseDetail } from '@/lib/courseNav';
import type { CourseListEntry } from '@/types/models';
import { CourseBanner } from '@/components/CourseBanner';

type ViewMode = 'grid' | 'list';
type CourseFilter = 'all' | 'open' | 'closed' | 'favorites';

const IPP_OPTIONS = [10, 25, 50, 100];

export function Courses() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();

  const [view, setView] = useState<ViewMode>('grid');
  const [search, setSearch] = useState('');
  const [termId, setTermId] = useState('');
  const [filter, setFilter] = useState<CourseFilter>('all');
  const [perPage, setPerPage] = useState(50);
  const [page, setPage] = useState(1);
  const [showForm, setShowForm] = useState(false);

  const { courses: all, isLoading } = useCourses();

  const { terms } = useTerms();

  const { data: platformInfo } = useQuery({
    queryKey: ['platform-info'],
    queryFn: async () => {
      const res = await platformApi.info();
      return res.data;
    },
    staleTime: 5 * 60_000,
  });

  // Server-decided, not role-string-matched: catalogue authority belongs to
  // any system role that owns the catalogue (institution_admin, course_admin,
  // training_coordinator, ...) or to an instructor when the deployment opted in.
  // Deriving it here from `user.role` duplicated that rule in the SPA and
  // silently excluded the newer roles. Falling back to the old expression
  // keeps the button working against an older /platform-info response.
  const canCreateCourse =
    platformInfo?.permissions?.can_create_courses ??
    (user?.role === 'institution_admin' ||
      (user?.role === 'instructor' && platformInfo?.features?.allow_instructor_course_creation === true));
  // `observer` was retired into `guest` (docs/role_extract_for_reference.txt
  // Part VII), so the learner test has to name the live slug.
  const isLearner = user?.role === 'student' || user?.role === 'guest';

  const favorite = useMutation({
    mutationFn: ({ course, next }: { course: CourseListEntry; next: boolean }) =>
      next ? coursesApi.favorite(course.id) : coursesApi.unfavorite(course.id),
    // 2.2 — optimistic star: flip `favorited` in the shared cache before the
    // round-trip so the star fills instantly, then roll the snapshot back on
    // error instead of leaving a star that never reached the server.
    onMutate: async ({ course, next }) => {
      await queryClient.cancelQueries({ queryKey: COURSES_QUERY_KEY });
      const previous = queryClient.getQueryData(COURSES_QUERY_KEY);
      queryClient.setQueryData(COURSES_QUERY_KEY, (old: any) => {
        if (!old) return old;
        const flip = (c: CourseListEntry) =>
          c.id === course.id ? { ...c, favorited: next } : c;
        return Array.isArray(old)
          ? old.map(flip)
          : { ...old, results: (old.results ?? []).map(flip) };
      });
      return { previous };
    },
    onError: (_err, _vars, context) => {
      if (context?.previous !== undefined) {
        queryClient.setQueryData(COURSES_QUERY_KEY, context.previous);
      }
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: COURSES_QUERY_KEY }),
  });

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return all.filter((c) => {
      if (q && !(`${c.code} ${c.title}`.toLowerCase().includes(q))) return false;
      if (filter === 'favorites' && !c.favorited) return false;
      if (filter === 'open' && !courseIsOpen(c)) return false;
      if (filter === 'closed' && courseIsOpen(c)) return false;
      return true;
    });
  }, [all, search, filter]);

  // §4.7 — the Terms filter composes with search/filters; it operates on
  // offerings, so map offering→course for the selected term.
  const { data: offeringListResp } = useQuery({
    queryKey: ['offerings', 'catalogue'],
    queryFn: async () => {
      const { offeringsApi } = await import('@/api/courses');
      const res = await offeringsApi.list({ page_size: '500' });
      return res.data;
    },
  });
  const offeringList = unpackList<{ id: number; course: number; term: number }>(offeringListResp) ?? [];

  const termFiltered = useMemo(() => {
    if (!termId) return filtered;
    const courseIds = new Set(
      offeringList.filter((o) => String(o.term) === termId).map((o) => o.course),
    );
    return filtered.filter((c) => courseIds.has(c.id));
  }, [filtered, termId, offeringList]);

  const totalPages = Math.max(1, Math.ceil(termFiltered.length / perPage));
  const safePage = Math.min(page, totalPages);
  const pageItems = termFiltered.slice((safePage - 1) * perPage, safePage * perPage);
  const pageFavorites = pageItems.filter((c) => c.favorited);
  const pageOthers = pageItems.filter((c) => !c.favorited);

  const openCourse = (course: CourseListEntry) => {
    if (isLearner && !courseIsOpen(course)) return;
    openCourseDetail(navigate, course.id, location);
  };

  const toggleFavorite = (course: CourseListEntry) => {
    favorite.mutate({ course, next: !course.favorited });
  };

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-bold text-neutral-900">{t('catalogue.title')}</h1>
          <p className="text-sm text-neutral-500 mt-1">{t('catalogue.subtitle')}</p>
        </div>
        {canCreateCourse && (
          <button
            onClick={() => setShowForm(true)}
            className="bg-primary-600 text-white px-4 py-2 rounded-md text-sm font-medium hover:bg-primary-700 transition-colors"
          >
            + {t('catalogue.newCourse')}
          </button>
        )}
      </div>

      {/* §4.2 toolbar */}
      <div className="flex flex-wrap items-center gap-2 mb-4">
        <div className="flex rounded-md border border-neutral-300 overflow-hidden" role="group" aria-label={t('catalogue.viewGrid')}>
          <button
            onClick={() => setView('grid')}
            aria-pressed={view === 'grid'}
            title={t('catalogue.viewGrid')}
            className={`px-2.5 py-2 ${view === 'grid' ? 'bg-primary-600 text-white' : 'bg-white text-neutral-500 hover:bg-neutral-50'}`}
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2V6zM14 6a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2h-2a2 2 0 01-2-2V6zM4 16a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2v-2zM14 16a2 2 0 012-2h2a2 2 0 012 2v2a2 2 0 01-2 2h-2a2 2 0 01-2-2v-2z" />
            </svg>
          </button>
          <button
            onClick={() => setView('list')}
            aria-pressed={view === 'list'}
            title={t('catalogue.viewList')}
            className={`px-2.5 py-2 ${view === 'list' ? 'bg-primary-600 text-white' : 'bg-white text-neutral-500 hover:bg-neutral-50'}`}
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 10h16M4 14h16M4 18h16" />
            </svg>
          </button>
        </div>

        <label htmlFor="catalogue-search" className="sr-only">{t('catalogue.searchPlaceholder')}</label>
        <input
          id="catalogue-search"
          type="search"
          value={search}
          onChange={(e) => { setSearch(e.target.value); setPage(1); }}
          placeholder={t('catalogue.searchPlaceholder')}
          className="input h-9 w-52"
        />

        <label htmlFor="catalogue-terms" className="sr-only">{t('catalogue.allTerms')}</label>
        <select
          id="catalogue-terms"
          value={termId}
          onChange={(e) => { setTermId(e.target.value); setPage(1); }}
          className="input h-9 w-40"
        >
          <option value="">{t('catalogue.allTerms')}</option>
          {terms.map((tm) => (
            <option key={tm.id} value={String(tm.id)}>{tm.name}</option>
          ))}
        </select>

        <label htmlFor="catalogue-filter" className="sr-only">{t('catalogue.filters')}</label>
        <select
          id="catalogue-filter"
          value={filter}
          onChange={(e) => { setFilter(e.target.value as CourseFilter); setPage(1); }}
          className="input h-9 w-40"
        >
          <option value="all">{t('catalogue.filterAll')}</option>
          <option value="open">{t('catalogue.filterOpen')}</option>
          <option value="closed">{t('catalogue.filterClosed')}</option>
          <option value="favorites">{t('catalogue.filterFavorites')}</option>
        </select>

        <label htmlFor="catalogue-ipp" className="sr-only">{t('catalogue.itemsPerPage')}</label>
        <select
          id="catalogue-ipp"
          value={perPage}
          onChange={(e) => { setPerPage(Number(e.target.value)); setPage(1); }}
          className="input h-9 w-28"
        >
          {IPP_OPTIONS.map((n) => (
            <option key={n} value={n}>{n} / page</option>
          ))}
        </select>

        <span className="text-sm text-neutral-500 ms-auto" aria-live="polite">
          {t('catalogue.results', { count: termFiltered.length })}
        </span>
      </div>

      {isLoading ? (
        <CardsSkeleton count={6} />
      ) : termFiltered.length === 0 ? (
        <div className="p-8 text-center bg-white rounded-lg border border-neutral-200">
          <p className="text-sm text-neutral-500">{t('catalogue.empty')}</p>
        </div>
      ) : view === 'grid' ? (
        <div className="space-y-8">
          {pageFavorites.length > 0 && (
            <CatalogueSection title={t('catalogue.favorites')}>
              {pageFavorites.map((c) => (
                <CourseCard key={c.id} course={c} onOpen={openCourse} onToggleFavorite={toggleFavorite} busy={favorite.isPending} isLearner={!!isLearner} />
              ))}
            </CatalogueSection>
          )}
          <CatalogueSection title={pageFavorites.length > 0 ? t('catalogue.others') : undefined}>
            {pageOthers.map((c) => (
              <CourseCard key={c.id} course={c} onOpen={openCourse} onToggleFavorite={toggleFavorite} busy={favorite.isPending} isLearner={!!isLearner} />
            ))}
          </CatalogueSection>
        </div>
      ) : (
        <div className="bg-white rounded-lg border border-neutral-200 overflow-hidden">
          <table className="w-full">
            <thead className="bg-neutral-50 border-b border-neutral-200">
              <tr>
                <th className="text-start px-4 py-3 text-xs font-medium text-neutral-500 uppercase w-10">
                  <span className="sr-only">{t('catalogue.favorite')}</span>
                </th>
                <th className="text-start px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Course</th>
                <th className="text-start px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Status</th>
                <th className="text-start px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Department</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100">
              {pageFavorites.map((c) => (
                <CourseRow key={c.id} course={c} onOpen={openCourse} onToggleFavorite={toggleFavorite} busy={favorite.isPending} isLearner={!!isLearner} />
              ))}
              {pageOthers.map((c) => (
                <CourseRow key={c.id} course={c} onOpen={openCourse} onToggleFavorite={toggleFavorite} busy={favorite.isPending} isLearner={!!isLearner} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {totalPages > 1 && (
        <div className="flex items-center justify-between mt-4 text-sm text-neutral-500">
          <span>{t('catalogue.results', { count: termFiltered.length })}</span>
          <div className="flex items-center gap-2">
            <button
              disabled={safePage <= 1}
              onClick={() => setPage((p) => p - 1)}
              className="px-3 py-1 border border-neutral-300 rounded-md disabled:opacity-50 hover:bg-neutral-50"
            >
              {t('common.previous')}
            </button>
            <span>Page {safePage} of {totalPages}</span>
            <button
              disabled={safePage >= totalPages}
              onClick={() => setPage((p) => p + 1)}
              className="px-3 py-1 border border-neutral-300 rounded-md disabled:opacity-50 hover:bg-neutral-50"
            >
              {t('common.next')}
            </button>
          </div>
        </div>
      )}

      <CourseForm open={showForm} onClose={() => setShowForm(false)} />
    </div>
  );
}

function courseIsOpen(course: CourseListEntry): boolean {
  return course.is_active;
}

function CatalogueSection({ title, children }: { title?: string; children: React.ReactNode }) {
  return (
    <section>
      {title && <h2 className="text-sm font-semibold text-neutral-700 mb-2">{title}</h2>}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
        {children}
      </div>
    </section>
  );
}

function StarButton({
  favorited,
  onClick,
  busy,
}: {
  favorited?: boolean;
  onClick: () => void;
  busy: boolean;
}) {
  const { t } = useTranslation();
  return (
    <button
      onClick={(e) => { e.stopPropagation(); onClick(); }}
      disabled={busy}
      aria-pressed={!!favorited}
      aria-label={favorited ? t('catalogue.unfavorite') : t('catalogue.favorite')}
      title={favorited ? t('catalogue.unfavorite') : t('catalogue.favorite')}
      className="p-1.5 rounded-full hover:bg-black/10 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
    >
      <svg
        className={`w-4 h-4 ${favorited ? 'text-amber-300' : 'text-white/70'}`}
        fill={favorited ? 'currentColor' : 'none'}
        stroke="currentColor"
        viewBox="0 0 24 24"
        aria-hidden="true"
      >
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M11.48 3.5a.562.562 0 011.04 0l2.125 5.111a.563.563 0 00.475.345l5.518.442c.499.04.701.663.321.988l-4.204 3.602a.563.563 0 00-.182.557l1.285 5.385a.562.562 0 01-.84.61l-4.725-2.885a.563.563 0 00-.586 0L6.982 20.54a.562.562 0 01-.84-.61l1.285-5.386a.562.562 0 00-.182-.557l-4.204-3.602a.562.562 0 01.321-.988l5.518-.442a.563.563 0 00.475-.345L11.48 3.5z" />
      </svg>
    </button>
  );
}

function CourseCard({
  course,
  onOpen,
  onToggleFavorite,
  busy,
  isLearner,
}: {
  course: CourseListEntry;
  onOpen: (course: CourseListEntry) => void;
  onToggleFavorite: (course: CourseListEntry) => void;
  busy: boolean;
  isLearner: boolean;
}) {
  const { t } = useTranslation();
  const open = courseIsOpen(course);
  const clickable = open || !isLearner;

  // The card is a container, not a button: its star and quick-facts buttons
  // live inside it, and nested interactive controls are an axe violation.
  // The title button is the only control that opens the course, and its
  // ::after layer covers the card (stretched link), so a click anywhere on
  // the card body opens the course. The small buttons sit above that layer.
  return (
    <div
      className={`relative bg-white border border-neutral-200 rounded-lg overflow-hidden flex flex-col ${
        clickable ? 'cursor-pointer hover:border-primary-300 hover:shadow-sm transition-all' : 'cursor-not-allowed'
      }`}
    >
      {/* §4.5 — banner or grey lock overlay for closed courses */}
      {/* The star button sits beside the banner, not inside it: a role="img"
          makes its children presentational, and a button inside one is an
          axe nested-interactive violation. */}
      <div className="relative">
        <div
          role="img"
          aria-label={course.banner_is_decorative ? undefined : (course.banner_alt_text || course.title)}
          aria-hidden={course.banner_is_decorative || undefined}
          className="h-28 bg-gradient-to-br from-primary-800 via-primary-600 to-indigo-500"
          style={
            course.banner_image
              ? {
                  backgroundImage: `linear-gradient(to right, rgba(0,0,0,0.35), rgba(0,0,0,0.1)), url(${course.banner_image})`,
                  backgroundSize: 'cover',
                  backgroundPosition: 'center',
                }
              : undefined
          }
        >
          {!open && (
            <div className="absolute inset-0 bg-neutral-500/70 flex flex-col items-center justify-center text-white">
              <svg className="w-6 h-6 mb-1" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M16.5 10.5V6.75a4.5 4.5 0 10-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 002.25-2.25v-6.75a2.25 2.25 0 00-2.25-2.25H6.75a2.25 2.25 0 00-2.25 2.25v6.75a2.25 2.25 0 002.25 2.25z" />
              </svg>
              <span className="text-xs font-semibold uppercase tracking-wide">{t('catalogue.closed')}</span>
            </div>
          )}
          {open && (
            <span className="absolute bottom-2 start-3 text-[10px] font-semibold uppercase tracking-wide text-white/90">
              {t('catalogue.open')}
            </span>
          )}
        </div>
        <div className="absolute top-2 end-2 z-10">
          <StarButton favorited={course.favorited} onClick={() => onToggleFavorite(course)} busy={busy} />
        </div>
      </div>

      <div className="p-3 flex-1 flex flex-col">
        <span className="text-xs font-medium text-primary-700">{course.code}</span>
        <h3 className="text-sm font-semibold text-neutral-900 mt-0.5">
          <button
            type="button"
            onClick={() => onOpen(course)}
            disabled={!clickable}
            className={`block w-full text-start line-clamp-2 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 rounded disabled:cursor-not-allowed ${
              clickable ? "after:content-[''] after:absolute after:inset-0" : ''
            }`}
          >
            {course.title}
          </button>
        </h3>
        <p className="text-xs text-neutral-500 mt-1">
          {course.department_name || course.institution_name} · {course.credits} {t('common.credits')}
        </p>
        <div className="mt-auto pt-2 flex items-center justify-between">
          <span className="text-xs text-neutral-400">#{course.id}</span>
          <button
            onClick={(e) => { e.stopPropagation(); onToggleFavorite(course); }}
            className="relative z-10 p-1 rounded text-neutral-300 hover:text-neutral-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
            aria-label={t('catalogue.quickFacts')}
            title={t('catalogue.quickFacts')}
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M11.25 11.25l.041-.02a.75.75 0 011.063.852l-.708 2.836a.75.75 0 001.063.853l.041-.021M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9-3.75h.008v.008H12V8.25z" />
            </svg>
          </button>
        </div>
      </div>
    </div>
  );
}

function CourseRow({
  course,
  onOpen,
  onToggleFavorite,
  busy,
  isLearner,
}: {
  course: CourseListEntry;
  onOpen: (course: CourseListEntry) => void;
  onToggleFavorite: (course: CourseListEntry) => void;
  busy: boolean;
  isLearner: boolean;
}) {
  const { t } = useTranslation();
  const open = courseIsOpen(course);
  const clickable = open || !isLearner;

  return (
    <tr
      onClick={() => clickable && onOpen(course)}
      className={`transition-colors ${clickable ? 'hover:bg-neutral-50 cursor-pointer' : 'cursor-not-allowed'}`}
    >
      <td className="px-4 py-3">
        <StarButton favorited={course.favorited} onClick={() => onToggleFavorite(course)} busy={busy} />
      </td>
      <td className="px-4 py-3">
        <div className="flex items-center gap-3 min-w-0">
          {/* The same banner, at thumbnail size, beside the course name. */}
          <CourseBanner
            image={course.banner_image}
            alt={course.banner_alt_text}
            decorative={course.banner_is_decorative}
            heightClass="h-10"
            className="!w-16 shrink-0 rounded"
          />
          <div className="min-w-0">
            <span className="text-sm font-medium text-primary-700">{course.code}</span>
            <span className="text-sm text-neutral-900 ms-3">{course.title}</span>
          </div>
        </div>
      </td>
      <td className="px-4 py-3">
        <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${open ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'}`}>
          {open ? t('catalogue.open') : t('catalogue.closed')}
        </span>
      </td>
      <td className="px-4 py-3 text-sm text-neutral-500">
        {course.department_name || course.institution_name}
      </td>
    </tr>
  );
}
