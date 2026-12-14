import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { apiGet, apiPost } from "../../lib/api";
import { AUTH_CLEARED_EVENT, clearToken, getToken, setToken } from "../../lib/auth";
import { AuthContext } from "./auth-context";
import type { TokenResponse, UserOut } from "./types";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserOut | null>(null);
  const [isLoading, setIsLoading] = useState(() => getToken() !== null);

  const logout = useCallback(() => {
    clearToken();
    setUser(null);
  }, []);

  useEffect(() => {
    const token = getToken();
    if (!token) {
      return;
    }

    let active = true;
    void apiGet<UserOut>("/auth/me")
      .then((me) => {
        if (active) setUser(me);
      })
      .catch(() => {
        if (active) {
          clearToken();
          setUser(null);
        }
      })
      .finally(() => {
        if (active) setIsLoading(false);
      });

    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const handleCleared = () => {
      setUser(null);
      setIsLoading(false);
    };
    window.addEventListener(AUTH_CLEARED_EVENT, handleCleared);
    return () => window.removeEventListener(AUTH_CLEARED_EVENT, handleCleared);
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    const token = await apiPost<TokenResponse>("/auth/login", { email, password }, { auth: false });
    setToken(token.access_token);
    const me = await apiGet<UserOut>("/auth/me");
    setUser(me);
  }, []);

  const register = useCallback(async (email: string, password: string) => {
    await apiPost<UserOut>("/auth/register", { email, password }, { auth: false });
  }, []);

  const value = useMemo(
    () => ({ user, isLoading, login, register, logout }),
    [user, isLoading, login, register, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
