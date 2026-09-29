# AviatoLMS Accessibility Conformance Report

**Based on:** WCAG 2.1 Level AA (W3C Web Content Accessibility Guidelines)
**Scope:** React SPA (student/instructor/admin surfaces) and its authentication flows
**Status:** Self-assessment from source review — *not* a full audit with assistive
technology testing. See "Remaining gaps" for what a formal VPAT engagement must add.

---

## Implemented measures

### Perception (WCAG 2.1 §1)

| Criterion | Status | Notes |
|---|---|---|
| 1.1.1 Non-text content | Pass | Decorative icons/emoji marked `aria-hidden`; informative images carry alt text; SVG icons get `aria-hidden` + adjacent text or `aria-label` on the parent button. |
| 1.3.1 Info and relationships | Pass | Modals: `role="dialog"`, `aria-modal`, `aria-labelledby`; menus: `role="menuitem"`, `aria-haspopup`, `aria-expanded`; nav landmarks (`<nav aria-label>`, `<header>`, `<aside>`, `<main id>`); form fields use `<label htmlFor>`. |
| 1.3.2 Meaningful sequence | Pass | DOM order matches visual/reading order in all layout shells. |
| 1.4.3 Contrast (minimum) | Review | Primary palette (`primary-600` on white, `neutral-700` body) meets AA; small badges (`text-xs` amber/green pills) need a tool-based contrast pass. |
| 1.4.10 Reflow | Review | Tailwind responsive utilities throughout; fixed-width sidebar (`w-64`) documented as a known 320px limitation. |

### Operability (§2)

| Criterion | Status | Notes |
|---|---|---|
| 2.1.1 Keyboard | Pass | All dialogs, menus, and forms are keyboard operable; modal focus trap handles Tab/Shift+Tab; Escape closes dialogs and menus. |
| 2.1.2 No keyboard trap | Pass | Modal trap is cyclic by design and released via Escape; focus returns to the trigger on close. |
| 2.4.1 Bypass blocks | Pass | "Skip to content" link as first tabbable element, targeting `#main-content`. |
| 2.4.3 Focus order | Pass | Modals move focus to first focusable on open and restore the previous focus on close (`Modal.tsx`). |
| 2.4.7 Focus visible | Pass | Tailwind focus rings (`focus:ring-*`) on inputs/buttons; skip link becomes visible on focus. |
| 2.5.3 Label in name | Pass | Accessible names match visible labels on auth forms and menus. |

### Understandable (§3)

| Criterion | Status | Notes |
|---|---|---|
| 3.1.1 Language of page | Pass | `<html lang="en">` + runtime sync to the active i18n language (`document.documentElement.lang`). |
| 3.2.1 On focus | Pass | No context changes on focus anywhere in the SPA. |
| 3.3.1 Error identification | Pass | Auth errors render `role="alert"` regions; MFA challenge errors likewise; field-level errors announced via DRF problem details in message area. |
| 3.3.2 Labels or instructions | Pass | All inputs have programmatic labels; MFA input uses `autocomplete="one-time-code"` for authenticator autofill. |
| 3.3.3 Error suggestion | Review | Login/MFA give actionable text ("Invalid email or password", "Invalid code"); admin form validation surfaces amber required-field warnings. |

### Robust (§4)

| Criterion | Status | Notes |
|---|---|---|
| 4.1.2 Name, role, value | Pass | Interactive elements are native `button`/`a`/`input`/`select` with correct states (`aria-expanded`, `aria-pressed`, `disabled`). |
| 4.1.3 Status messages | Pass | Toast provider + `role="alert"` error regions; MFA and auth status changes are announced. |

---

## Known gaps (tracked for the formal audit)

1. **Tool-based verification** — axe-core/Playwright scan and NVDA/VoiceOver passes
   have not been run; contrast of every badge/pill combination is unverified.
2. **Admin data tables** — lack `<caption>` and `scope="col"` headers.
3. **Toast live-region** — verify announcements land in a polite live region in all themes.
4. **Audio recording workflow** (language module) needs a keyboard-only walkthrough.
5. **Color-only state** — status pills pair color with text, but some charts rely on color alone.
6. **320px reflow** — fixed sidebar requires a collapse pattern for full 1.4.10 conformance.

## Automated checks

- All icon-only controls carry `aria-label`s (bell, avatar, dialog close).
- Focus management is centralized in `Modal.tsx` — one audited implementation reused everywhere.
- i18n switcher updates `document.documentElement.lang` (3.1.1) and exposes `aria-pressed`/`aria-label` states.
