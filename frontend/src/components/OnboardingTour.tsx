import { useEffect, useState } from 'react';
import { useAuth } from '@/hooks/useAuth';

const STORAGE_KEY = 'aviato.onboarding.seen';

const STEPS = [
  { title: 'Welcome', body: 'Use the sidebar to open your dashboard, courses, and tools.' },
  { title: 'Courses', body: 'Open a course card to view modules, announcements, and tasks.' },
  { title: 'Help', body: 'Use the ? button for support and the command palette (Ctrl+K) to search.' },
];

export function OnboardingTour() {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState(0);

  useEffect(() => {
    if (!user) return;
    const key = `${STORAGE_KEY}.${user.id}`;
    if (localStorage.getItem(key) === '1') return;
    setOpen(true);
  }, [user]);

  if (!open) return null;

  const close = () => {
    if (user) localStorage.setItem(`${STORAGE_KEY}.${user.id}`, '1');
    setOpen(false);
  };

  const current = STEPS[step];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true">
      <div className="w-full max-w-md rounded-lg bg-white p-6 shadow-xl">
        <h2 className="text-lg font-semibold text-neutral-900">{current.title}</h2>
        <p className="mt-2 text-sm text-neutral-600">{current.body}</p>
        <div className="mt-4 flex items-center justify-between">
          <button type="button" className="text-sm text-neutral-500" onClick={close}>
            Skip
          </button>
          <div className="flex gap-2">
            {step > 0 && (
              <button type="button" className="btn-secondary" onClick={() => setStep((s) => s - 1)}>
                Back
              </button>
            )}
            {step < STEPS.length - 1 ? (
              <button type="button" className="btn-primary" onClick={() => setStep((s) => s + 1)}>
                Next
              </button>
            ) : (
              <button type="button" className="btn-primary" onClick={close}>
                Done
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
