import { QueryClient, QueryClientProvider, MutationCache } from '@tanstack/react-query';
import { AuthProvider } from '@/hooks/useAuth';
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
        <AppRouter />
      </AuthProvider>
    </QueryClientProvider>
  );
}
