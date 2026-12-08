import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, AlertTriangle, Bell, CheckCheck, Info, RefreshCw } from "lucide-react";
import { useNavigate } from "react-router-dom";

import { useAuth } from "@/context/AuthContext";
import { api } from "@/lib/api";
import { cn, formatDateTime } from "@/lib/utils";
import type { NotificationItem } from "@/types/api";

const READ_STORAGE_KEY = "vitalmesh_read_notifications_v1";

function loadReadIds(): Set<string> {
  try {
    const raw = localStorage.getItem(READ_STORAGE_KEY);
    if (!raw) return new Set();
    return new Set(JSON.parse(raw) as string[]);
  } catch {
    return new Set();
  }
}

export function NotificationCentre() {
  const { session } = useAuth();
  const navigate = useNavigate();
  const containerRef = useRef<HTMLDivElement>(null);

  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [readIds, setReadIds] = useState<Set<string>>(loadReadIds);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchNotifications = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.getNotifications(session.access_token);
      setItems(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load notifications.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    void fetchNotifications();
  }, [fetchNotifications]);

  useEffect(() => {
    function onPointerDown(e: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, []);

  const unreadCount = useMemo(
    () => items.filter((item) => !readIds.has(item.id)).length,
    [items, readIds]
  );

  const markRead = (id: string) => {
    setReadIds((prev) => {
      const next = new Set(prev);
      next.add(id);
      localStorage.setItem(READ_STORAGE_KEY, JSON.stringify([...next]));
      return next;
    });
  };

  const markAllRead = () => {
    setReadIds((prev) => {
      const next = new Set(prev);
      items.forEach((i) => next.add(i.id));
      localStorage.setItem(READ_STORAGE_KEY, JSON.stringify([...next]));
      return next;
    });
  };

  const handleOpenItem = (item: NotificationItem) => {
    markRead(item.id);
    setOpen(false);
    navigate(item.target_route);
  };

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-label="Open notification centre"
        className="relative flex h-8 w-8 items-center justify-center rounded-md border border-input bg-card text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
      >
        <Bell className="h-4 w-4" />
        {unreadCount > 0 && (
          <span className="absolute -right-1 -top-1 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-rose-600 px-1 font-mono text-[10px] font-semibold text-white">
            {unreadCount > 9 ? "9+" : unreadCount}
          </span>
        )}
      </button>

      {open && (
        <div className="absolute right-0 top-10 z-50 w-[340px] max-w-[90vw] overflow-hidden rounded-lg border border-border bg-popover shadow-lg">
          <div className="flex items-center justify-between border-b border-border px-3.5 py-2.5">
            <div>
              <p className="text-xs font-semibold text-foreground">Notification Centre</p>
              <p className="text-[11px] text-muted-foreground">
                {session?.active_hospital.code} &middot; {unreadCount} unread
              </p>
            </div>
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => void fetchNotifications()}
                title="Refresh alerts"
                aria-label="Refresh notifications"
                className="rounded p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
              </button>
              {unreadCount > 0 && (
                <button
                  type="button"
                  onClick={markAllRead}
                  title="Mark all as read"
                  className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium text-primary hover:bg-accent"
                >
                  <CheckCheck className="h-3.5 w-3.5" />
                  Read all
                </button>
              )}
            </div>
          </div>

          <div className="max-h-96 overflow-y-auto">
            {error ? (
              <div className="p-4 text-xs text-rose-600 dark:text-rose-400">{error}</div>
            ) : items.length === 0 ? (
              <div className="px-4 py-8 text-center text-xs text-muted-foreground">
                No active clinical alerts for this hospital.
              </div>
            ) : (
              <ul className="divide-y divide-border/60">
                {items.map((item) => {
                  const isUnread = !readIds.has(item.id);
                  const SeverityIcon =
                    item.severity === "CRITICAL"
                      ? AlertCircle
                      : item.severity === "WARNING"
                        ? AlertTriangle
                        : Info;
                  const iconColor =
                    item.severity === "CRITICAL"
                      ? "text-rose-600 dark:text-rose-400"
                      : item.severity === "WARNING"
                        ? "text-amber-600 dark:text-amber-400"
                        : "text-primary";

                  return (
                    <li key={item.id}>
                      <button
                        type="button"
                        onClick={() => handleOpenItem(item)}
                        className={cn(
                          "flex w-full items-start gap-2.5 px-3.5 py-2.5 text-left transition-colors hover:bg-muted/60",
                          isUnread && "bg-accent/35"
                        )}
                      >
                        <SeverityIcon className={cn("mt-0.5 h-4 w-4 shrink-0", iconColor)} />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <p className="truncate text-xs font-medium text-foreground">
                              {item.title}
                            </p>
                            {isUnread && (
                              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-primary" />
                            )}
                          </div>
                          <p className="mt-0.5 line-clamp-2 text-[11px] text-muted-foreground">
                            {item.message}
                          </p>
                          <p className="mt-1 text-[10px] text-muted-foreground/80">
                            {item.category} &middot; {formatDateTime(item.timestamp)}
                          </p>
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
