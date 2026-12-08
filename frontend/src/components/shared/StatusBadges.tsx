import { Badge } from "@/components/ui/badge";
import { formatRoleLabel } from "@/lib/utils";

export function CriticalityBadge({ criticality }: { criticality: string }) {
  switch (criticality) {
    case "CRITICAL":
      return <Badge variant="critical">Critical</Badge>;
    case "HIGH":
      return <Badge variant="warning">High</Badge>;
    case "MEDIUM":
      return <Badge variant="info">Medium</Badge>;
    default:
      return <Badge variant="outline">Standard</Badge>;
  }
}

export function StockStatusBadge({ status }: { status: string }) {
  switch (status) {
    case "SURPLUS":
      return <Badge variant="info">Surplus</Badge>;
    case "HEALTHY":
      return <Badge variant="success">Healthy</Badge>;
    case "AT_RISK":
      return <Badge variant="warning">At-Risk</Badge>;
    case "SHORTAGE":
      return <Badge variant="critical">Shortage</Badge>;
    default:
      return <Badge variant="outline">{status.replace(/_/g, " ")}</Badge>;
  }
}

export function BatchStatusBadge({ status }: { status: string }) {
  switch (status) {
    case "CRITICAL_LOW":
      return <Badge variant="critical">Critical Low</Badge>;
    case "EXPIRED":
      return <Badge variant="critical">Expired</Badge>;
    case "EXPIRING_SOON":
      return <Badge variant="warning">Expiring Soon</Badge>;
    case "LOW_STOCK":
      return <Badge variant="warning">Low Stock</Badge>;
    case "DEPLETED":
      return <Badge variant="outline">Depleted</Badge>;
    default:
      return <Badge variant="success">Active</Badge>;
  }
}

export function OperationStatusBadge({ status }: { status: string }) {
  switch (status) {
    case "DELIVERED":
    case "COMPLETED":
    case "SUCCESS":
      return <Badge variant="success">{status.replace(/_/g, " ")}</Badge>;
    case "IN_TRANSIT":
    case "APPROVED":
      return <Badge variant="info">{status.replace(/_/g, " ")}</Badge>;
    case "DELAYED":
    case "REJECTED":
    case "DENIED":
      return <Badge variant="critical">{status.replace(/_/g, " ")}</Badge>;
    case "SUBMITTED":
    case "PENDING_APPROVAL":
      return <Badge variant="warning">{status.replace(/_/g, " ")}</Badge>;
    default:
      return <Badge variant="outline">{status.replace(/_/g, " ")}</Badge>;
  }
}

export function RoleBadge({ role }: { role: string }) {
  switch (role) {
    case "NETWORK_ADMIN":
      return <Badge variant="teal">{formatRoleLabel(role)}</Badge>;
    case "HOSPITAL_ADMIN":
      return <Badge variant="info">{formatRoleLabel(role)}</Badge>;
    case "PHARMACY_DIRECTOR":
      return <Badge variant="warning">{formatRoleLabel(role)}</Badge>;
    default:
      return <Badge variant="outline">{formatRoleLabel(role)}</Badge>;
  }
}
