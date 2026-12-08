import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  ArrowRight,
  Bot,
  Database,
  Loader2,
  Maximize2,
  MessageSquare,
  Minimize2,
  Send,
  Trash2,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useAuth } from "@/context/AuthContext";
import { useCopilot } from "@/context/CopilotContext";

function renderFormattedText(text: string) {
  return text.split("\n").map((line, idx) => {
    const segments = line.split(/(\*\*[^*]+\*\*)/g);
    return (
      <p key={idx} className={idx > 0 ? "mt-1" : undefined}>
        {segments.map((seg, sIdx) =>
          seg.startsWith("**") && seg.endsWith("**") ? (
            <strong key={sIdx} className="font-semibold text-foreground">
              {seg.slice(2, -2)}
            </strong>
          ) : (
            <span key={sIdx}>{seg}</span>
          )
        )}
      </p>
    );
  });
}

export function CopilotPanel() {
  const { session } = useAuth();
  const {
    isOpen,
    setIsOpen,
    messages,
    loading,
    suggestions,
    geminiConfigured,
    modelName,
    askCopilot,
    clearMessages,
  } = useCopilot();
  const navigate = useNavigate();

  const [input, setInput] = useState("");
  const [expandedWide, setExpandedWide] = useState(false);
  const feedEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (isOpen) {
      feedEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages, loading, isOpen]);

  if (!session) return null;

  const handleSend = () => {
    if (!input.trim() || loading) return;
    const text = input;
    setInput("");
    void askCopilot(text);
  };

  if (!isOpen) {
    return (
      <div className="fixed bottom-5 right-5 z-40">
        <Button
          variant="outline"
          onClick={() => setIsOpen(true)}
          aria-label="Open Supply Assistant"
          className="h-10 gap-2 rounded-lg border-border bg-card px-3.5 text-sm font-medium text-foreground shadow-sm hover:bg-muted"
        >
          <MessageSquare className="h-4 w-4 text-muted-foreground" />
          <span>Supply Assistant</span>
        </Button>
      </div>
    );
  }

  return (
    <div
      className={`fixed bottom-5 right-5 z-50 flex flex-col overflow-hidden rounded-xl border border-border bg-card text-card-foreground shadow-2xl transition-all ${
        expandedWide
          ? "h-[640px] max-h-[85vh] w-[580px] max-w-[calc(100vw-2rem)]"
          : "h-[560px] max-h-[82vh] w-[420px] max-w-[calc(100vw-2rem)]"
      }`}
      role="dialog"
      aria-label="VitalMesh AI Copilot"
    >
      {/* Header */}
      <div className="flex items-center justify-between border-b border-border bg-muted/40 px-3.5 py-2.5">
        <div className="flex items-center gap-2">
          <div className="flex h-7 w-7 items-center justify-center rounded-md bg-teal-600 text-white">
            <Bot className="h-4 w-4" />
          </div>
          <div>
            <div className="flex items-center gap-1.5">
              <span className="text-xs font-semibold text-foreground">VitalMesh AI Copilot</span>
              <Badge variant="outline" className="px-1.5 py-0 text-[10px]">
                {session.active_hospital.code}
              </Badge>
            </div>
            <p className="text-xs text-muted-foreground">
              Read-only hospital supply assistant ·{" "}
              {geminiConfigured ? `Gemini (${modelName})` : "Local Grounded Engine"}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-1">
          {messages.length > 0 && (
            <Button
              size="icon"
              variant="ghost"
              className="h-7 w-7"
              onClick={clearMessages}
              title="Clear conversation"
              aria-label="Clear conversation"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </Button>
          )}
          <Button
            size="icon"
            variant="ghost"
            className="h-7 w-7"
            onClick={() => setExpandedWide((w) => !w)}
            title={expandedWide ? "Compact width" : "Expand width"}
            aria-label={expandedWide ? "Compact width" : "Expand width"}
          >
            {expandedWide ? (
              <Minimize2 className="h-3.5 w-3.5" />
            ) : (
              <Maximize2 className="h-3.5 w-3.5" />
            )}
          </Button>
          <Button
            size="icon"
            variant="ghost"
            className="h-7 w-7"
            onClick={() => setIsOpen(false)}
            title="Close Copilot"
            aria-label="Close Copilot"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>
      </div>

      {/* Feed */}
      <div className="flex-1 space-y-3 overflow-y-auto px-3.5 py-3 text-xs">
        {messages.length === 0 ? (
          <div className="space-y-3 py-2">
            <div className="rounded-lg border border-border bg-muted/30 p-3 text-muted-foreground">
              <p className="font-medium text-foreground">
                Ask about live stock, forecasts, expiry risks, transfers, or procurement for{" "}
                {session.active_hospital.name}.
              </p>
              <p className="mt-1 text-[11px]">
                Every answer is grounded in live hospital-scoped database records and deterministic
                supply engines. Read-only — never modifies inventory autonomously.
              </p>
            </div>

            {suggestions.length > 0 && (
              <div className="space-y-1.5">
                <p className="text-[11px] font-medium text-muted-foreground">
                  Suggested for this page
                </p>
                <div className="flex flex-col gap-1.5">
                  {suggestions.map((q) => (
                    <button
                      key={q}
                      type="button"
                      onClick={() => void askCopilot(q)}
                      className="rounded-md border border-border bg-background px-3 py-2 text-left text-xs text-foreground transition-colors hover:border-teal-500/60 hover:bg-teal-50/40 dark:hover:bg-teal-950/20"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          messages.map((m) => (
            <div
              key={m.id}
              className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}
            >
              <div
                className={`max-w-[94%] rounded-lg px-3 py-2 ${
                  m.role === "user"
                    ? "bg-teal-600 text-white"
                    : "border border-border bg-muted/35 text-foreground"
                }`}
              >
                <div className="leading-relaxed">{renderFormattedText(m.content)}</div>

                {m.error && (
                  <p className="mt-1.5 text-[11px] text-red-600 dark:text-red-400">{m.error}</p>
                )}

                {m.response && (
                  <div className="mt-2.5 space-y-2.5">
                    {/* Key Metrics */}
                    {m.response.key_metrics.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {m.response.key_metrics.map((km, idx) => (
                          <div
                            key={idx}
                            className="rounded border border-border bg-background px-2 py-1 text-[10px]"
                          >
                            <span className="text-muted-foreground">{km.label}: </span>
                            <span className="font-mono font-semibold text-foreground">
                              {km.value}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}

                    {/* Structured Tables */}
                    {m.response.tables.map((tbl, tIdx) => (
                      <div
                        key={tIdx}
                        className="overflow-x-auto rounded border border-border bg-background"
                      >
                        <div className="border-b border-border bg-muted/40 px-2 py-1 text-[10px] font-semibold text-foreground">
                          {tbl.title}
                        </div>
                        <table className="w-full text-left text-[10px]">
                          <thead>
                            <tr className="border-b border-border text-muted-foreground">
                              {tbl.columns.map((c, cIdx) => (
                                <th key={cIdx} className="px-2 py-1 font-medium">
                                  {c}
                                </th>
                              ))}
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border/60">
                            {tbl.rows.map((row, rIdx) => (
                              <tr key={rIdx}>
                                {row.map((cell, cIdx) => (
                                  <td key={cIdx} className="px-2 py-1 font-mono text-foreground">
                                    {cell}
                                  </td>
                                ))}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ))}

                    {/* Recommended Actions */}
                    {m.response.recommended_actions.length > 0 && (
                      <div className="rounded border border-teal-200/80 bg-teal-50/50 px-2.5 py-1.5 text-[11px] text-teal-950 dark:border-teal-900 dark:bg-teal-950/25 dark:text-teal-100">
                        <p className="font-semibold">Recommended next action:</p>
                        {m.response.recommended_actions.map((a, aIdx) => (
                          <p key={aIdx} className="mt-0.5">
                            • {a}
                          </p>
                        ))}
                      </div>
                    )}

                    {/* Page Links */}
                    {m.response.page_links.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {m.response.page_links.map((lnk) => (
                          <Button
                            key={lnk.route}
                            size="sm"
                            variant="outline"
                            onClick={() => navigate(lnk.route)}
                            className="h-6 gap-1 px-2 text-[10px]"
                          >
                            <span>{lnk.label}</span>
                            <ArrowRight className="h-2.5 w-2.5" />
                          </Button>
                        ))}
                      </div>
                    )}

                    {/* Data Sources & Timestamp */}
                    {m.response.data_sources.length > 0 && (
                      <div className="border-t border-border/70 pt-1.5 text-[10px] text-muted-foreground">
                        {m.response.data_sources.map((ds, dIdx) => (
                          <div key={dIdx} className="flex items-center gap-1">
                            <Database className="h-2.5 w-2.5 shrink-0" />
                            <span>
                              {ds.tool_name} · {ds.summary} ({ds.retrieved_at.slice(11, 19)} UTC)
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          ))
        )}

        {loading && (
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-teal-600" />
            <span>Querying live hospital data...</span>
          </div>
        )}
        <div ref={feedEndRef} />
      </div>

      {/* Input Footer */}
      <div className="border-t border-border bg-background p-2.5">
        <div className="flex items-center gap-2">
          <Input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSend();
              }
            }}
            placeholder="Ask about stockouts, expiry, donors, POs..."
            disabled={loading}
            className="h-9 text-xs"
            aria-label="Ask VitalMesh AI Copilot"
          />
          <Button
            size="sm"
            onClick={handleSend}
            disabled={loading || !input.trim()}
            className="h-9 bg-teal-600 px-3 text-white hover:bg-teal-700"
            aria-label="Send message"
          >
            <Send className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>
    </div>
  );
}
