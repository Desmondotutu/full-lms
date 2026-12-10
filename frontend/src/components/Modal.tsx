import { useEffect, useLayoutEffect, useRef } from 'react';

interface ModalProps {
  open: boolean;
  onClose: () => void;
  title: string;
  children: React.ReactNode;
  /** Wide variant for dense management surfaces (e.g. Question Banks). */
  wide?: boolean;
}

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Open-dialog registry so `Esc` dismisses only the TOPMOST layer —
 * e.g. the Roster dialog inside the Course Detail overlay closes first,
 * and a second `Esc` then dismisses the overlay itself. */
const dialogStack: symbol[] = [];

/** Reference-counted body scroll lock: with nested dialogs open, the
 * background stays unscrollable until the LAST dialog unmounts. */
let scrollLockCount = 0;

/**
 * Scroll restoration for overlay layers (ITM-05 / LM-S06): capture the
 * window scroll position when a dialog opens and restore it when it closes,
 * so closing an item overlay returns the learner to the exact spot they were
 * reading.
 */
function useScrollRestoration(open: boolean) {
  const savedYRef = useRef(0);
  const wasOpenRef = useRef(false);

  useEffect(() => {
    if (open && !wasOpenRef.current) savedYRef.current = window.scrollY;
    if (!open && wasOpenRef.current) window.scrollTo(0, savedYRef.current);
    wasOpenRef.current = open;
  }, [open]);
}

/**
 * Shared dialog behavior: focus moves into `contentRef` on open, is trapped
 * while open (Tab/Shift+Tab cycle), `Esc` invokes onClose, background scroll
 * is locked, and focus returns to the invoking element on close.
 * Used by <Modal> and the full-screen Course Detail View overlay.
 */
export function useModalBehavior(
  open: boolean,
  onClose: () => void,
  contentRef: React.RefObject<HTMLElement | null>,
) {
  const previousFocusRef = useRef<HTMLElement | null>(null);
  // Keep onClose in a ref so the effect (and therefore the initial focus
  // move) runs once per open — not on every keystroke-driven re-render.
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useLayoutEffect(() => {
    if (!open) return;

    const dialogId = Symbol('dialog');
    dialogStack.push(dialogId);

    previousFocusRef.current = document.activeElement as HTMLElement;

    // Move focus to the first focusable element inside the dialog.
    const firstFocusable = contentRef.current?.querySelector<HTMLElement>(FOCUSABLE_SELECTOR);
    (firstFocusable ?? contentRef.current)?.focus();

    function handleKey(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        if (dialogStack[dialogStack.length - 1] === dialogId) {
          onCloseRef.current();
        }
        return;
      }
      if (e.key === 'Tab' && contentRef.current) {
        const focusable = Array.from(
          contentRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
        );
        if (focusable.length === 0) return;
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
    scrollLockCount += 1;
    if (scrollLockCount === 1) document.body.style.overflow = 'hidden';

    return () => {
      const idx = dialogStack.indexOf(dialogId);
      if (idx !== -1) dialogStack.splice(idx, 1);
      document.removeEventListener('keydown', handleKey);
      scrollLockCount -= 1;
      if (scrollLockCount === 0) document.body.style.overflow = '';
      previousFocusRef.current?.focus();
    };
  }, [open, contentRef]);

  return previousFocusRef;
}

/** The system-wide close affordance — an ✕ button rendered at the TOP-LEFT
 * of the dialog header (per COURSE-DETAIL-VIEW-SPEC §1.3 / UI standard). */
export function CloseButton({ onClose, label = 'Close dialog' }: { onClose: () => void; label?: string }) {
  return (
    <button
      type="button"
      onClick={onClose}
      aria-label={label}
      className="text-neutral-500 hover:text-neutral-700 transition-colors p-1 rounded-md hover:bg-neutral-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
    >
      <svg aria-hidden="true" className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
      </svg>
    </button>
  );
}

export function Modal({ open, onClose, title, children, wide }: ModalProps) {
  const contentRef = useRef<HTMLDivElement>(null);
  const titleId = useRef(`modal-title-${Math.random().toString(36).slice(2, 9)}`).current;
  useScrollRestoration(open);

  useModalBehavior(open, onClose, contentRef);

  if (!open) return null;

  const handleBackdropClick = (e: React.MouseEvent<HTMLDivElement>) => {
    // Check if click is on the backdrop itself (e.target IS the backdrop element)
    if (e.target === e.currentTarget) {
      onClose();
      return;
    }

    // Check if click is outside the dialog content area
    // This handles cases where stopPropagation is used on internal elements
    const dialog = e.currentTarget.closest('[role="dialog"]');
    if (dialog) {
      const content = dialog.querySelector('[role="dialog"] > div');
      if (content && !content.contains(e.target as Node)) {
        // Click is outside the inner content - close the modal
        onClose();
        return;
      }
    }

    // Click was on dialog content - do not close
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      className="fixed inset-0 z-50 flex items-start justify-center pt-[10vh] bg-black/40"
      onClick={handleBackdropClick}
      onMouseDown={handleBackdropClick}
    >
      <div
        ref={contentRef}
        tabIndex={-1}
        className={`bg-white rounded-xl shadow-xl w-full mx-4 max-h-[85vh] flex flex-col focus:outline-none ${wide ? 'max-w-3xl' : 'max-w-lg'}`}
      >
        {/* Close button sits at the TOP-LEFT, per the system-wide detail-view standard. */}
        <div className="flex items-center gap-3 px-4 py-4 border-b border-neutral-200">
          <CloseButton onClose={onClose} />
          <h2 id={titleId} className="text-lg font-semibold text-neutral-900">{title}</h2>
        </div>
        <div className="overflow-y-auto p-6">{children}</div>
      </div>
    </div>
  );
}
