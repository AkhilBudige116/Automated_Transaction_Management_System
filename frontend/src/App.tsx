import { useState } from "react";
import { Navigate, NavLink, Outlet, Route, Routes, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "./lib/auth";
import { api } from "./lib/api";
import type { Notification, Paged, Job } from "./lib/types";
import { Loading } from "./components/ui";
import { AcceptInvitePage, ForgotPage, LoginPage, RegisterPage, ResetPage } from "./pages/AuthPages";
import Dashboard from "./pages/Dashboard";
import Accounts from "./pages/Accounts";
import Upload from "./pages/Upload";
import Review from "./pages/Review";
import Ledger from "./pages/Ledger";
import TransactionDetail from "./pages/TransactionDetail";
import Reports from "./pages/Reports";
import ImportExport from "./pages/ImportExport";
import Settings from "./pages/Settings";
import Notifications from "./pages/Notifications";

function Shell() {
  const { user, membership, memberships, switchWorkspace, logout, isOwner } = useAuth();
  const [open, setOpen] = useState(false);
  const loc = useLocation();
  const pending = useQuery({
    queryKey: ["pending-count", membership?.workspace_id],
    queryFn: () => api<Paged<Job>>("/processing-jobs", { query: { status: "READY_FOR_REVIEW,NEEDS_REVIEW", page_size: 1 } }),
    refetchInterval: 8000, enabled: !!membership,
  });
  const notes = useQuery({
    queryKey: ["notifications", membership?.workspace_id, "unread"],
    queryFn: () => api<Notification[]>("/notifications", { query: { unread_only: true } }),
    refetchInterval: 15000, enabled: !!membership,
  });
  if (!membership) return <div className="auth"><div className="card">Your account has no active workspace. Ask an owner to invite you.<p><button className="btn" onClick={logout}>Sign out</button></p></div></div>;
  const link = (to: string, label: string, badge?: number) => (
    <NavLink to={to} onClick={() => setOpen(false)}>{label}{!!badge && <span className="badge brand">{badge}</span>}</NavLink>
  );
  return (
    <div className="shell">
      <a className="skip" href="#main">Skip to content</a>
      <nav className={`side ${open ? "open" : ""}`} aria-label="Main">
        <div className="brand">◆ Ledgerly</div>
        {memberships.length > 1 && (
          <select aria-label="Workspace" value={membership.workspace_id} onChange={(e) => switchWorkspace(e.target.value)} style={{ marginBottom: 8 }}>
            {memberships.map((m) => <option key={m.workspace_id} value={m.workspace_id}>{m.workspace_name}</option>)}
          </select>
        )}
        {link("/", "Dashboard")}{link("/accounts", "Accounts")}{link("/upload", "Upload")}
        {link("/review", "Review queue", pending.data?.total)}{link("/ledger", "Ledger")}{link("/reports", "Reports")}
        {link("/import-export", "Import / Export")}{link("/notifications", "Notifications", notes.data?.length)}
        {link("/settings", isOwner ? "Settings" : "Profile")}
        <div className="spacer" />
        <div className="who">{user?.full_name}<br />{membership.workspace_name} · {membership.role}</div>
        <button className="btn" onClick={logout}>Sign out</button>
      </nav>
      <main className="main" id="main" key={loc.pathname.split("/")[1]}>
        <button className="btn menu-btn" style={{ marginBottom: 12 }} onClick={() => setOpen(!open)} aria-label="Toggle menu">☰ Menu</button>
        <Outlet />
      </main>
    </div>
  );
}

function Protected() {
  const { ready, user } = useAuth();
  const loc = useLocation();
  if (!ready) return <div className="auth"><Loading /></div>;
  if (!user) return <Navigate to="/login" replace state={{ from: loc.pathname + loc.search }} />;
  return <Shell />;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/signup" element={<RegisterPage />} />
      <Route path="/forgot-password" element={<ForgotPage />} />
      <Route path="/reset-password" element={<ResetPage />} />
      <Route path="/accept-invite" element={<AcceptInvitePage />} />
      <Route element={<Protected />}>
        <Route index element={<Dashboard />} />
        <Route path="accounts" element={<Accounts />} />
        <Route path="upload" element={<Upload />} />
        <Route path="review" element={<Review />} />
        <Route path="review/:jobId" element={<Review />} />
        <Route path="ledger" element={<Ledger />} />
        <Route path="transactions/:id" element={<TransactionDetail />} />
        <Route path="reports" element={<Reports />} />
        <Route path="import-export" element={<ImportExport />} />
        <Route path="notifications" element={<Notifications />} />
        <Route path="settings" element={<Settings />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
