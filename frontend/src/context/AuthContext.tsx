import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { api, ApiError } from "@/lib/api";
import type {
  DemoAccount,
  DepartmentBrief,
  HealthResponse,
  HospitalBrief,
  SessionResponse,
} from "@/types/api";

interface AuthContextValue {
  demoAccounts: DemoAccount[];
  session: SessionResponse | null;
  assignedHospitals: HospitalBrief[];
  assignedDepartment: DepartmentBrief | null;
  health: HealthResponse | null;
  isBootstrapping: boolean;
  isSwitching: boolean;
  bootError: string | null;
  accessDenied: string | null;
  switchAccount: (userId: number, targetHospitalId?: number) => Promise<void>;
  switchNetworkHospital: (hospitalId: number) => Promise<void>;
  hasPermission: (permission: string) => boolean;
  refreshHealth: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

const STORAGE_USER_KEY = "vitalmesh_demo_user_id";
const STORAGE_HOSPITAL_KEY = "vitalmesh_demo_hospital_id";

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [demoAccounts, setDemoAccounts] = useState<DemoAccount[]>([]);
  const [session, setSession] = useState<SessionResponse | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [isBootstrapping, setIsBootstrapping] = useState(true);
  const [isSwitching, setIsSwitching] = useState(false);
  const [bootError, setBootError] = useState<string | null>(null);
  const [accessDenied, setAccessDenied] = useState<string | null>(null);

  const refreshHealth = useCallback(async () => {
    try {
      const status = await api.getHealth();
      setHealth(status);
    } catch {
      setHealth(null);
    }
  }, []);

  const establishSession = useCallback(async (userId: number, targetHospitalId?: number) => {
    setIsSwitching(true);
    try {
      const nextSession = await api.switchAccount(userId, targetHospitalId);
      setSession(nextSession);
      sessionStorage.setItem(STORAGE_USER_KEY, String(nextSession.user.id));
      sessionStorage.setItem(STORAGE_HOSPITAL_KEY, String(nextSession.active_hospital.id));
      setAccessDenied(null);
      setBootError(null);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        sessionStorage.removeItem(STORAGE_USER_KEY);
        sessionStorage.removeItem(STORAGE_HOSPITAL_KEY);
        setAccessDenied(err.detail);
        setSession(null);
      } else {
        throw err;
      }
    } finally {
      setIsSwitching(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    async function bootstrap() {
      setIsBootstrapping(true);
      try {
        const [healthRes, accounts] = await Promise.all([
          api.getHealth(),
          api.getDemoAccounts(),
        ]);
        if (!active) return;
        setHealth(healthRes);
        setDemoAccounts(accounts);

        if (accounts.length === 0) {
          throw new Error("No demo accounts found in backend database.");
        }

        const savedUserId = Number(sessionStorage.getItem(STORAGE_USER_KEY));
        const savedHospitalId = Number(sessionStorage.getItem(STORAGE_HOSPITAL_KEY));
        const matchedAccount = accounts.find((a) => a.id === savedUserId) ?? accounts[0];
        const allowedIds = (matchedAccount.assigned_hospitals ?? []).map((h) => h.id);
        const targetHospital =
          allowedIds.length > 1 && allowedIds.includes(savedHospitalId)
            ? savedHospitalId
            : undefined;

        await establishSession(matchedAccount.id, targetHospital);
      } catch (err) {
        if (!active) return;
        setBootError(
          err instanceof Error
            ? err.message
            : "Unable to connect to VitalMesh FastAPI backend."
        );
      } finally {
        if (active) setIsBootstrapping(false);
      }
    }
    bootstrap();
    return () => {
      active = false;
    };
  }, [establishSession]);

  const switchAccount = useCallback(
    async (userId: number, targetHospitalId?: number) => {
      await establishSession(userId, targetHospitalId);
      await refreshHealth();
    },
    [establishSession, refreshHealth]
  );

  const switchNetworkHospital = useCallback(
    async (hospitalId: number) => {
      if (!session || !session.can_switch_hospitals) return;
      const isAllowed = session.assigned_hospitals.some((h) => h.id === hospitalId);
      if (!isAllowed) return;
      await establishSession(session.user.id, hospitalId);
    },
    [session, establishSession]
  );

  const hasPermission = useCallback(
    (permission: string) => {
      return session?.user.permissions.includes(permission) ?? false;
    },
    [session]
  );

  const assignedHospitals = session?.assigned_hospitals ?? [];
  const assignedDepartment = session?.assigned_department ?? null;

  const value = useMemo<AuthContextValue>(
    () => ({
      demoAccounts,
      session,
      assignedHospitals,
      assignedDepartment,
      health,
      isBootstrapping,
      isSwitching,
      bootError,
      accessDenied,
      switchAccount,
      switchNetworkHospital,
      hasPermission,
      refreshHealth,
    }),
    [
      demoAccounts,
      session,
      assignedHospitals,
      assignedDepartment,
      health,
      isBootstrapping,
      isSwitching,
      bootError,
      accessDenied,
      switchAccount,
      switchNetworkHospital,
      hasPermission,
      refreshHealth,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
