import { useEffect, useState } from "react";
import { Outlet } from "react-router-dom";

import { CopilotPanel } from "@/components/copilot/CopilotPanel";
import { Sidebar } from "@/components/layout/Sidebar";
import { TopBar } from "@/components/layout/TopBar";
import { ErrorBanner, PageLoadingSkeleton } from "@/components/shared/StateViews";
import { useAuth } from "@/context/AuthContext";
import { CopilotProvider } from "@/context/CopilotContext";

const SIDEBAR_STORAGE_KEY = "vitalmesh_sidebar_collapsed";

export function AppShell() {
  const { isBootstrapping, bootError, accessDenied, session } = useAuth();
  const [collapsed, setCollapsed] = useState<boolean>(
    () => localStorage.getItem(SIDEBAR_STORAGE_KEY) === "true"
  );
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    localStorage.setItem(SIDEBAR_STORAGE_KEY, String(collapsed));
  }, [collapsed]);

  return (
    <CopilotProvider>
      <div className="flex min-h-screen bg-background text-foreground">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-xs focus:font-semibold focus:text-primary-foreground"
        >
          Skip to main content
        </a>
        <Sidebar
          collapsed={collapsed}
          mobileOpen={mobileOpen}
          onCloseMobile={() => setMobileOpen(false)}
        />
        <div className="flex min-w-0 flex-1 flex-col">
          <TopBar
            collapsed={collapsed}
            onToggleCollapse={() => setCollapsed((prev) => !prev)}
            onOpenMobile={() => setMobileOpen(true)}
          />
          <main id="main-content" tabIndex={-1} className="flex-1 px-4 py-5 lg:px-6">
            <div className="mx-auto max-w-[1360px]">
              {isBootstrapping ? (
                <PageLoadingSkeleton />
              ) : accessDenied ? (
                <ErrorBanner
                  message={`Access Denied: ${accessDenied}`}
                  onRetry={() => window.location.reload()}
                />
              ) : bootError ? (
                <ErrorBanner
                  message={`${bootError} Ensure the FastAPI server is running on port 8000.`}
                  onRetry={() => window.location.reload()}
                />
              ) : !session ? (
                <PageLoadingSkeleton />
              ) : (
                <Outlet />
              )}
            </div>
          </main>
        </div>
        <CopilotPanel />
      </div>
    </CopilotProvider>
  );
}
