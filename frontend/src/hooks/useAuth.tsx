import { createContext, useContext, useState, useCallback, useEffect, type ReactNode } from 'react';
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
      await fetchUser();
    }
    return { mfaRequired };
  }, [fetchUser]);

  const verifyMfa = useCallback(async (code: string) => {
    await apiClient.post('/auth/mfa/verify/', { code });
    await fetchUser();
  }, [fetchUser]);

  const logout = useCallback(async () => {
    await apiClient.post('/auth/logout/');
    setState({ user: null, isAuthenticated: false, isLoading: false });
  }, []);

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
