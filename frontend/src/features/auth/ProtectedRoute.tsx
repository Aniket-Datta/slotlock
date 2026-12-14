import { Navigate, Outlet, useLocation } from "react-router-dom";

import { useAuth } from "./useAuth";
import type { Role } from "./types";

type ProtectedRouteProps = {
  roles?: Role[];
};

export function ProtectedRoute({ roles }: ProtectedRouteProps) {
  const { user, isLoading } = useAuth();
  const location = useLocation();

  if (isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-300">
        Checking session...
      </div>
    );
  }

  if (!user) {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  if (roles && !roles.includes(user.role)) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-300">
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-6 text-center">
          <p className="text-lg font-semibold text-slate-100">Access denied</p>
          <p className="mt-2 text-sm text-slate-400">Your account does not have permission to view this page.</p>
        </div>
      </div>
    );
  }

  return <Outlet />;
}
