import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";

import { useAuth } from "@/context/AuthContext";
import { api } from "@/lib/api";
import type { CopilotChatResponse, CopilotMessageTurn, ExplainContext } from "@/types/api";

export interface CopilotFeedEntry {
  id: string;
  role: "user" | "assistant";
  content: string;
  response?: CopilotChatResponse;
  error?: string;
}

interface CopilotContextValue {
  isOpen: boolean;
  setIsOpen: (open: boolean) => void;
  messages: CopilotFeedEntry[];
  loading: boolean;
  suggestions: string[];
  geminiConfigured: boolean;
  modelName: string;
  askCopilot: (message: string, explainContext?: ExplainContext) => Promise<void>;
  explainRecommendation: (promptLabel: string, explainContext: ExplainContext) => Promise<void>;
  clearMessages: () => void;
}

const CopilotContext = createContext<CopilotContextValue | null>(null);

export function CopilotProvider({ children }: { children: React.ReactNode }) {
  const { session } = useAuth();
  const location = useLocation();

  const [isOpen, setIsOpen] = useState(false);
  const [messages, setMessages] = useState<CopilotFeedEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [geminiConfigured, setGeminiConfigured] = useState(false);
  const [modelName, setModelName] = useState("gemini-2.5-flash");

  const activeHospitalId = session?.active_hospital.id ?? null;
  const messagesRef = useRef<CopilotFeedEntry[]>([]);
  messagesRef.current = messages;

  // Clear conversation when switching active hospital so hospital scopes never mix
  useEffect(() => {
    setMessages([]);
  }, [activeHospitalId]);

  // Refresh contextual suggestions whenever route or hospital changes
  useEffect(() => {
    if (!session) return;
    let cancelled = false;
    api
      .getCopilotSuggestions(session.access_token, location.pathname)
      .then((res) => {
        if (cancelled) return;
        setSuggestions(res.suggestions);
        setGeminiConfigured(res.gemini_configured);
        setModelName(res.model_name);
      })
      .catch(() => {
        // Non-blocking
      });
    return () => {
      cancelled = true;
    };
  }, [session, location.pathname]);

  const askCopilot = useCallback(
    async (rawMessage: string, explainContext?: ExplainContext) => {
      const text = rawMessage.trim();
      if (!text || !session) return;

      setIsOpen(true);
      const userEntry: CopilotFeedEntry = {
        id: `u-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        role: "user",
        content: text,
      };
      const priorHistory: CopilotMessageTurn[] = messagesRef.current
        .slice(-6)
        .map((m) => ({ role: m.role, content: m.content }));

      setMessages((prev) => [...prev, userEntry]);
      setLoading(true);

      try {
        const res = await api.sendCopilotMessage(session.access_token, {
          message: text,
          current_page: location.pathname,
          history: priorHistory,
          explain_context: explainContext ?? null,
        });
        setMessages((prev) => [
          ...prev,
          {
            id: `a-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
            role: "assistant",
            content: res.answer,
            response: res,
          },
        ]);
      } catch (err) {
        setMessages((prev) => [
          ...prev,
          {
            id: `e-${Date.now()}`,
            role: "assistant",
            content: "Unable to query VitalMesh AI Copilot right now.",
            error: err instanceof Error ? err.message : "Request failed.",
          },
        ]);
      } finally {
        setLoading(false);
      }
    },
    [session, location.pathname]
  );

  const explainRecommendation = useCallback(
    async (promptLabel: string, explainContext: ExplainContext) => {
      await askCopilot(promptLabel, explainContext);
    },
    [askCopilot]
  );

  const clearMessages = useCallback(() => setMessages([]), []);

  return (
    <CopilotContext.Provider
      value={{
        isOpen,
        setIsOpen,
        messages,
        loading,
        suggestions,
        geminiConfigured,
        modelName,
        askCopilot,
        explainRecommendation,
        clearMessages,
      }}
    >
      {children}
    </CopilotContext.Provider>
  );
}

export function useCopilot() {
  const ctx = useContext(CopilotContext);
  if (!ctx) {
    throw new Error("useCopilot must be used inside CopilotProvider");
  }
  return ctx;
}
