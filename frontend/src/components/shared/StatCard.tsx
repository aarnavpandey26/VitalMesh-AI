import { memo } from "react";
import type { LucideIcon } from "lucide-react";

import { Card, CardContent } from "@/components/ui/card";

interface StatCardProps {
  label: string;
  value: string | number;
  sublabel?: string;
  icon?: LucideIcon;
  tone?: "default" | "teal" | "warning" | "critical";
}

export const StatCard = memo(function StatCard({
  label,
  value,
  sublabel,
  tone = "default",
}: StatCardProps) {
  const valueToneClass = {
    default: "text-foreground",
    teal: "text-primary",
    warning: "text-amber-700 dark:text-amber-300",
    critical: "text-rose-700 dark:text-rose-300",
  }[tone];

  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-sm font-medium text-muted-foreground">{label}</p>
        <p className={`mt-1 font-mono text-2xl font-semibold tracking-tight tabular-nums ${valueToneClass}`}>
          {value}
        </p>
        {sublabel && (
          <p className="mt-1 text-xs text-muted-foreground">{sublabel}</p>
        )}
      </CardContent>
    </Card>
  );
});
