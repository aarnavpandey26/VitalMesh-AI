import { useCallback, useEffect, useState } from "react";
import {
  ArrowRight,
  ChevronDown,
  ChevronUp,
  Clock,
  DollarSign,
  MapPin,
  Network,
  Package,
  RotateCcw,
  Search,
  ShieldCheck,
  Snowflake,
  UserCheck,
} from "lucide-react";
import { Link } from "react-router-dom";

import { StatCard } from "@/components/shared/StatCard";
import { EmptyState, ErrorBanner, PageLoadingSkeleton } from "@/components/shared/StateViews";
import { CriticalityBadge } from "@/components/shared/StatusBadges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useAuth } from "@/context/AuthContext";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { api } from "@/lib/api";
import { formatNumber, formatShortDate } from "@/lib/utils";
import type { HospitalNetworkResponse, NetworkHospitalNode } from "@/types/api";

export function HospitalNetworkPage() {
  const { session, switchAccount, switchNetworkHospital, isSwitching } = useAuth();

  const [data, setData] = useState<HospitalNetworkResponse | null>(null);
  const [medicineQuery, setMedicineQuery] = useState("");
  const debouncedMedicineQuery = useDebouncedValue(medicineQuery, 250);
  const [maxDistance, setMaxDistance] = useState("ALL");
  const [availabilityFilter, setAvailabilityFilter] = useState("ALL");
  const [coldChainOnly, setColdChainOnly] = useState(false);
  const [expandedIds, setExpandedIds] = useState<Set<number>>(new Set());

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.getHospitalNetwork(session.access_token, {
        medicine: debouncedMedicineQuery.trim() || undefined,
        maxDistanceKm: maxDistance === "ALL" ? undefined : Number(maxDistance),
        onlyAvailable: availabilityFilter === "AVAILABLE",
        coldChainOnly,
      });
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load hospital network directory.");
    } finally {
      setLoading(false);
    }
  }, [session, debouncedMedicineQuery, maxDistance, availabilityFilter, coldChainOnly]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const toggleExpand = (id: number) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleSwitchHospital = async (node: NetworkHospitalNode) => {
    if (!session || node.is_active_hospital) return;
    if (session.can_switch_hospitals) {
      await switchNetworkHospital(node.id);
    } else if (node.demo_account_id) {
      await switchAccount(node.demo_account_id);
    }
  };

  const hasFilters =
    medicineQuery.trim() !== "" ||
    maxDistance !== "ALL" ||
    availabilityFilter !== "ALL" ||
    coldChainOnly;

  const resetFilters = () => {
    setMedicineQuery("");
    setMaxDistance("ALL");
    setAvailabilityFilter("ALL");
    setColdChainOnly(false);
  };

  if (loading && !data) return <PageLoadingSkeleton />;
  if (error) return <ErrorBanner message={error} onRetry={() => void loadData()} />;
  if (!data) return null;

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight text-foreground">
              Hospital Network
            </h1>
            <Badge variant="teal">{data.active_hospital_code}</Badge>
          </div>
          <p className="mt-0.5 text-sm text-muted-foreground">
            Partner hospitals, estimated delivery times, reliability scores, and shareable surplus
            stock (private hospital records remain hidden).
          </p>
        </div>
        <Button variant="outline" size="sm" asChild>
          <Link to="/exchange">
            Open Medicine Exchange
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </Button>
      </div>

      {/* KPIs */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Matching Hospitals"
          value={data.total_hospitals}
          sublabel={`${formatNumber(data.total_network_beds)} combined licensed beds`}
          icon={Network}
          tone="teal"
        />
        <StatCard
          label="Network Shareable Surplus"
          value={formatNumber(data.total_network_shareable_units)}
          sublabel="Protected transferable units across peers"
          icon={Package}
          tone="default"
        />
        <StatCard
          label="Cold-Chain Hubs"
          value={data.cold_chain_hubs}
          sublabel="Certified 2–8°C / biologics transfer nodes"
          icon={Snowflake}
          tone="teal"
        />
        <StatCard
          label="Active Facility Scope"
          value={data.active_hospital_code}
          sublabel={data.active_hospital_name}
          icon={ShieldCheck}
          tone="default"
        />
      </div>

      {/* Search & Filter Bar */}
      <Card>
        <CardContent className="p-4">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[220px] flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                value={medicineQuery}
                onChange={(e) => setMedicineQuery(e.target.value)}
                placeholder="Filter shareable surplus by medicine, strength, NDC..."
                className="h-8 pl-8"
              />
            </div>

            <Select value={maxDistance} onValueChange={setMaxDistance}>
              <SelectTrigger className="w-[165px]" aria-label="Maximum distance filter">
                <SelectValue placeholder="Max distance" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">Any Distance</SelectItem>
                <SelectItem value="50">Within 50 km</SelectItem>
                <SelectItem value="100">Within 100 km</SelectItem>
                <SelectItem value="200">Within 200 km</SelectItem>
              </SelectContent>
            </Select>

            <Select value={availabilityFilter} onValueChange={setAvailabilityFilter}>
              <SelectTrigger className="w-[180px]" aria-label="Surplus availability filter">
                <SelectValue placeholder="Availability" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">All Hospitals</SelectItem>
                <SelectItem value="AVAILABLE">Has Shareable Surplus</SelectItem>
              </SelectContent>
            </Select>

            <Button
              variant={coldChainOnly ? "default" : "outline"}
              size="sm"
              onClick={() => setColdChainOnly((v) => !v)}
            >
              <Snowflake className="h-3.5 w-3.5" />
              Cold-Chain Only
            </Button>

            {hasFilters && (
              <Button variant="ghost" size="sm" onClick={resetFilters}>
                <RotateCcw className="h-3.5 w-3.5" />
                Reset
              </Button>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Registered Hospitals Grid */}
      {data.nodes.length === 0 ? (
        <Card>
          <CardContent className="p-0">
            <EmptyState
              title="No hospitals match your filters"
              description="Adjust your medicine, maximum distance, availability, or cold-chain filters."
              actionLabel="Reset filters"
              onAction={resetFilters}
            />
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-4">
          {data.nodes.map((node) => {
            const isExpanded = expandedIds.has(node.id);
            return (
              <Card
                key={node.id}
                className={node.is_active_hospital ? "border-primary/60" : undefined}
              >
                <CardHeader className="pb-3">
                  <div className="flex flex-col justify-between gap-3 md:flex-row md:items-start">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge variant={node.is_active_hospital ? "teal" : "outline"}>
                          {node.code}
                        </Badge>
                        {node.is_active_hospital && <Badge variant="success">Active Account</Badge>}
                        {node.is_cold_chain_hub ? (
                          <Badge variant="info" className="gap-1">
                            <Snowflake className="h-3 w-3" />
                            Cold-Chain Hub
                          </Badge>
                        ) : (
                          <Badge variant="outline">Ambient Only</Badge>
                        )}
                        <Badge variant="outline">{node.freshness_label}</Badge>
                      </div>
                      <CardTitle className="text-sm">{node.name}</CardTitle>
                      <CardDescription className="flex flex-wrap items-center gap-x-3 gap-y-1">
                        <span className="inline-flex items-center gap-1">
                          <MapPin className="h-3 w-3" />
                          {node.city}, {node.state} ({node.region})
                        </span>
                        <span>&middot; {node.tier}</span>
                        <span>&middot; {node.bed_capacity} beds</span>
                      </CardDescription>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {!node.is_active_hospital && (node.demo_account_id || session?.can_switch_hospitals) && (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={isSwitching}
                          onClick={() => void handleSwitchHospital(node)}
                        >
                          <UserCheck className="h-3.5 w-3.5" />
                          Switch to {node.code}
                        </Button>
                      )}
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => toggleExpand(node.id)}
                      >
                        {isExpanded ? (
                          <>
                            Hide Surplus
                            <ChevronUp className="h-3.5 w-3.5" />
                          </>
                        ) : (
                          <>
                            Shareable Surplus ({node.shareable_medicines_count})
                            <ChevronDown className="h-3.5 w-3.5" />
                          </>
                        )}
                      </Button>
                    </div>
                  </div>
                </CardHeader>

                <CardContent className="space-y-3">
                  <div className="grid gap-3 rounded-md border border-border/60 bg-muted/35 p-3 text-xs sm:grid-cols-2 lg:grid-cols-5">
                    <div>
                      <p className="text-[11px] text-muted-foreground">Shareable Surplus</p>
                      <p className="font-mono font-semibold text-primary tabular-nums">
                        {formatNumber(node.total_shareable_surplus_units)} units
                      </p>
                      <p className="text-[10px] text-muted-foreground">
                        {node.shareable_medicines_count} medicine(s) available
                      </p>
                    </div>
                    <div>
                      <p className="text-[11px] text-muted-foreground">Distance &amp; Transit</p>
                      <p className="inline-flex items-center gap-1 font-mono font-semibold text-foreground tabular-nums">
                        <Clock className="h-3 w-3 text-muted-foreground" />
                        {node.is_active_hospital
                          ? "Local Node"
                          : `${node.distance_from_active_km} km · ~${node.estimated_transit_hours}h`}
                      </p>
                      <p className="text-[10px] text-muted-foreground">Simulated road courier</p>
                    </div>
                    <div>
                      <p className="text-[11px] text-muted-foreground">Est. Transport Cost</p>
                      <p className="inline-flex items-center gap-0.5 font-mono font-semibold text-foreground tabular-nums">
                        <DollarSign className="h-3 w-3 text-muted-foreground" />
                        {node.is_active_hospital
                          ? "0"
                          : `${node.ambient_transport_cost_usd.toFixed(0)} amb · $${node.cold_chain_transport_cost_usd.toFixed(0)} cold`}
                      </p>
                      <p className="text-[10px] text-muted-foreground">Simulated dispatch + km</p>
                    </div>
                    <div>
                      <p className="text-[11px] text-muted-foreground">Hospital Reliability</p>
                      <p className="font-mono font-semibold text-emerald-700 dark:text-emerald-400 tabular-nums">
                        {node.reliability_score_pct.toFixed(1)}%
                      </p>
                      <p className="text-[10px] text-muted-foreground">
                        {node.completed_transfers_count} completed transfer(s)
                      </p>
                    </div>
                    <div>
                      <p className="text-[11px] text-muted-foreground">Demo Account</p>
                      <p className="truncate font-medium text-foreground">
                        {node.demo_account_name ?? "Network Managed"}
                      </p>
                      <p className="text-[10px] text-muted-foreground">
                        {node.demo_account_role?.replace(/_/g, " ") ?? "Network Admin Scope"}
                      </p>
                    </div>
                  </div>

                  {isExpanded && (
                    <div className="overflow-hidden rounded-md border border-border">
                      {node.shareable_medicines.length === 0 ? (
                        <div className="px-4 py-6 text-center text-xs text-muted-foreground">
                          No protected transferable surplus available for the current medicine filter.
                        </div>
                      ) : (
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <TableHead>Medicine &amp; Strength</TableHead>
                              <TableHead>Category</TableHead>
                              <TableHead>Criticality</TableHead>
                              <TableHead>Storage</TableHead>
                              <TableHead className="text-right">Shareable Surplus</TableHead>
                              <TableHead>Earliest FEFO Expiry</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {node.shareable_medicines.map((m) => (
                              <TableRow key={m.medicine_id}>
                                <TableCell>
                                  <p className="font-medium text-foreground">{m.medicine_name}</p>
                                  <p className="font-mono text-[10px] text-muted-foreground">
                                    {m.strength} &middot; {m.dosage_form} &middot; {m.ndc_code}
                                  </p>
                                </TableCell>
                                <TableCell className="text-xs text-muted-foreground">
                                  {m.category}
                                </TableCell>
                                <TableCell>
                                  <CriticalityBadge criticality={m.criticality} />
                                </TableCell>
                                <TableCell>
                                  {m.cold_chain_required ? (
                                    <Badge variant="info" className="gap-1">
                                      <Snowflake className="h-3 w-3" />
                                      2–8°C
                                    </Badge>
                                  ) : (
                                    <Badge variant="outline">
                                      {m.storage_requirement.replace(/_/g, " ")}
                                    </Badge>
                                  )}
                                </TableCell>
                                <TableCell className="text-right font-mono font-semibold text-primary tabular-nums">
                                  {formatNumber(m.shareable_surplus_units)} units
                                </TableCell>
                                <TableCell className="font-mono text-xs tabular-nums">
                                  {m.earliest_expiry_date
                                    ? formatShortDate(m.earliest_expiry_date)
                                    : "—"}
                                </TableCell>
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      )}
                    </div>
                  )}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
