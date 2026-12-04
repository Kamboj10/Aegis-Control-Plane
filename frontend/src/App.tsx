import { Navigate, Route, Routes } from "react-router-dom";
import { AppLayout } from "./components/Layout";
import { useAuth } from "./components/useAuth";
import LoginPage from "./pages/Login";
import OverviewPage from "./pages/Overview";
import KeysPage from "./pages/Keys";
import RegistryPage from "./pages/Registry";
import PoliciesPage from "./pages/Policies";
import CopilotPage from "./pages/Copilot";
import ApprovalsPage from "./pages/Approvals";
import AuditPage from "./pages/Audit";
import TelemetryPage from "./pages/Telemetry";
import SystemPage from "./pages/System";
import HistoryPage from "./pages/History";

function ProtectedRoutes() {
  const { session, loading } = useAuth();

  if (loading) {
    return (
      <div className="flex min-h-full items-center justify-center gap-3 text-sm text-muted">
        <span className="h-4 w-4 animate-spin rounded-full border-2 border-stroke border-t-signal" />
        Restoring session…
      </div>
    );
  }

  if (!session) return <Navigate to="/login" replace />;

  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<OverviewPage />} />
        <Route path="keys" element={<KeysPage />} />
        <Route path="registry" element={<RegistryPage />} />
        <Route path="policies" element={<PoliciesPage />} />
        <Route path="copilot" element={<CopilotPage />} />
        <Route path="approvals" element={<ApprovalsPage />} />
        <Route path="audit" element={<AuditPage />} />
        <Route path="history" element={<HistoryPage />} />
        <Route path="telemetry" element={<TelemetryPage />} />
        <Route path="system" element={<SystemPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

export default function App() {
  const { session, loading } = useAuth();

  return (
    <Routes>
      <Route
        path="/login"
        element={!loading && session ? <Navigate to="/" replace /> : <LoginPage />}
      />
      <Route path="/*" element={<ProtectedRoutes />} />
    </Routes>
  );
}
