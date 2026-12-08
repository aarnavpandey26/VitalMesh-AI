import type {
  AuditLog,
  CopilotChatRequest,
  CopilotChatResponse,
  CopilotSuggestionsResponse,
  CreateDraftPurchaseOrderPayload,
  CsvImportResponse,
  DashboardOverview,
  DemoAccount,
  DepartmentAvailabilityMatrixResponse,
  DepartmentDetailResponse,
  ExpiryRescueResponse,
  ExternalTransferActionResponse,
  FefoDispensePayload,
  FefoDispenseResponse,
  GlobalSearchResponse,
  HealthResponse,
  HospitalDetail,
  HospitalInventorySummaryResponse,
  HospitalNetworkResponse,
  HospitalRead,
  ImpactAnalyticsResponse,
  InternalTransferActionResponse,
  InternalTransferRecord,
  InternalTransfersDashboardResponse,
  InventoryBatch,
  InventoryBatchCreatePayload,
  InventoryBatchUpdatePayload,
  MedicineCatalogItem,
  MedicineExchangeResponse,
  MedicineForecastDetailResponse,
  NotificationsResponse,
  OutboundExpiryRescueProposalRequest,
  ProcurementPlanResponse,
  PurchaseOrder,
  PurchaseOrderActionResponse,
  SessionResponse,
  StockoutForecastsResponse,
  SupplierRead,
  TransferRequest,
  WhatIfSimulationRequest,
  WhatIfSimulationResponse,
} from "@/types/api";

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000/api/v1"
).replace(/\/+$/, "");

const BACKEND_ORIGIN = API_BASE_URL.replace(/\/api\/v1$/, "");

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

export function getErrorMessage(err: unknown, fallback = "An unexpected error occurred."): string {
  if (err instanceof ApiError) return err.detail;
  if (err instanceof Error && err.message) return err.message;
  return fallback;
}

async function request<T>(
  path: string,
  options: {
    method?: string;
    token?: string | null;
    body?: unknown;
    absolute?: boolean;
    asText?: boolean;
  } = {}
): Promise<T> {
  const url = options.absolute ? path : `${API_BASE_URL}${path}`;
  const headers: Record<string, string> = {
    Accept: options.asText ? "text/csv, text/plain" : "application/json",
  };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (options.token) {
    headers["Authorization"] = `Bearer ${options.token}`;
  }

  const response = await fetch(url, {
    method: options.method ?? "GET",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });

  if (!response.ok) {
    let detail = `Request failed with status ${response.status}`;
    try {
      const errBody = await response.json();
      if (typeof errBody?.detail === "string") {
        detail = errBody.detail;
      } else if (Array.isArray(errBody?.detail) && errBody.detail[0]?.msg) {
        detail = errBody.detail[0].msg;
      }
    } catch {
      // Keep default error detail
    }
    throw new ApiError(response.status, detail);
  }

  if (options.asText) {
    return (await response.text()) as T;
  }
  return (await response.json()) as T;
}

export const api = {
  getHealth: () =>
    request<HealthResponse>(`${BACKEND_ORIGIN}/health`, { absolute: true }),

  getDemoAccounts: () => request<DemoAccount[]>("/auth/demo-accounts"),

  switchAccount: (userId: number, targetHospitalId?: number) =>
    request<SessionResponse>("/auth/switch", {
      method: "POST",
      body: {
        user_id: userId,
        target_hospital_id: targetHospitalId ?? null,
      },
    }),

  getDashboardOverview: (token: string) =>
    request<DashboardOverview>("/dashboard/overview", { token }),

  getHospitals: (token: string, networkDirectory = false) =>
    request<HospitalRead[]>(
      `/hospitals${networkDirectory ? "?network_directory=true" : ""}`,
      { token }
    ),

  getActiveHospitalDetail: (token: string) =>
    request<HospitalDetail>("/hospitals/current", { token }),

  getDepartmentAvailabilityMatrix: (token: string) =>
    request<DepartmentAvailabilityMatrixResponse>(
      "/hospitals/current/availability-matrix",
      { token }
    ),

  getDepartmentDetail: (token: string, departmentId: number) =>
    request<DepartmentDetailResponse>(`/hospitals/current/departments/${departmentId}`, {
      token,
    }),

  updateDepartmentSafetyStock: (
    token: string,
    departmentId: number,
    medicineId: number,
    payload: { min_safety_stock: number; par_level?: number }
  ) =>
    request<{
      department_id: number;
      department_code: string;
      medicine_id: number;
      min_safety_stock: number;
      par_level: number;
    }>(`/hospitals/current/departments/${departmentId}/safety-stock/${medicineId}`, {
      method: "PUT",
      token,
      body: payload,
    }),

  getHospitalInventorySummary: (
    token: string,
    params?: {
      search?: string;
      category?: string;
      status?: string;
      departmentId?: number;
      sortBy?: string;
      sortDir?: "asc" | "desc";
    }
  ) => {
    const query = new URLSearchParams();
    if (params?.search) query.set("search", params.search);
    if (params?.category) query.set("category", params.category);
    if (params?.status) query.set("status", params.status);
    if (params?.departmentId) query.set("department_id", String(params.departmentId));
    if (params?.sortBy) query.set("sort_by", params.sortBy);
    if (params?.sortDir) query.set("sort_dir", params.sortDir);
    const qs = query.toString();
    return request<HospitalInventorySummaryResponse>(
      `/inventory/summary${qs ? `?${qs}` : ""}`,
      { token }
    );
  },

  getInventoryBatches: (
    token: string,
    params?: {
      departmentId?: number;
      medicineId?: number;
      criticality?: string;
      status?: string;
      search?: string;
    }
  ) => {
    const query = new URLSearchParams();
    if (params?.departmentId) query.set("department_id", String(params.departmentId));
    if (params?.medicineId) query.set("medicine_id", String(params.medicineId));
    if (params?.criticality) query.set("criticality", params.criticality);
    if (params?.status) query.set("status", params.status);
    if (params?.search) query.set("search", params.search);
    const qs = query.toString();
    return request<InventoryBatch[]>(`/inventory/batches${qs ? `?${qs}` : ""}`, { token });
  },

  createInventoryBatch: (token: string, payload: InventoryBatchCreatePayload) =>
    request<InventoryBatch>("/inventory/batches", {
      method: "POST",
      token,
      body: payload,
    }),

  updateInventoryBatch: (
    token: string,
    batchId: number,
    payload: InventoryBatchUpdatePayload
  ) =>
    request<InventoryBatch>(`/inventory/batches/${batchId}`, {
      method: "PUT",
      token,
      body: payload,
    }),

  deleteInventoryBatch: (token: string, batchId: number) =>
    request<{ deleted_batch_number: string }>(`/inventory/batches/${batchId}`, {
      method: "DELETE",
      token,
    }),

  dispenseFefo: (token: string, payload: FefoDispensePayload) =>
    request<FefoDispenseResponse>("/inventory/dispense-fefo", {
      method: "POST",
      token,
      body: payload,
    }),

  exportInventoryCsv: (token: string) =>
    request<string>("/inventory/export-csv", { token, asText: true }),

  importInventoryCsv: (token: string, csvContent: string) =>
    request<CsvImportResponse>("/inventory/import-csv", {
      method: "POST",
      token,
      body: { csv_content: csvContent },
    }),

  getMedicines: (token: string, params?: { criticality?: string; search?: string }) => {
    const query = new URLSearchParams();
    if (params?.criticality) query.set("criticality", params.criticality);
    if (params?.search) query.set("search", params.search);
    const qs = query.toString();
    return request<MedicineCatalogItem[]>(`/medicines${qs ? `?${qs}` : ""}`, { token });
  },

  getSuppliers: (token: string) => request<SupplierRead[]>("/suppliers", { token }),

  getPurchaseOrders: (token: string, status?: string) =>
    request<PurchaseOrder[]>(
      `/purchase-orders${status ? `?status=${encodeURIComponent(status)}` : ""}`,
      { token }
    ),

  getTransfers: (token: string, params?: { direction?: string; status?: string }) => {
    const query = new URLSearchParams();
    if (params?.direction) query.set("direction", params.direction);
    if (params?.status) query.set("status", params.status);
    const qs = query.toString();
    return request<TransferRequest[]>(`/transfers${qs ? `?${qs}` : ""}`, { token });
  },

  createExternalTransfer: (
    token: string,
    payload: {
      source_hospital_id: number;
      medicine_id: number;
      batch_id?: number | null;
      quantity_requested: number;
      urgency?: string;
      reason: string;
      rematch_parent_id?: number | null;
    }
  ) =>
    request<TransferRequest>("/transfers", {
      method: "POST",
      token,
      body: payload,
    }),

  createSplitExternalTransfers: (
    token: string,
    payload: {
      medicine_id: number;
      allocations: {
        source_hospital_id: number;
        batch_id?: number | null;
        quantity_requested: number;
      }[];
      urgency?: string;
      reason: string;
      rematch_parent_id?: number | null;
    }
  ) =>
    request<TransferRequest[]>("/transfers/split", {
      method: "POST",
      token,
      body: payload,
    }),

  approveExternalTransfer: (
    token: string,
    transferId: number,
    payload: { quantity_approved?: number; note?: string }
  ) =>
    request<ExternalTransferActionResponse>(`/transfers/${transferId}/approve`, {
      method: "POST",
      token,
      body: payload,
    }),

  rejectExternalTransfer: (
    token: string,
    transferId: number,
    payload: { rejection_reason: string }
  ) =>
    request<ExternalTransferActionResponse>(`/transfers/${transferId}/reject`, {
      method: "POST",
      token,
      body: payload,
    }),

  rematchRejectedTransfer: (token: string, transferId: number) =>
    request<TransferRequest[]>(`/transfers/${transferId}/rematch`, {
      method: "POST",
      token,
    }),

  dispatchExternalTransfer: (
    token: string,
    transferId: number,
    payload: { note?: string }
  ) =>
    request<ExternalTransferActionResponse>(`/transfers/${transferId}/dispatch`, {
      method: "POST",
      token,
      body: payload,
    }),

  receiveExternalTransfer: (
    token: string,
    transferId: number,
    payload: { quantity_received?: number; destination_department_id?: number; note?: string }
  ) =>
    request<ExternalTransferActionResponse>(`/transfers/${transferId}/receive`, {
      method: "POST",
      token,
      body: payload,
    }),

  completeExternalTransfer: (
    token: string,
    transferId: number,
    payload: { note?: string }
  ) =>
    request<ExternalTransferActionResponse>(`/transfers/${transferId}/complete`, {
      method: "POST",
      token,
      body: payload,
    }),

  getAuditLogs: (token: string, allHospitals = false) =>
    request<AuditLog[]>(
      `/audit-logs?limit=80${allHospitals ? "&all_hospitals=true" : ""}`,
      { token }
    ),

  getStockoutForecasts: (
    token: string,
    params?: {
      horizonDays?: number;
      departmentId?: number;
      risk?: string;
      search?: string;
    }
  ) => {
    const query = new URLSearchParams();
    if (params?.horizonDays) query.set("horizon_days", String(params.horizonDays));
    if (params?.departmentId) query.set("department_id", String(params.departmentId));
    if (params?.risk) query.set("risk", params.risk);
    if (params?.search) query.set("search", params.search);
    const qs = query.toString();
    return request<StockoutForecastsResponse>(
      `/intelligence/forecasts${qs ? `?${qs}` : ""}`,
      { token }
    );
  },

  getMedicineForecastDetail: (
    token: string,
    medicineId: number,
    params?: { horizonDays?: number; departmentId?: number }
  ) => {
    const query = new URLSearchParams();
    if (params?.horizonDays) query.set("horizon_days", String(params.horizonDays));
    if (params?.departmentId) query.set("department_id", String(params.departmentId));
    const qs = query.toString();
    return request<MedicineForecastDetailResponse>(
      `/intelligence/forecasts/${medicineId}${qs ? `?${qs}` : ""}`,
      { token }
    );
  },

  getExpiryRescue: (
    token: string,
    params?: { windowDays?: number; risk?: string; search?: string }
  ) => {
    const query = new URLSearchParams();
    query.set("window_days", String(params?.windowDays ?? 90));
    if (params?.risk && params.risk !== "ALL") query.set("risk", params.risk);
    if (params?.search?.trim()) query.set("search", params.search.trim());
    return request<ExpiryRescueResponse>(
      `/intelligence/expiry-rescue?${query.toString()}`,
      { token }
    );
  },

  proposeOutboundExpiryRescue: (
    token: string,
    payload: OutboundExpiryRescueProposalRequest
  ) =>
    request<TransferRequest>("/intelligence/expiry-rescue/propose-external", {
      method: "POST",
      token,
      body: payload,
    }),

  getInternalTransfers: (token: string) =>
    request<InternalTransfersDashboardResponse>("/intra-hospital/transfers", { token }),

  createInternalTransfer: (
    token: string,
    payload: {
      medicine_id: number;
      source_department_id: number;
      destination_department_id: number;
      batch_id: number;
      quantity_requested: number;
      reason: string;
    }
  ) =>
    request<InternalTransferRecord>("/intra-hospital/transfers", {
      method: "POST",
      token,
      body: payload,
    }),

  createSplitInternalTransfers: (
    token: string,
    payload: {
      medicine_id: number;
      destination_department_id: number;
      allocations: {
        source_department_id: number;
        batch_id: number;
        quantity_requested: number;
      }[];
      reason: string;
    }
  ) =>
    request<InternalTransferRecord[]>("/intra-hospital/transfers/split", {
      method: "POST",
      token,
      body: payload,
    }),

  approveInternalTransfer: (
    token: string,
    transferId: number,
    payload: { quantity_approved?: number; note?: string }
  ) =>
    request<InternalTransferActionResponse>(`/intra-hospital/transfers/${transferId}/approve`, {
      method: "POST",
      token,
      body: payload,
    }),

  rejectInternalTransfer: (
    token: string,
    transferId: number,
    payload: { rejection_reason: string }
  ) =>
    request<InternalTransferActionResponse>(`/intra-hospital/transfers/${transferId}/reject`, {
      method: "POST",
      token,
      body: payload,
    }),

  dispatchInternalTransfer: (
    token: string,
    transferId: number,
    payload: { note?: string }
  ) =>
    request<InternalTransferActionResponse>(`/intra-hospital/transfers/${transferId}/dispatch`, {
      method: "POST",
      token,
      body: payload,
    }),

  receiveInternalTransfer: (
    token: string,
    transferId: number,
    payload: { quantity_received?: number; note?: string }
  ) =>
    request<InternalTransferActionResponse>(`/intra-hospital/transfers/${transferId}/receive`, {
      method: "POST",
      token,
      body: payload,
    }),

  completeInternalTransfer: (
    token: string,
    transferId: number,
    payload: { note?: string }
  ) =>
    request<InternalTransferActionResponse>(`/intra-hospital/transfers/${transferId}/complete`, {
      method: "POST",
      token,
      body: payload,
    }),

  getHospitalNetwork: (
    token: string,
    params?: {
      medicine?: string;
      maxDistanceKm?: number;
      onlyAvailable?: boolean;
      coldChainOnly?: boolean;
    }
  ) => {
    const query = new URLSearchParams();
    if (params?.medicine) query.set("medicine", params.medicine);
    if (params?.maxDistanceKm) query.set("max_distance_km", String(params.maxDistanceKm));
    if (params?.onlyAvailable) query.set("only_available", "true");
    if (params?.coldChainOnly) query.set("cold_chain_only", "true");
    const qs = query.toString();
    return request<HospitalNetworkResponse>(`/network/hospitals${qs ? `?${qs}` : ""}`, { token });
  },

  getMedicineExchange: (token: string, onlyUnresolved = false) =>
    request<MedicineExchangeResponse>(
      `/network/exchange${onlyUnresolved ? "?only_unresolved=true" : ""}`,
      { token }
    ),

  getImpactAnalytics: (token: string) =>
    request<ImpactAnalyticsResponse>("/analytics/impact", { token }),

  globalSearch: (token: string, q: string) =>
    request<GlobalSearchResponse>(`/search?q=${encodeURIComponent(q)}`, { token }),

  getNotifications: (token: string) =>
    request<NotificationsResponse>("/notifications", { token }),

  getProcurementPlan: (
    token: string,
    params?: {
      horizonDays?: number;
      departmentId?: number;
      urgency?: string;
      search?: string;
      includeCovered?: boolean;
    }
  ) => {
    const query = new URLSearchParams();
    query.set("horizon_days", String(params?.horizonDays ?? 30));
    if (params?.departmentId) query.set("department_id", String(params.departmentId));
    if (params?.urgency && params.urgency !== "ALL") query.set("urgency", params.urgency);
    if (params?.search?.trim()) query.set("search", params.search.trim());
    if (params?.includeCovered) query.set("include_covered", "true");
    return request<ProcurementPlanResponse>(`/procurement/plan?${query.toString()}`, { token });
  },

  createDraftPurchaseOrder: (
    token: string,
    payload: CreateDraftPurchaseOrderPayload
  ) =>
    request<PurchaseOrderActionResponse>("/procurement/orders", {
      method: "POST",
      token,
      body: payload,
    }),

  approvePurchaseOrder: (token: string, poId: number) =>
    request<PurchaseOrderActionResponse>(`/procurement/orders/${poId}/approve`, {
      method: "POST",
      token,
    }),

  cancelPurchaseOrder: (token: string, poId: number) =>
    request<PurchaseOrderActionResponse>(`/procurement/orders/${poId}/cancel`, {
      method: "POST",
      token,
    }),

  receivePurchaseOrder: (
    token: string,
    poId: number,
    payload: {
      quantity_received?: number;
      department_id?: number;
      batch_number?: string;
      notes?: string;
    }
  ) =>
    request<PurchaseOrderActionResponse>(`/procurement/orders/${poId}/receive`, {
      method: "POST",
      token,
      body: payload,
    }),

  exportProcurementCsv: (
    token: string,
    params?: { exportType?: "recommendations" | "orders"; horizonDays?: number; departmentId?: number }
  ) => {
    const query = new URLSearchParams();
    query.set("export_type", params?.exportType ?? "recommendations");
    if (params?.horizonDays) query.set("horizon_days", String(params.horizonDays));
    if (params?.departmentId) query.set("department_id", String(params.departmentId));
    return request<string>(`/procurement/export.csv?${query.toString()}`, {
      token,
      asText: true,
    });
  },

  getCopilotSuggestions: (token: string, currentPage: string) =>
    request<CopilotSuggestionsResponse>(
      `/copilot/suggestions?current_page=${encodeURIComponent(currentPage)}`,
      { token }
    ),

  sendCopilotMessage: (token: string, payload: CopilotChatRequest) =>
    request<CopilotChatResponse>("/copilot/chat", {
      method: "POST",
      token,
      body: payload,
    }),

  runWhatIfSimulation: (token: string, payload: WhatIfSimulationRequest) =>
    request<WhatIfSimulationResponse>("/intelligence/simulate", {
      method: "POST",
      token,
      body: payload,
    }),

  resetDemoData: (token: string) =>
    request<{ status: string; message: string; counts: Record<string, number> }>(
      "/auth/demo-reset",
      { method: "POST", token }
    ),
};
