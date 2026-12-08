import { Suspense, lazy } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { AppShell } from "@/components/layout/AppShell";
import { PageLoadingSkeleton } from "@/components/shared/StateViews";
import { AuthProvider } from "@/context/AuthContext";
import { ThemeProvider } from "@/context/ThemeContext";

const OverviewPage = lazy(() =>
  import("@/pages/OverviewPage").then((m) => ({ default: m.OverviewPage }))
);
const InventoryPage = lazy(() =>
  import("@/pages/InventoryPage").then((m) => ({ default: m.InventoryPage }))
);
const DepartmentsPage = lazy(() =>
  import("@/pages/DepartmentsPage").then((m) => ({ default: m.DepartmentsPage }))
);
const InternalTransfersPage = lazy(() =>
  import("@/pages/InternalTransfersPage").then((m) => ({ default: m.InternalTransfersPage }))
);
const StockoutForecastsPage = lazy(() =>
  import("@/pages/StockoutForecastsPage").then((m) => ({ default: m.StockoutForecastsPage }))
);
const ExpiryRescuePage = lazy(() =>
  import("@/pages/ExpiryRescuePage").then((m) => ({ default: m.ExpiryRescuePage }))
);
const ProcurementPage = lazy(() =>
  import("@/pages/ProcurementPage").then((m) => ({ default: m.ProcurementPage }))
);
const HospitalNetworkPage = lazy(() =>
  import("@/pages/HospitalNetworkPage").then((m) => ({ default: m.HospitalNetworkPage }))
);
const MedicineExchangePage = lazy(() =>
  import("@/pages/MedicineExchangePage").then((m) => ({ default: m.MedicineExchangePage }))
);
const TransfersPage = lazy(() =>
  import("@/pages/TransfersPage").then((m) => ({ default: m.TransfersPage }))
);
const ImpactAnalyticsPage = lazy(() =>
  import("@/pages/ImpactAnalyticsPage").then((m) => ({ default: m.ImpactAnalyticsPage }))
);
const AuditLogsPage = lazy(() =>
  import("@/pages/AuditLogsPage").then((m) => ({ default: m.AuditLogsPage }))
);

export default function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <BrowserRouter>
          <Suspense fallback={<PageLoadingSkeleton />}>
            <Routes>
              <Route element={<AppShell />}>
                {/* WORKSPACE */}
                <Route path="/" element={<OverviewPage />} />

                {/* INTRA-HOSPITAL */}
                <Route path="/inventory" element={<InventoryPage />} />
                <Route path="/departments" element={<DepartmentsPage />} />
                <Route path="/internal-transfers" element={<InternalTransfersPage />} />

                {/* INTELLIGENCE */}
                <Route path="/forecasts" element={<StockoutForecastsPage />} />
                <Route path="/expiry-rescue" element={<ExpiryRescuePage />} />
                <Route path="/procurement" element={<ProcurementPage />} />

                {/* INTER-HOSPITAL */}
                <Route path="/network" element={<HospitalNetworkPage />} />
                <Route path="/exchange" element={<MedicineExchangePage />} />
                <Route path="/transfers" element={<TransfersPage />} />

                {/* INSIGHTS */}
                <Route path="/analytics" element={<ImpactAnalyticsPage />} />

                {/* Direct governance route */}
                <Route path="/audit-logs" element={<AuditLogsPage />} />

                <Route path="*" element={<Navigate to="/" replace />} />
              </Route>
            </Routes>
          </Suspense>
        </BrowserRouter>
      </AuthProvider>
    </ThemeProvider>
  );
}
