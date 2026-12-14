import { Link, NavLink, Outlet } from "react-router-dom";

import { useAuth } from "../features/auth/useAuth";

export function AppShell() {
  const { user, logout } = useAuth();

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 bg-slate-950/90">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-6 py-4">
          <Link to="/" className="text-xl font-bold tracking-tight text-white">
            SlotLock
          </Link>
          <nav className="flex items-center gap-4 text-sm">
            <NavLink
              to="/"
              end
              className={({ isActive }) =>
                isActive ? "text-white" : "text-slate-400 hover:text-slate-200"
              }
            >
              Home
            </NavLink>
            {user ? (
              <>
                <span className="hidden text-slate-500 sm:inline">
                  {user.email} <span className="text-slate-600">({user.role})</span>
                </span>
                <button
                  type="button"
                  onClick={logout}
                  className="rounded-md border border-slate-700 px-3 py-1.5 text-slate-200 hover:bg-slate-800"
                >
                  Log out
                </button>
              </>
            ) : (
              <>
                <Link to="/login" className="text-slate-400 hover:text-slate-200">
                  Log in
                </Link>
                <Link
                  to="/register"
                  className="rounded-md bg-indigo-500 px-3 py-1.5 font-medium text-white hover:bg-indigo-400"
                >
                  Register
                </Link>
              </>
            )}
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-6 py-10">
        <Outlet />
      </main>
    </div>
  );
}
