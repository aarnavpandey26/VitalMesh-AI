import { useMemo } from "react";

import { useTheme } from "@/context/ThemeContext";

export interface ChartThemeColors {
  gridStroke: string;
  tickColor: string;
  tooltipBg: string;
  tooltipBorder: string;
  actualStroke: string;
}

/**
 * Memoized Recharts color tokens synchronized with VitalMesh light/dark mode.
 */
export function useChartTheme(): ChartThemeColors {
  const { theme } = useTheme();
  return useMemo(
    () => ({
      gridStroke: theme === "dark" ? "#243247" : "#e2e8f0",
      tickColor: theme === "dark" ? "#94a3b8" : "#64748b",
      tooltipBg: theme === "dark" ? "#131d31" : "#ffffff",
      tooltipBorder: theme === "dark" ? "#25344b" : "#dce3ec",
      actualStroke: theme === "dark" ? "#cbd5e1" : "#1e293b",
    }),
    [theme]
  );
}
