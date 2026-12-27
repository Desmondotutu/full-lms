import { createContext, useContext, useState, useCallback, useEffect, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import apiClient from '@/api/client';
import type { User } from '@/types/models';

interface AuthState {
  user: User | null;
  isAuthenticated: boolean;
  isLoading: boolean;
}

interface AuthContextType extends AuthState {
  login: (email: string, password: string) => Promise<{ mfaRequired: boolean }>;
  verifyMfa: (code: string) => Promise<void>;
  logout: () => Promise<void>;
  fetchUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [state, setState] = useState<AuthState>({
    user: null,
    isAuthenticated: false,
    isLoading: true,
  });

  const fetchUser = useCallback(async () => {
    try {
      const res = await apiClient.get<User>('/auth/me/');
      setState({ user: res.data, isAuthenticated: true, isLoading: false });
    } catch {
      setState({ user: null, isAuthenticated: false, isLoading: false });
    }
  }, []);

  // Check auth state on mount
  useEffect(() => {
    fetchUser();
  }, [fetchUser]);

  const login = useCallback(async (email: string, password: string) => {
    const res = await apiClient.post<{ mfa_required?: boolean }>('/auth/login/', { email, password });
    const mfaRequired = !!res.data?.mfa_required;
    if (!mfaRequired) {
      // Never carry the previous account's cached queries (e.g. staff
      // course views) into the new session.
      queryClient.clear();
      await fetchUser();
    }
    return { mfaRequired };
  }, [fetchUser, queryClient]);

  const verifyMfa = useCallback(async (code: string) => {
    await apiClient.post('/auth/mfa/verify/', { code });
    queryClient.clear();
    await fetchUser();
  }, [fetchUser, queryClient]);

  const logout = useCallback(async () => {
    try {
      await apiClient.post('/auth/logout/');
    } catch {
      // A failed logout POST must not strand the UI in a signed-in
      // state with no feedback: clear locally regardless; callers
      // navigate to /login.
    } finally {
      queryClient.clear();
      setState({ user: null, isAuthenticated: false, isLoading: false });
    }
  }, [queryClient]);

  return (
    <AuthContext.Provider value={{ ...state, login, verifyMfa, logout, fetchUser }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return ctx;
}
