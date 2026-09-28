# AviatoLMS Frontend -- WCAG 2.2 AA Accessibility Audit

**Date:** 2026-07-19
**Scope:** All pages and shared components in `frontend/src/`
**Target:** WCAG 2.2 Level AA
**Methodology:** Manual code review of every page and component against the WCAG 2.2 success criteria, informed by concrete patterns found in the codebase.

---

## 1. Audit Scope

### Pages

| Page | File | Status | Key Gaps |
|---|---|---|---|
| Login | `src/pages/Login.tsx` | Partial | Error message not announced to screen readers; no autocomplete attributes |
| Dashboard | `src/pages/Dashboard.tsx` | Partial | Color-only capacity bars; hidden `<a>` elements for downloads have no keyboard affordance; emoji icons lack text alternatives |
| Courses | `src/pages/Courses.tsx` | Fail | Clickable `<tr>` rows not keyboard accessible; emoji for "+ New Course"; table lacks `<caption>` |
| CourseDetail | `src/pages/CourseDetail.tsx` | Partial | Tabs use color-only active indicator; expand/collapse SVGs lack accessible names; clickable module rows not keyboard accessible |
| Enrollments | `src/pages/Enrollments.tsx` | Partial | Tabs use color-only; status badges rely partly on color; emoji ✕ on dismiss buttons |
| Gradebook | `src/pages/Gradebook.tsx` | Fail | Scoring grid `<input>` elements have no accessible labels; color-only capacity bar; emoji ✕ dismiss |
| Announcements | `src/pages/Announcements.tsx` | Partial | Emoji in scope badges ("Pinned"); delete uses `confirm()` (acceptable); no accessible name on close button SVG |
| SRS Practice | `src/pages/SRSPractice.tsx` | Fail | Flashcard div uses `onClick` with no keyboard role; rating buttons only convey meaning through color; CEFR badges use color as primary differentiator |
| Diagnostics | `src/pages/Diagnostics.tsx` | Partial | Weakness badges rely on color (red/orange); tables lack accessible structure |
| Analytics | `src/pages/Analytics.tsx` | Partial | Tabs use color-only active indicator; chart areas have no accessible text alternatives |
| AI Infrastructure | `src/pages/AIInfrastructure.tsx` | Partial | Tabs use color-only; tab bar scrolls horizontally but not announced |
| Profile | `src/pages/Profile.tsx` | Pass | Semantically reasonable; minor: emoji ✓ for saved confirmation |
| SpeakingTest | `src/pages/SpeakingTest.tsx` | Fail | Countdown timer not announced to screen readers; `useState` used as interval setup (likely a bug -- the interval setup is inside `useState` initializer, not `useEffect`); progress bars lack accessible names |

### Components

| Component | File | Status | Key Gaps |
|---|---|---|---|
| AudioRecorder | `src/components/AudioRecorder.tsx` | Partial | Buttons lack accessible names (pulsing dot has no alt); progress bars lack `role="progressbar"`; states not announced via live region; browser compatibility note has no semantic role |
| Modal | `src/components/Modal.tsx` | Fail | No `role="dialog"`; no `aria-modal`; no `aria-labelledby`; no focus trapping; close button SVG has no accessible name; overlay click handler has no role="presentation" guard |
| Sidebar | `src/components/layout/Sidebar.tsx` | Fail | Emoji used as standalone navigation icons with no accessible text alternative; no `<nav>` landmark `aria-label` |
| Header | `src/components/layout/Header.tsx` | Partial | Notification bell has `aria-label` (good); user menu button lacks accessible name; user menu dropdown items are plain buttons with no role structure; notification count badge not announced |
| Footer | `src/components/layout/Footer.tsx` | Pass | Simple, semantic |
| ErrorBoundary | `src/components/ErrorBoundary.tsx` | Partial | Emoji ⚠ has no text alternative; no `role="alert"` on error container; "Try Again" button focusable after render is acceptable |
| RoleGuard | `src/components/RoleGuard.tsx` | Pass | Simple conditional render -- no interactive elements |
| Skeletons | `src/components/Skeletons.tsx` | Partial | Animated pulse on placeholder divs has no `aria-hidden`; no `aria-busy` on loading containers |
| CourseForm | `src/components/CourseForm.tsx` | Partial | `Field` component wraps `<label>` around input (good); error messages lack `role="alert"`; disabled submit button text contrast is borderline |

### Status Summary

| Status | Count |
|---|---|
| Pass | 3 |
| Partial | 11 |
| Fail | 5 |
| **Total** | **19** |

---

## 2. WCAG 2.2 AA Checklist

### Perceivable

#### 1.1.1 Non-text Content (Level A)

**Current state:** FAIL. Emoji characters are used extensively as the only content for icons:
- Sidebar navigation: `📊`, `📚`, `📝`, `📈`, `🃏`, `🔬`, `🤖`, `📢`, `🗂️`, `📤`, `⚙️` (`Sidebar.tsx:12-23`)
- StudentLearning type icons: `📄`, `🎬`, `🔗`, `📎`, `✏️` (`StudentLearning.tsx:122-128`)
- ErrorBoundary warning: `⚠` (`ErrorBoundary.tsx:34`)
- Toast close button: `✕` (`useToast.tsx:73`)
- SRS Practice deck type badge has no icon text alternative
- AudioRecorder uses `✓` checkmark for "Recording saved" state (`AudioRecorder.tsx:227`)
- Announcements uses `📌` for pinned badge (`Announcements.tsx:96`)
- Student Dashboard uses `⚠` for deadline warnings (`Dashboard.tsx:248`)
- SpeakingTest "start" prompt has no icon but uses a full-screen layout

**Fixes:**
1. Replace emoji with actual SVG icons that include `<title>` elements or `aria-label`.
2. For the Sidebar, wrap emoji in `<span aria-hidden="true">` and add visually-hidden text:
```tsx
// Before (Sidebar.tsx:11-23)
{ to: '/', label: 'Dashboard', icon: '📊' },

// In render (Sidebar.tsx:65):
<span className="w-5 text-center">{item.icon}</span>

// After
<span className="w-5 text-center" aria-hidden="true">{item.icon}</span>
// The {item.label} text already provides the accessible name
```
3. For the toast close button (`useToast.tsx:69-74`):
```tsx
// Before
<button onClick={() => onDismiss(t.id)} className="...">✕</button>

// After
<button onClick={() => onDismiss(t.id)} className="..." aria-label="Dismiss notification">
  <span aria-hidden="true">✕</span>
</button>
```
4. For ErrorBoundary (`ErrorBoundary.tsx:34`):
```tsx
// Before
<div className="text-4xl mb-4">⚠</div>

// After
<div className="text-4xl mb-4" aria-hidden="true">⚠</div>
{/* The heading "Something went wrong" already conveys the meaning */}
```

#### 1.2.1 Audio-only and Video-only (Prerecorded) (Level A)

**Current state:** FAIL (partial). The AudioRecorder component records student speech but provides no mechanism for transcripts. The SpeakingTest page (`SpeakingTest.tsx`) uses audio recording for assessment.

**Impact:** Students with hearing impairments cannot access their own recorded responses. Instructors reviewing student recordings have no text alternative.

**Fix:**
1. Display the prompt text as a persistent element during recording playback so the student knows what they responded to.
2. If the backend provides transcription (likely in the AI pipeline), surface the transcript alongside the audio recording in the UI.
3. Add a brief note explaining that auto-generated transcripts will be available after processing:
```tsx
// In AudioRecorder.tsx, add after the recording state display:
{(state === 'processing' || state === 'done') && (
  <p className="text-xs text-neutral-500 mt-2">
    A transcript of your recording will be available shortly after processing.
  </p>
)}
```

#### 1.3.1 Info and Relationships (Level A)

**Current state:** PARTIAL. Several structural issues found:

1. **No `<caption>` on tables** -- All data tables (`Courses.tsx:56-85`, `Enrollments.tsx:173-207`, `Gradebook.tsx:225-298`) use `<table>` but lack `<caption>` elements. Tables are not identified to screen readers.

2. **Gradebook scoring grid inputs have no labels** (`Gradebook.tsx:261-284`) -- Each score input in the grid has no `<label>` association. The column header provides visual context but is not programmatically linked:
```tsx
// Before (Gradebook.tsx:261-284)
<input
  type="text"
  className={...}
  value={displayVal}
  onChange={...}
  placeholder="—"
/>

// After
<input
  type="text"
  aria-label={`${student.name} - ${component.name} score`}
  className={...}
  value={displayVal}
  onChange={...}
  placeholder="—"
/>
```

3. **SpeakerTest `useState` interval bug** (`SpeakingTest.tsx:128-140`) -- The interval setup is inside `useState()` instead of `useEffect()`. This is an anti-pattern that may cause the timer to restart on every re-render:
```tsx
// Before (SpeakingTest.tsx:128)
useState(() => {
  const interval = setInterval(() => { ... }, 1000);
  return () => clearInterval(interval);
});

// After
useEffect(() => {
  const interval = setInterval(() => { ... }, 1000);
  return () => clearInterval(interval);
}, [prompt.preparation_seconds]);
```

4. **Tabs lack ARIA roles** -- All tab implementations (`CourseDetail.tsx:108-122`, `Enrollments.tsx:94-108`, `Gradebook.tsx:92-106`, `Analytics.tsx:24-38`, `AIInfrastructure.tsx:37-45`) use plain `<button>` elements without `role="tablist"`, `role="tab"`, `aria-selected`, or `aria-controls`:
```tsx
// Before (CourseDetail.tsx:108-122)
<div className="flex gap-0 border-b border-neutral-200 mb-6">
  {(['modules', 'offerings', 'details'] as Tab[]).map((t) => (
    <button key={t} onClick={() => setTab(t)} className={...}>
      {t}
    </button>
  ))}
</div>

// After
<div role="tablist" className="flex gap-0 border-b border-neutral-200 mb-6">
  {(['modules', 'offerings', 'details'] as Tab[]).map((t) => (
    <button
      key={t}
      role="tab"
      aria-selected={tab === t}
      aria-controls={`tabpanel-${t}`}
      onClick={() => setTab(t)}
      className={...}
    >
      {t}
    </button>
  ))}
</div>
```
And wrap each tab content area with `role="tabpanel" aria-labelledby={...}`.

5. **`<dl>` lists in Profile and CourseDetail use correct semantics** (`Profile.tsx:94-99`, `CourseDetail.tsx:152-158`) -- Good pattern.

#### 1.4.1 Use of Color (Level A)

**Current state:** FAIL. Several patterns rely on color as the only differentiator:

1. **CapacityBar relies solely on color** (`Dashboard.tsx:328-339`, `CourseDetail.tsx:759-776`):
```tsx
const color = pct >= 0.9 ? 'bg-red-500' : pct >= 0.7 ? 'bg-yellow-500' : 'bg-green-500';
```
A user who cannot distinguish red/yellow/green has no way to distinguish capacity states.

2. **Tab active state uses color-only** (border-bottom color change on all tab implementations). The bold text slightly helps but border color is the primary indicator.

3. **SRS flashcard rating buttons** (`SRSPractice.tsx:327-346`) use color gradients (red -> orange -> yellow -> lime -> green -> emerald) as the primary differentiator. The numeric labels (0-5) are present but the color encoding provides the primary quick-scan visual cue.

4. **Status badges** partially rely on color (green=active, red=dropped, yellow=pending, etc.) but they DO include text labels, which partially mitigates the issue.

**Fixes:**
1. For CapacityBar, add a text label or icon alongside the color:
```tsx
// Before (Dashboard.tsx:328-339)
const color = pct >= 0.9 ? 'bg-red-500' : pct >= 0.7 ? 'bg-yellow-500' : 'bg-green-500';

// After
const color = pct >= 0.9 ? 'bg-red-500' : pct >= 0.7 ? 'bg-yellow-500' : 'bg-green-500';
const label = pct >= 0.9 ? 'Near capacity' : pct >= 0.7 ? 'Filling up' : 'Available';

return (
  <div className="flex items-center gap-2">
    <div className="flex-1 h-1.5 bg-neutral-200 rounded-full overflow-hidden">
      <div className={`h-full rounded-full transition-all ${color}`} style={{ width: `${Math.min(pct * 100, 100)}%` }} />
    </div>
    <span className="text-xs text-neutral-500 tabular-nums">{count}/{capacity}</span>
    <span className="sr-only">{label}</span>
  </div>
);
```

2. For tabs, add an icon or text indicator alongside the color change:
```tsx
// Add aria-selected which screen readers will announce
<button role="tab" aria-selected={tab === t}>...</button>
```

3. For SRS rating buttons, the numeric labels (0-5) already provide a non-color differentiator. Add a text label for screen readers:
```tsx
// Ensure the label text is read
<button aria-label={`Rate ${q}: ${label.replace('\n', ', ')}`} ...>
```

Consider adding a `.sr-only` utility class to your Tailwind config:
```css
/* In index.css */
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border-width: 0;
}
```

#### 1.4.3 Contrast (Minimum) (Level AA)

**Current state:** FAIL. Systematic low-contrast patterns throughout:

| Element | Foreground | Background | Ratio | Pass 4.5:1? |
|---|---|---|---|---|
| Footer text | `neutral-400` (#a3a3a3) | white (#ffffff) | 2.94:1 | FAIL |
| Placeholder text | `neutral-400` (#a3a3a3) | white (#ffffff) | 2.94:1 | FAIL |
| Secondary info text | `neutral-400` (#a3a3a3) | neutral-50 (#fafafa) | 2.85:1 | FAIL |
| Disabled button opacity-50 | `primary-600` at 50% | white | ~2.5:1 | Exempt (disabled) |
| Text muted | `neutral-500` (#737373) | neutral-50 (#fafafa) | ~4.4:1 | BORDERLINE |
| red-600 text on red-50 bg | #dc2626 | #fef2f2 | ~4.6:1 | PASS |
| green-700 on green-50 | #15803d | #f0fdf4 | ~5.2:1 | PASS |
| primary-700 on white | #1d4ed8 | #ffffff | 4.9:1 | PASS |

**Key finding:** `neutral-400` (#a3a3a3) is used in at least 40+ locations across the codebase and **fails 4.5:1 on all backgrounds** (white, neutral-50, neutral-100). This is the most pervasive contrast violation.

**Affected locations (non-exhaustive):**
- `Footer.tsx:4` -- copyright text
- `Sidebar.tsx:63` -- `text-neutral-600` hover fallback is acceptable at 5.4:1
- `AudioRecorder.tsx:280` -- browser compatibility note
- `AudioRecorder.tsx:206` -- timer max label
- `Dashboard.tsx:82,87,89,100,108` -- secondary text on dashboard cards
- `SRSPractice.tsx:293` -- "Tap to reveal answer" hint
- `StudentLearning.tsx:2` -- "Continue where you left off" paragraph
- `Announcements.tsx:116-121` -- author/date metadata
- All placeholder texts via `.input` class use `placeholder:text-neutral-400`
- All `text-xs text-neutral-400` patterns across every page

**Fix:**
Replace `neutral-400` (#a3a3a3) with a darker shade that passes 4.5:1 on white. The simplest change is to use `neutral-500` (#737373) for all text that needs to be de-emphasized, which achieves 4.6:1 on white. In `index.css`:
```css
/* Add to your component layer or as a utility */
.text-muted {
  @apply text-neutral-500;  /* #737373 = 4.6:1 on white */
}
```
Then globally replace `text-neutral-400` with `text-neutral-500` for text content (retain `neutral-400` only for decorative borders and backgrounds, which are exempt).

For placeholder text specifically:
```css
.input {
  @apply ... placeholder:text-neutral-500;  /* was placeholder:text-neutral-400 */
}
```

#### 1.4.4 Resize Text (Level AA)

**Current state:** PASS (no known issues). The application uses Tailwind with rem-based spacing, which is inherently zoom-friendly. No fixed pixel widths block 200% resize.

**Recommendation:** Verify on a real browser at 200% zoom that no content is cut off, particularly:
- The gradebook scoring grid with its horizontal scroll
- The sidebar + main content layout at narrow widths

#### 1.4.10 Reflow (Level AA)

**Current state:** PARTIAL. The layout uses `ml-64` (256px sidebar) in `AppLayout.tsx:18` which, combined with viewport width, means the main content area may require horizontal scrolling at 320px. The gradebook scoring grid (`Gradebook.tsx:224`) uses `min-w-[600px]` with `overflow-x-auto` -- this is acceptable for complex data tables per WCAG's data table exception, but should be verified.

**Fix:**
1. Consider a hamburger menu / collapsible sidebar for mobile/small viewports.
2. Add `overflow-x-auto` wrappers on all wide tables to ensure they scroll independently rather than forcing page-level horizontal scroll.

#### 1.4.11 Non-text Contrast (Level AA)

**Current state:** PARTIAL.

1. **Focus indicators:** The `.input` class (`index.css:37-41`) uses `focus:ring-1 focus:ring-primary-500` which is a 1px blue ring. This is subtle and may not meet 3:1 against all backgrounds. Tailwind's default ring is borderline.

2. **Disabled button borders** use `opacity-50` which reduces contrast below 3:1.

3. **Tab active indicator** uses `border-primary-600` (#2563eb) at 2px against white (4.6:1 against white for the border -- borderline for thin lines).

**Fix for focus indicators:**
```css
/* Strengthen focus indicators globally */
*:focus-visible {
  outline: 2px solid #2563eb;
  outline-offset: 2px;
}
```

---

### Operable

#### 2.1.1 Keyboard (Level A)

**Current state:** FAIL. Several interactive elements are not keyboard accessible:

1. **Clickable table rows** (`Courses.tsx:68-71`, `Enrollments.tsx:185`): Table rows have `onClick` and `className="cursor-pointer"` but no keyboard handler and no `tabIndex`:
```tsx
// Before (Courses.tsx:68-71)
<tr key={course.id} onClick={() => navigate(`/courses/${course.id}`)}
    className="hover:bg-neutral-50 transition-colors cursor-pointer">

// After
<tr key={course.id}
    onClick={() => navigate(`/courses/${course.id}`)}
    onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); navigate(`/courses/${course.id}`); } }}
    tabIndex={0}
    role="link"
    className="hover:bg-neutral-50 transition-colors cursor-pointer focus:outline-none focus:ring-2 focus:ring-inset focus:ring-primary-500">
```
**Better approach:** Add a proper `<a>` or `<button>` inside a `<td>` instead of making the row itself clickable.

2. **Flashcard flip** (`SRSPractice.tsx:284`): The card flip uses `onClick` on a `<div>` with no keyboard support:
```tsx
// Before (SRSPractice.tsx:284-290)
<div onClick={() => !flipped && setFlipped(true)}
     className="relative cursor-pointer select-none ...">

// After
<div
  role="button"
  tabIndex={0}
  onClick={() => !flipped && setFlipped(true)}
  onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setFlipped(true); } }}
  aria-label={flipped ? 'Card answer revealed' : 'Tap or press Enter to reveal answer'}
  className="relative cursor-pointer select-none ...">
```

3. **Header user menu** (`Header.tsx:87-97`): The user menu button has no `aria-expanded` or `aria-haspopup`:
```tsx
<button
  onClick={() => setOpen(!open)}
  aria-expanded={open}
  aria-haspopup="true"
  aria-label={`User menu for ${user.first_name} ${user.last_name}`}
  className="flex items-center gap-2 hover:bg-neutral-100 rounded-lg px-2 py-1.5 transition-colors"
/>
```

4. **Notification dropdown** (`Header.tsx:218-231`): Same issue -- add `aria-expanded` and `aria-haspopup`:
```tsx
<button
  onClick={() => setOpen(!open)}
  aria-expanded={open}
  aria-haspopup="true"
  className="relative p-2 rounded-lg hover:bg-neutral-100 transition-colors"
  aria-label={`Notifications${unreadCount > 0 ? `, ${unreadCount} unread` : ''}`}
/>
```

5. **Sidebar external link** (`Sidebar.tsx:60`): Uses `<a>` tag (keyboard accessible -- good).

6. **Modal close button** (`Modal.tsx:39-46`): Is a `<button>` (keyboard accessible by default -- good), but focus is not moved into the modal.

#### 2.1.2 No Keyboard Trap (Level A)

**Current state:** FAIL. The Modal component (`Modal.tsx`) has:
- Escape key to close (line 17: `if (e.key === 'Escape') onClose()`) -- Good
- **No focus trapping** -- focus can leave the modal and go behind the overlay
- **No focus restoration** -- when the modal closes, focus is not returned to the triggering element

**Fix for Modal.tsx:**
```tsx
import { useEffect, useRef } from 'react';

export function Modal({ open, onClose, title, children }: ModalProps) {
  const overlayRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;

    // Save previous focus
    previousFocusRef.current = document.activeElement as HTMLElement;

    // Move focus into modal
    const firstFocusable = contentRef.current?.querySelector<HTMLElement>(
      'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
    );
    firstFocusable?.focus();

    // Trap focus
    function handleKey(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        onClose();
        return;
      }
      if (e.key === 'Tab') {
        const focusable = contentRef.current?.querySelectorAll<HTMLElement>(
          'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
        );
        if (!focusable || focusable.length === 0) return;

        const first = focusable[0];
        const last = focusable[focusable.length - 1];

        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    }

    document.addEventListener('keydown', handleKey);
    document.body.style.overflow = 'hidden';

    return () => {
      document.removeEventListener('keydown', handleKey);
      document.body.style.overflow = '';
      previousFocusRef.current?.focus();
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      ref={overlayRef}
      role="dialog"
      aria-modal="true"
      aria-labelledby="modal-title"
      className="fixed inset-0 z-50 flex items-start justify-center pt-[10vh] bg-black/40"
      onClick={(e) => {
        if (e.target === overlayRef.current) onClose();
      }}
    >
      <div ref={contentRef} className="bg-white rounded-xl shadow-xl w-full max-w-lg mx-4 max-h-[80vh] flex flex-col">
        <div className="flex items-center justify-between px-6 py-4 border-b border-neutral-200">
          <h2 id="modal-title" className="text-lg font-semibold text-neutral-900">{title}</h2>
          <button
            onClick={onClose}
            aria-label="Close dialog"
            className="text-neutral-400 hover:text-neutral-600 transition-colors p-1 rounded-md hover:bg-neutral-100"
          >
            <svg aria-hidden="true" className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        <div className="overflow-y-auto p-6">{children}</div>
      </div>
    </div>
  );
}
```

Additionally, the SRS CreateDeckModal has a call pattern issue (`SRSPractice.tsx:374`):
```tsx
// Before -- missing required props
<Modal onClose={onClose}>

// The Modal component requires `open`, `onClose`, and `title` props.
// This will render with missing or undefined title.
```

Also fix the SRS CreateDeckModal call to pass all required props:
```tsx
<Modal open={true} onClose={onClose} title="Create Deck">
```

#### 2.2.1 Timing Adjustable (Level A)

**Current state:** FAIL. The SpeakingTest preparation countdown (`SpeakingTest.tsx:127-140`) automatically transitions from "preparing" to "speaking" phase without user control:

1. **No option to extend** -- The countdown is hard-coded and cannot be extended by the user.
2. **No warning before transition** -- The transition from preparation to speaking is automatic with no "starting soon" announcement.
3. **No pause option** -- Once recording begins, there is no pause mechanism (the `paused` state is defined in the AudioRecorder type but never reachable from the UI).

**Fix:**
1. Add a visual and screen-reader-announced warning 5 seconds before auto-transition.
2. Add an "I need more time" button for the preparation phase.
3. Add a `role="timer"` to the countdown display with `aria-live="polite"`:
```tsx
// In SpeakingPromptCard (SpeakingTest.tsx:148-150)
<span
  role="timer"
  aria-live="polite"
  aria-label={`${prompt.preparation_seconds - prepElapsed} seconds remaining for preparation`}
  className="text-sm font-mono text-yellow-700 bg-yellow-50 px-2 py-0.5 rounded"
>
  Preparing: {prompt.preparation_seconds - prepElapsed}s
</span>
```

#### 2.3.1 Three Flashes or Below Threshold (Level A)

**Current state:** PASS. No flashing content identified. The `animate-pulse` class used for skeletons and loading states uses opacity transitions at a slow rate. The red recording dot in AudioRecorder (`animate-pulse`) is also within safe thresholds.

#### 2.4.1 Bypass Blocks (Level A)

**Current state:** FAIL. No skip-to-main-content link exists.

**Fix:** Add to `AppLayout.tsx` as the first focusable element:
```tsx
export function AppLayout() {
  const { user } = useAuth();

  return (
    <ToastProvider>
      {/* Skip link -- first focusable element */}
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-[100] focus:px-4 focus:py-2 focus:bg-primary-600 focus:text-white focus:rounded-md focus:outline-none"
      >
        Skip to main content
      </a>
      <div className="min-h-screen flex flex-col">
        <Header />
        <div className="flex flex-1 pt-14">
          <Sidebar role={user?.role || 'student'} />
          <main id="main-content" className="flex-1 ml-64">
            ...
          </main>
        </div>
      </div>
    </ToastProvider>
  );
}
```

#### 2.4.3 Focus Order (Level A)

**Current state:** PARTIAL. General DOM order is logical (header -> sidebar -> main -> footer). Specific issues:

1. **Modal focus order** -- When Modal opens, focus is not moved into it; the underlay remains tabbable.
2. **Notification/user dropdown** -- When dropdown opens, focus stays on the trigger button. Items should be focusable in order.

**Fix for dropdown:** Add `autoFocus` to first dropdown item and ensure all items are buttons (they already are in the current code).

#### 2.4.4 Link Purpose (In Context) (Level A)

**Current state:** PARTIAL.

1. **"View" links** in CourseDetail offerings (`CourseDetail.tsx:401-403`) say "View " -- the arrow is a link with accessible text "View " + right arrow unicode (which reads as "View rightwards arrow"). The context from the adjacent offering name helps but is not programmatically associated:
```tsx
// Before (CourseDetail.tsx:401-403)
<button onClick={() => onSelectOffering(off.id)}
  className="text-xs text-primary-600 hover:text-primary-700 font-medium">
  View →
</button>

// After
<button onClick={() => onSelectOffering(off.id)}
  aria-label={`View offering section ${off.section}`}
  className="text-xs text-primary-600 hover:text-primary-700 font-medium">
  View <span aria-hidden="true">&#8594;</span>
</button>
```

2. **"Back to Courses" link** (`CourseDetail.tsx:78-86`) -- Acceptable, the text clearly describes the destination.

3. **External links** in StudentLearning (`StudentLearning.tsx:183-215`) use generic text like "Open Link" or "Download / View Document" which lacks specificity:
```tsx
// Better: include the item title
aria-label={`Open ${item.title} in new tab`}
```

#### 2.4.6 Headings and Labels (Level A)

**Current state:** PASS (largely). Most pages have descriptive `<h1>`, `<h2>`, `<h3>` headings. Form labels are present via the `Field` component which wraps `<label>` around inputs.

**Minor issues:**
1. CourseForm `Field` component (`CourseForm.tsx:214-221` and duplicated in `CourseDetail.tsx:706-713`) wraps `<label>` but does not use `htmlFor` to explicitly associate the label with the input. The wrapping `<label>` around `<input>` implicitly associates them, which is valid per the HTML spec, but some older screen readers prefer explicit `htmlFor`/`id` association:
```tsx
// Optionally improve Field component
function Field({ label, htmlFor, children }: { label: string; htmlFor?: string; children: React.ReactNode }) {
  return (
    <label className="block" htmlFor={htmlFor}>
      <span className="text-sm font-medium text-neutral-700">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}
```

#### 2.4.7 Focus Visible (Level AA)

**Current state:** PARTIAL. Tailwind's `focus:ring` is applied on inputs (`.input` class in `index.css:37-41`) but is not consistently applied across all interactive elements:

1. **Buttons** use `hover:` states but no `focus-visible:` styles (e.g., Dashboard.tsx:229, all Cancel buttons).
2. **Clickable cards/rows** have no focus ring (Courses.tsx, SRSPractice.tsx deck browser).
3. **Modal overlay** is not in the focus order, but the close button inside it is.

**Fix:** Add a global focus-visible rule or audit each interactive element:
```css
/* In index.css */
@layer base {
  *:focus-visible {
    outline: 2px solid var(--color-primary-500);
    outline-offset: 2px;
    border-radius: 2px;
  }
}
```

#### 2.5.3 Label in Name (Level A)

**Current state:** PASS (largely). The visible text on buttons matches the accessible name. Checked examples:
- "Sign in" button text = accessible name (matches)
- "Cancel" button text = accessible name (matches)
- "+ New Course" = visible text matches
- Notification bell `aria-label="Notifications"` is reasonable since the visual representation is a bell icon

**Minor issue:** "Start Recording" button in AudioRecorder has a span with a pulsing dot as leading content. The accessible name should still be "Start Recording" which matches the visible text.

---

### Understandable

#### 3.2.1 On Focus (Level A)

**Current state:** PASS. No context changes occur on focus. Navigation only happens on explicit click/keypress. Dropdown menus open on click, not on focus.

#### 3.2.2 On Input (Level A)

**Current state:** PASS. Form inputs do not trigger navigation or unexpected context changes. Checkboxes and selects change local state predictably.

**One issue:** The instructor search field (`CourseDetail.tsx:660-664`) triggers a search query as the user types (after 2 characters), which could be considered a context change on input. However, the results appear as a dropdown under the input rather than navigating away -- this is acceptable per the "predictable behavior" criterion.

#### 3.3.1 Error Identification (Level A)

**Current state:** FAIL.

1. **Form validation errors are visual-only** -- Error messages appear in `bg-red-50` divs (`CourseForm.tsx:187-191`, `Enrollments.tsx:492-496`, `Announcements.tsx:293-297`, etc.) but are not programmatically associated with the errored field and are not announced to screen readers.

2. **Login error** (`Login.tsx:49-53`) -- The error message appears but has no `role="alert"`:
```tsx
// Before (Login.tsx:49-53)
{error && (
  <div className="mb-4 p-3 rounded-md bg-red-50 border border-red-200 text-sm text-red-700">
    {error}
  </div>
)}

// After
{error && (
  <div role="alert" className="mb-4 p-3 rounded-md bg-red-50 border border-red-200 text-sm text-red-700">
    {error}
  </div>
)}
```

3. **No field-level error association** -- When a required field is empty, there is no `aria-describedby` linking the error message to the input.

**Fix:**
- Add `role="alert"` to all error banners.
- For field-level errors, associate using `aria-describedby`:
```tsx
<input
  className="input"
  aria-describedby={error ? "field-error" : undefined}
  aria-invalid={!!error}
  ...
/>
{error && <p id="field-error" role="alert" className="text-sm text-red-600 mt-1">{error}</p>}
```

4. **Mutation error toast** (`useToast.tsx`) -- The toast appears at the bottom-right but is not in a live region. Add `role="status"` and `aria-live="polite"`:
```tsx
// In ToastRenderer (useToast.tsx:62)
<div
  className="fixed bottom-4 right-4 z-[100] flex flex-col gap-2 pointer-events-none"
  role="status"
  aria-live="polite"
  aria-atomic="false"
>
```

#### 3.3.2 Labels or Instructions (Level A)

**Current state:** PASS (largely). Form fields have labels. Required fields are indicated with `*` in the label text (e.g., `CourseForm.tsx:87 "Institution *"`).

**Minor improvement:** The `*` convention should be supplemented with an `aria-required` or `required` attribute:
```tsx
<Field label="Title *">
  <input className="input" value={form.title} required aria-required="true" ... />
</Field>
```

---

### Robust

#### 4.1.2 Name, Role, Value (Level A)

**Current state:** FAIL. Several custom interactive elements lack proper ARIA semantics:

1. **Modal** has no `role="dialog"`, `aria-modal`, or `aria-labelledby` (see 2.1.2 fix).

2. **Tabs** have no `role="tablist"`, `role="tab"`, `aria-selected`, `aria-controls` (see 1.3.1 fix).

3. **Flashcard flip card** has no `role="button"` or keyboard support (see 2.1.1 fix).

4. **Progress bars** throughout the app lack `role="progressbar"`, `aria-valuenow`, `aria-valuemin`, `aria-valuemax`:
   - AudioRecorder (`AudioRecorder.tsx:233-241`)
   - SpeakingTest preparation bar (`SpeakingTest.tsx:164-168`)
   - SRS Practice progress bar (`SRSPractice.tsx:275-280`)

```tsx
// Before (AudioRecorder.tsx:233-241)
<div className="h-2 bg-neutral-200 rounded-full overflow-hidden">
  <div className="h-full bg-red-500 rounded-full transition-all duration-1000"
       style={{ width: `${(elapsed / maxDurationSeconds) * 100}%` }} />
</div>

// After
<div
  role="progressbar"
  aria-valuenow={elapsed}
  aria-valuemin={0}
  aria-valuemax={maxDurationSeconds}
  aria-label={`Recording progress: ${formatTime(elapsed)} of ${formatTime(maxDurationSeconds)}`}
  className="h-2 bg-neutral-200 rounded-full overflow-hidden"
>
  <div className="h-full bg-red-500 rounded-full transition-all duration-1000"
       style={{ width: `${(elapsed / maxDurationSeconds) * 100}%` }} />
</div>
```

5. **State display in AudioRecorder** (`AudioRecorder.tsx:172-230`) -- Different visual states (idle, requesting, recording, uploading, processing, done, error) have no live region announcements. A screen reader user gets no feedback when the recorder state changes.

6. **User dropdown menu** has no `role="menu"`, `role="menuitem"` on its items.

7. **Sidebar** (`Sidebar.tsx:57`) -- `<aside>` and `<nav>` are used (good), but should add:
```tsx
<aside ...>
  <nav aria-label="Main navigation" className="flex-1 px-3 py-4 space-y-1">
```

8. **Status badges** (`Enrollments.tsx:519-536`) -- Use `aria-label` for screen readers since the class alone conveys meaning only visually:
```tsx
<span role="status" aria-label={`Status: ${status}`} className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${classes[status]}`}>
  {status}
</span>
```

#### 4.1.3 Status Messages (Level A)

**Current state:** FAIL. Several dynamic content changes are not announced:

1. **Toast notifications** (`useToast.tsx:60-79`) -- Missing `role="status"` and `aria-live` region.

2. **AudioRecorder state changes** -- When transitioning from idle -> requesting -> recording -> uploading -> processing -> done, nothing is announced.

3. **ErrorBoundary** -- When an error occurs, the error message replace the content but is not announced.

4. **Form submission states** -- When `createMutation.isPending` shows "Saving...", this loading state change is visual-only.

**Fix for toasts:**
```tsx
// In ToastRenderer (useToast.tsx:60-79)
function ToastRenderer({ toasts, onDismiss }: { toasts: Toast[]; onDismiss: (id: number) => void }) {
  return (
    <div
      className="fixed bottom-4 right-4 z-[100] flex flex-col gap-2 pointer-events-none"
      role="status"
      aria-live="polite"
      aria-atomic="false"
    >
      {toasts.map((t) => (
        <div key={t.id} className={...} role="alert">
          ...
        </div>
      ))}
    </div>
  );
}
```

**Fix for AudioRecorder state changes:**
Add a visually-hidden live region that announces state changes:
```tsx
// In AudioRecorder.tsx, add near the top of the return:
<div className="sr-only" role="status" aria-live="polite">
  {state === 'idle' && 'Ready to record.'}
  {state === 'requesting' && 'Requesting microphone access.'}
  {state === 'recording' && `Recording in progress. ${formatTime(elapsed)} elapsed.`}
  {state === 'uploading' && `Uploading audio. ${chunksSent} chunks sent.`}
  {state === 'processing' && 'Processing audio.'}
  {state === 'done' && 'Recording saved successfully.'}
  {state === 'error' && `Error: ${error}`}
</div>
```

**Fix for ErrorBoundary:**
```tsx
// In ErrorBoundary.tsx:32
<div className="min-h-[50vh] flex items-center justify-center" role="alert">
```

---

## 3. Issues Log

| ID | WCAG SC | Severity | Component | Issue | Fix | Effort |
|---|---|---|---|---|---|---|
| A01 | 1.1.1 | Critical | Sidebar | Emoji icons have no text alternative; navigation labels are partially inaccessible | Add `aria-hidden="true"` to emoji spans; nav items already have text labels | S |
| A02 | 1.1.1 | High | Modal.tsx:43 | SVG close icon has no accessible name | Add `aria-label="Close dialog"` to button, `aria-hidden="true"` to SVG | S |
| A03 | 1.1.1 | High | ErrorBoundary.tsx:34 | Warning emoji has no text alternative | Add `aria-hidden="true"` to emoji; heading already conveys context | S |
| A04 | 1.3.1 | Critical | Modal.tsx | No `role="dialog"`, `aria-modal`, `aria-labelledby`, or focus trapping | Full Modal rewrite with dialog pattern (see Section 2.1.2) | M |
| A05 | 1.3.1 | High | CourseDetail.tsx:108, Enrollments.tsx:94, Gradebook.tsx:92, Analytics.tsx:24, AIInfrastructure.tsx:37 | Tab implementations lack ARIA roles | Add `role="tablist"`, `role="tab"`, `aria-selected`, `aria-controls` to all 5 tab sets | M |
| A06 | 1.3.1 | High | Gradebook.tsx:261-284 | 20+ score input fields have no accessible labels | Add `aria-label` dynamically with student name and component name | M |
| A07 | 1.3.1 | High | SpeakingTest.tsx:128 | `useState` used for timer interval setup (likely bug -- should be `useEffect`) | Replace `useState(() => {...})` with `useEffect(() => {...}, [])` | S |
| A08 | 1.4.1 | Critical | Dashboard.tsx:328-331, CourseDetail.tsx:759-762 | CapacityBar uses color-only to convey status (red/yellow/green) | Add visually-hidden text label describing capacity state | S |
| A09 | 1.4.1 | High | SRSPractice.tsx:327-346 | Rating buttons rely on color gradient as primary differentiator | Numeric labels exist; add `aria-label` that includes descriptive text | S |
| A10 | 1.4.3 | Critical | Global | `text-neutral-400` (#a3a3a3) used in ~40+ locations for text; fails 4.5:1 on all backgrounds | Replace text-neutral-400 with text-neutral-500 for all text usages; keep neutral-400 only for borders/bg | M |
| A11 | 1.4.3 | High | index.css:39 | `.input` placeholder text uses `placeholder:text-neutral-400`; fails 4.5:1 | Change to `placeholder:text-neutral-500` | S |
| A12 | 1.4.11 | High | index.css:39 | Button focus indicators are absent; only inputs have `focus:ring` | Add global `*:focus-visible` rule with 2px outline | S |
| A13 | 2.1.1 | Critical | Courses.tsx:68-71 | Clickable `<tr>` rows have `onClick` but no keyboard handler or `tabIndex` | Add `tabIndex={0}`, `onKeyDown`, `role="link"` to rows or refactor to link-in-cell pattern | M |
| A14 | 2.1.1 | Critical | SRSPractice.tsx:284 | Flashcard flip div uses `onClick` with no keyboard support | Add `role="button"`, `tabIndex={0}`, `onKeyDown` handler | S |
| A15 | 2.1.2 | Critical | Modal.tsx | No focus trapping or focus restoration | Add focus trap logic and restore focus on close (see Section 2.1.2) | M |
| A16 | 2.2.1 | High | SpeakingTest.tsx:127-150 | Preparation countdown auto-transitions without user control or extend option | Add "I need more time" button; add `role="timer"` with `aria-live` | M |
| A17 | 2.4.1 | Critical | AppLayout.tsx | No skip-to-main-content link | Add skip link as first focusable element in layout | S |
| A18 | 2.4.4 | Medium | CourseDetail.tsx:401-403 | "View" links lack descriptive accessible names | Add `aria-label` with offering context | S |
| A19 | 2.4.4 | Medium | StudentLearning.tsx:195-212 | "Open Link" / "Download / View Document" links are generic | Add `aria-label` including item title | S |
| A20 | 3.3.1 | Critical | Login.tsx:49-53, CourseForm.tsx:187-191, Gradebook.tsx:439-443, and ~10 other locations | Error messages have no `role="alert"`; not announced to screen readers | Add `role="alert"` to all error banners | S |
| A21 | 3.3.1 | High | All form modals | Field-level errors not programmatically associated with inputs | Add `aria-describedby` and `aria-invalid` on errored fields | M |
| A22 | 4.1.2 | Critical | AudioRecorder.tsx:233-241, SRSPractice.tsx:275-280, SpeakingTest.tsx:164-168 | Progress bars lack `role="progressbar"` and aria value attributes | Add `role="progressbar"`, `aria-valuenow`, `aria-valuemin`, `aria-valuemax`, `aria-label` | S |
| A23 | 4.1.2 | High | Header.tsx:87-97 | User menu button lacks `aria-expanded`, `aria-haspopup`, `aria-label` | Add ARIA attributes | S |
| A24 | 4.1.2 | High | Header.tsx:218-231 | Notification bell lacks `aria-expanded` (has `aria-label` -- good) | Add `aria-expanded={open}`, `aria-haspopup="true"` | S |
| A25 | 4.1.3 | Critical | useToast.tsx:60-79 | Toast container missing `role="status"` and `aria-live` region | Add `role="status" aria-live="polite"` to toast container | S |
| A26 | 4.1.3 | High | AudioRecorder.tsx | State changes (idle/recording/uploading/done/error) are visual-only with no live announcement | Add visually-hidden `aria-live` region announcing state transitions | S |
| A27 | 4.1.3 | Medium | ErrorBoundary.tsx:32 | Error display has no `role="alert"` | Add `role="alert"` to error container | S |

---

## 4. Quick Wins

These 8 fixes deliver high accessibility impact at low implementation effort (each under 30 minutes).

### 1. Skip-to-content link (2.4.1 -- Critical)

**File:** `src/components/layout/AppLayout.tsx`
**Before:**
```tsx
<div className="min-h-screen flex flex-col">
  <Header />
```
**After:**
```tsx
<a href="#main-content"
   className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-[100] focus:px-4 focus:py-2 focus:bg-primary-600 focus:text-white focus:rounded-md">
  Skip to main content
</a>
<div className="min-h-screen flex flex-col">
  <Header />
```

### 2. Global focus-visible indicator (2.4.7 -- High)

**File:** `src/index.css`
**Before:**
```css
@layer base {
  body {
    @apply bg-neutral-50 text-neutral-900 antialiased;
  }
}
```
**After:**
```css
@layer base {
  body {
    @apply bg-neutral-50 text-neutral-900 antialiased;
  }
  *:focus-visible {
    outline: 2px solid var(--color-primary-500);
    outline-offset: 2px;
  }
}
```

### 3. Fix neutral-400 text contrast (1.4.3 -- Critical)

**File:** `src/index.css`
**Before:**
```css
.input {
  @apply w-full rounded-md border border-neutral-300 px-3 py-2 text-sm text-neutral-900
         placeholder:text-neutral-400
         ...
}
```
**After:**
```css
.input {
  @apply w-full rounded-md border border-neutral-300 px-3 py-2 text-sm text-neutral-900
         placeholder:text-neutral-500
         ...
}
```

Then globally replace `text-neutral-400` used for text content with `text-neutral-500`. Key files:
- `Header.tsx` (lines with `text-neutral-400`)
- `Sidebar.tsx` (lines with `text-neutral-600` is OK; check `text-neutral-400`)
- `Footer.tsx:4`
- `Dashboard.tsx:82,87,89,100,108,159,177`
- `Announcements.tsx:116-121`
- `AudioRecorder.tsx:280`
- `SRSPractice.tsx:293`
- `StudentLearning.tsx:42`
- `Enrollments.tsx:105,107`

### 4. Add role="alert" to all error banners (3.3.1 -- Critical)

Search for `bg-red-50 border border-red-200 text-red-700` and ensure the parent div has `role="alert"`. Affected files:
- `Login.tsx:49-50`
- `CourseForm.tsx:188`
- `CourseDetail.tsx:717` (ErrorBanner function)
- `Enrollments.tsx:493`
- `Announcements.tsx:294`
- `Gradebook.tsx:440`

Pattern:
```tsx
// Before
<div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">

// After
<div role="alert" className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
```

### 5. Toast live region (4.1.3 -- Critical)

**File:** `src/hooks/useToast.tsx`, lines 60-79
**Before:**
```tsx
<div className="fixed bottom-4 right-4 z-[100] flex flex-col gap-2 pointer-events-none">
```
**After:**
```tsx
<div className="fixed bottom-4 right-4 z-[100] flex flex-col gap-2 pointer-events-none"
     role="status" aria-live="polite" aria-atomic="false">
```

Also add `role="alert"` to each toast:
```tsx
// Before
<div key={t.id} className={`px-4 py-3 rounded-lg ...`}>

// After
<div key={t.id} role="alert" className={`px-4 py-3 rounded-lg ...`}>
```

### 6. Progress bar ARIA attributes (4.1.2 -- Critical)

**Files:** `AudioRecorder.tsx:233-241`, `SRSPractice.tsx:275-280`, `SpeakingTest.tsx:164-168`

Pattern for AudioRecorder:
```tsx
// Before
<div className="h-2 bg-neutral-200 rounded-full overflow-hidden">
  <div className="h-full bg-red-500 rounded-full transition-all duration-1000"
       style={{ width: `${(elapsed / maxDurationSeconds) * 100}%` }} />
</div>

// After
<div role="progressbar" aria-valuenow={elapsed} aria-valuemin={0}
     aria-valuemax={maxDurationSeconds}
     aria-label={`Recording progress: ${formatTime(elapsed)} of ${formatTime(maxDurationSeconds)}`}
     className="h-2 bg-neutral-200 rounded-full overflow-hidden">
  <div className="h-full bg-red-500 rounded-full transition-all duration-1000"
       style={{ width: `${(elapsed / maxDurationSeconds) * 100}%` }} />
</div>
```

### 7. Make flashcard keyboard accessible (2.1.1 -- Critical)

**File:** `src/pages/SRSPractice.tsx`, lines 284-290
**Before:**
```tsx
<div onClick={() => !flipped && setFlipped(true)}
     className="relative cursor-pointer select-none rounded-xl border-2 p-12 ...">
```
**After:**
```tsx
<div role="button" tabIndex={0}
     onClick={() => !flipped && setFlipped(true)}
     onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setFlipped(true); } }}
     aria-label={flipped ? 'Answer revealed' : 'Press Enter or Space to reveal answer'}
     className="relative cursor-pointer select-none rounded-xl border-2 p-12 ...">
```

### 8. Fix sidebar emoji accessibility (1.1.1 -- Critical)

**File:** `src/components/layout/Sidebar.tsx`, lines 65 and 81
**Before:**
```tsx
<span className="w-5 text-center">{item.icon}</span>
```
**After:**
```tsx
<span className="w-5 text-center" aria-hidden="true">{item.icon}</span>
```

Also add `aria-label` to the `<nav>`:
```tsx
// Before (Sidebar.tsx:57)
<nav className="flex-1 px-3 py-4 space-y-1">

// After
<nav className="flex-1 px-3 py-4 space-y-1" aria-label="Main navigation">
```

### Quick Wins Summary

| # | Fix | Effort | WCAG SC | Impact |
|---|---|---|---|---|
| 1 | Skip-to-content link | 10 min | 2.4.1 | All keyboard users |
| 2 | Global focus-visible | 5 min | 2.4.7 | All keyboard users |
| 3 | Fix neutral-400 contrast | 30 min | 1.4.3 | All low-vision users |
| 4 | role="alert" on errors | 20 min | 3.3.1 | All screen reader users |
| 5 | Toast live region | 10 min | 4.1.3 | All screen reader users |
| 6 | Progress bar ARIA | 15 min | 4.1.2 | All screen reader users |
| 7 | Flashcard keyboard | 15 min | 2.1.1 | All keyboard users |
| 8 | Sidebar emoji fix | 10 min | 1.1.1 | All screen reader users |

**Total estimated effort:** ~2 hours for all 8 quick wins.

---

## 5. Testing Tools

### Automated Testing Workflow

**Step 1: Static analysis with axe-core (CI integration)**

Add to `package.json`:
```json
{
  "scripts": {
    "test:a11y": "jest --config jest.a11y.config.ts"
  },
  "devDependencies": {
    "jest-axe": "^9.0.0",
    "@axe-core/react": "^4.10.0"
  }
}
```

Create `jest.a11y.config.ts`:
```ts
import type { Config } from 'jest';

const config: Config = {
  testEnvironment: 'jsdom',
  setupFilesAfterSetup: ['<rootDir>/src/test/setup.ts'],
  testMatch: ['**/*.a11y.test.{ts,tsx}'],
};

export default config;
```

Create `src/test/a11y-test-utils.tsx`:
```tsx
import { render } from '@testing-library/react';
import { axe, toHaveNoViolations } from 'jest-axe';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '@/hooks/useAuth';

expect.extend(toHaveNoViolations);

export async function auditComponent(ui: React.ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  const { container } = render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <MemoryRouter>{ui}</MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>
  );

  const results = await axe(container);
  expect(results).toHaveNoViolations();
}
```

Example test (`src/components/__tests__/Login.a11y.test.tsx`):
```tsx
import { auditComponent } from '@/test/a11y-test-utils';
import { Login } from '@/pages/Login';

describe('Login page accessibility', () => {
  it('has no axe violations', async () => {
    await auditComponent(<Login />);
  });
});
```

**Step 2: Lighthouse CI**

Add a `lighthouserc.js` in the project root:
```js
module.exports = {
  ci: {
    collect: {
      staticDistDir: './dist',
      numberOfRuns: 1,
    },
    assert: {
      preset: 'lighthouse:recommended',
      assertions: {
        'categories:accessibility': ['error', { minScore: 0.9 }],
      },
    },
  },
};
```

Run: `npx lhci autorun`

**Step 3: Pre-commit hook**

Use `lint-staged` to run jest-axe on changed component files before commit.

### Manual Testing Workflow

**Keyboard-only navigation test:**

For each page, verify:
1. Tab through every interactive element in logical order.
2. No keyboard traps (especially in Modals).
3. Focus is always visible (global focus-visible rule).
4. Modals: focus moves into modal on open, trapped within, and returns to trigger on close.
5. Dropdown menus: open with Enter/Space, close with Escape, navigate items with arrows.
6. Flashcard: Enter/Space flips card, Tab/arrows move between rating buttons.
7. SRS Practice: Enter on deck card opens it, Escape returns to browser.
8. Gradebook: Tab through all input cells, each announces its label.
9. Tab panels: arrow keys navigate between tabs, content panel updates.

**Screen reader testing:**

Test with NVDA (Windows) or VoiceOver (macOS):
1. **Login page:** Form labels read correctly, error announced on invalid submission.
2. **Dashboard:** All stat cards navigable, capacity bar state announced.
3. **Gradebook:** Each scoring cell announces student name, component, and current value.
4. **AudioRecorder:** State changes announced ("Recording started", "Uploading", "Processing complete").
5. **SpeakingTest:** Countdown timer announces remaining seconds, phase transition announced.
6. **Modal dialogs:** Title announced on open, focus trapped, close accessible.
7. **Notifications:** New toast announced via live region, notification count read.
8. **SRS Practice:** Card content read, flip action described, rating choice announced.

**Test script for screen reader (NVDA):**
```
1. Open application, press Tab. Verify "Skip to main content" appears.
2. Tab through header: logo, notifications button (announces count), user menu.
3. Tab into sidebar: each nav item reads its label (not emoji).
4. Tab into main content: headings read, then interactive elements.
5. Navigate to Gradebook: arrow through table, verify cell coordinates and labels.
6. Open a Modal: verify dialog role announced, focus trapped.
7. Press Escape: verify modal closes, focus returns to trigger.
8. Navigate to SRS Practice: start a session, verify card content read.
```

### Visual Testing

**Contrast analysis:**

Use the TPGi Colour Contrast Analyzer (CCA) desktop app:
1. Test primary blue (#2563eb) against white (#ffffff): should be >= 4.5:1 = **4.6:1 (PASS)**
2. Test neutral-500 (#737373) against white: should be >= 4.5:1 = **4.6:1 (PASS)**
3. Test neutral-400 (#a3a3a3) against white: should be >= 4.5:1 = **2.94:1 (FAIL -- see fix #3)**
4. Test red-600 (#dc2626) on red-50 (#fef2f2): **~4.6:1 (PASS)**
5. Test green-700 (#15803d) on green-50 (#f0fdf4): **~5.2:1 (PASS)**
6. Test all status badge color combinations
7. Test disabled button opacity-50 text

After fixing neutral-400, re-test all locations.

### Recommended Testing Cadence

| Frequency | Test Type | Tool |
|---|---|---|
| Every commit | Axe-core on changed components | jest-axe + lint-staged |
| Every PR | Full axe-core suite on all components | jest-axe CI |
| Before release | Lighthouse audit on built app | Lighthouse CI |
| Before release | Manual keyboard pass on all pages | Human tester |
| Monthly | Full screen reader pass (NVDA + VoiceOver) | Human tester |
| On color changes | Contrast analysis on all new color combos | CCA |

---

## Appendix: SR-Only Utility Class

If not already present, add to `src/index.css`:

```css
@layer utilities {
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border-width: 0;
  }

  .not-sr-only {
    position: static;
    width: auto;
    height: auto;
    padding: 0;
    margin: 0;
    overflow: visible;
    clip: auto;
    white-space: normal;
  }
}
```
