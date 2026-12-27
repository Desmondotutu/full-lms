import { QueryClient, QueryClientProvider, MutationCache } from '@tanstack/react-query';
import { AuthProvider } from '@/hooks/useAuth';
import { ToastProvider } from '@/hooks/useToast';
import { AppRouter } from '@/router';
import { apiErrorMessage } from '@/lib/apiError';

const emitToast = (message: string, variant: 'success' | 'error') => {
  window.dispatchEvent(new CustomEvent('app:toast', { detail: { message, variant } }));
};

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 30_000, retry: 1 },
  },
  mutationCache: new MutationCache({
    onSuccess: (_data, _variables, _context, mutation) => {
      const meta = mutation.meta as any;
      const msg = meta?.toast?.success;
      if (msg) emitToast(msg, 'success');
    },
    onError: (error: any, _variables, _context, mutation) => {
      const meta = mutation.meta as any;
      // Prefer the backend's actual error (field errors, permission detail,
      // throttle message) over generic copy, so the user knows the fix.
      const msg = apiErrorMessage(error, meta?.toast?.error || 'Something went wrong.');
      emitToast(msg, 'error');
    },
  }),
});

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        {/* ToastProvider wraps the WHOLE router, not just AppLayout: the
            course-detail overlay renders in a second <Routes> tree outside
            AppLayout (router.tsx backgroundLocation pattern), and its tabs
            call useToast — inside AppLayout only, opening a course crashed
            with "useToast must be used within a ToastProvider". */}
        <ToastProvider>
          <AppRouter />
        </ToastProvider>
      </AuthProvider>
    </QueryClientProvider>
  );
}
