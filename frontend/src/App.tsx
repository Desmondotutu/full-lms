import { RouterProvider } from 'react-router-dom';
import { QueryClient, QueryClientProvider, MutationCache } from '@tanstack/react-query';
import { AuthProvider } from '@/hooks/useAuth';
import { router } from '@/router';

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
      const msg = meta?.toast?.error || error?.response?.data?.detail || 'Something went wrong.';
      emitToast(msg, 'error');
    },
  }),
});

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>
  );
}
