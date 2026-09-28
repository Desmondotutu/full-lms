import { Outlet } from 'react-router-dom';
import { Header } from './Header';
import { Sidebar } from './Sidebar';
import { Footer } from './Footer';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { ToastProvider } from '@/hooks/useToast';
import { useAuth } from '@/hooks/useAuth';

export function AppLayout() {
  const { user } = useAuth();

  return (
    <ToastProvider>
      <div className="min-h-screen flex flex-col">
        <Header />
        <div className="flex flex-1 pt-14">
          <Sidebar role={user?.role || 'student'} />
          <main className="flex-1 ml-64">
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
