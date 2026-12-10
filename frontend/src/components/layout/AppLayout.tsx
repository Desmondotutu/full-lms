import { Outlet } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Header } from './Header';
import { Sidebar } from './Sidebar';
import { Footer } from './Footer';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { StudentPreviewBanner } from '@/components/StudentPreviewBanner';
import { OnboardingTour } from '@/components/OnboardingTour';
import { CommandPalette } from '@/components/CommandPalette';
import { ToastProvider } from '@/hooks/useToast';
import { useAuth } from '@/hooks/useAuth';

export function AppLayout() {
  const { user } = useAuth();
  const { t } = useTranslation();

  return (
    <ToastProvider>
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:start-2 focus:z-50 focus:px-4 focus:py-2 focus:bg-white focus:border focus:border-primary-600 focus:rounded-md focus:text-primary-700 focus:text-sm focus:font-medium"
      >
        {t('nav.skipToContent')}
      </a>
      <div className="min-h-screen flex flex-col">
        <Header />
        <StudentPreviewBanner />
        <OnboardingTour />
        {/* 2.3 — global Cmd+K / Ctrl+K spotlight palette. */}
        <CommandPalette />
        <div className="flex flex-1 pt-14">
          <Sidebar role={user?.role || 'student'} />
          <main id="main-content" className="flex-1 ms-64">
            <div className="min-h-[calc(100vh-3.5rem-3rem)] p-8">
              <ErrorBoundary>
                <Outlet />
              </ErrorBoundary>
            </div>
            <Footer />
          </main>
        </div>
      </div>
    </ToastProvider>
  );
}
