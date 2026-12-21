"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Mic,
  MicOff,
  Send,
  ShieldAlert,
  ShoppingBag,
  Sparkles,
  Terminal,
} from "lucide-react";
import { Navbar } from "@/components/Navbar";
import {
  type Cart,
  getCartApi,
  getProfileApi,
  streamAgentChat,
  streamOrderStatus,
} from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";

interface ChatMsg {
  id: string;
  role: "user" | "assistant";
  content: string;
}

interface TraceItem {
  id: string;
  event: string;
  data: Record<string, unknown>;
}

interface ConfirmationPrompt {
  confirmation_id: string;
  total_amount: number;
  eta_minutes: number | null;
  requires_budget_reconfirm: boolean;
}

const QUICK_PROMPTS = [
  "I need paneer",
  "konchem spicy ga veg biryani",
  "show my cart",
  "Order D0001 from R001",
];

const ORDER_STEPS = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
];

const SPEECH_LANGS = [
  { label: "EN", code: "en-IN" },
  { label: "Hinglish", code: "hi-IN" },
  { label: "Telugu", code: "te-IN" },
];

interface SpeechRecognitionInstance {
  lang: string;
  interimResults: boolean;
  onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onend: (() => void) | null;
  onerror: (() => void) | null;
  start: () => void;
  stop: () => void;
}

export default function WorkspacePage() {
  const router = useRouter();
  const { token, hasHydrated, profile, setProfile } = useAuthStore();

  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMsg[]>([
    {
      id: "welcome",
      role: "assistant",
      content:
        "Hi! I'm Twiggy Genie. Tell me what you're craving in English, Hinglish, or Telugu—I'll enforce your dietary & allergen rules and preview every order before placing it.",
    },
  ]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);

  const [traces, setTraces] = useState<TraceItem[]>([]);
  const [traceOpen, setTraceOpen] = useState(true);
  const [expandedTraces, setExpandedTraces] = useState<Record<string, boolean>>({});

  const [cart, setCart] = useState<Cart | null>(null);
  const [pendingConf, setPendingConf] = useState<ConfirmationPrompt | null>(null);

  const [activeOrderId, setActiveOrderId] = useState<string | null>(null);
  const [orderStatus, setOrderStatus] = useState<string | null>(null);
  const [orderEta, setOrderEta] = useState<number | null>(null);
  const [orderEvents, setOrderEvents] = useState<{ status: string; timestamp: string }[]>([]);

  const [listening, setListening] = useState(false);
  const [speechLangIdx, setSpeechLangIdx] = useState(0);
  const recognitionRef = useRef<SpeechRecognitionInstance | null>(null);

  useEffect(() => {
    if (!hasHydrated) return;
    if (!token) {
      router.push("/login");
      return;
    }
    getProfileApi(token).then(setProfile).catch(() => {});
    getCartApi(token).then(setCart).catch(() => {});
  }, [hasHydrated, token, router, setProfile]);

  useEffect(() => {
    if (!token || !activeOrderId) return;
    const ctrl = new AbortController();
    streamOrderStatus(
      token,
      activeOrderId,
      (ev) => {
        if (ev.event === "order_status") {
          const st = String(ev.data.status || "");
          const eta = typeof ev.data.eta_minutes === "number" ? ev.data.eta_minutes : null;
          const ts = String(ev.data.timestamp || "");
          setOrderStatus(st);
          if (eta !== null) setOrderEta(eta);
          setOrderEvents((prev) =>
            prev.some((p) => p.status === st && p.timestamp === ts)
              ? prev
              : [...prev, { status: st, timestamp: ts }]
          );
        }
      },
      ctrl.signal
    ).catch(() => {});
    return () => ctrl.abort();
  }, [token, activeOrderId]);

  const sendMessage = async (text: string) => {
    if (!token || !text.trim() || sending) return;
    const userMsg: ChatMsg = {
      id: `${Date.now()}-u`,
      role: "user",
      content: text.trim(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setInput("");
    setSending(true);

    try {
      await streamAgentChat(
        token,
        { message: userMsg.content, session_id: sessionId },
        (ev) => {
          if (
            ev.event === "state_change" ||
            ev.event === "tool_call" ||
            ev.event === "tool_result" ||
            ev.event === "guardrail_blocked"
          ) {
            setTraces((prev) => [
              ...prev,
              { id: `${Date.now()}-${Math.random()}`, event: ev.event, data: ev.data },
            ]);
          }

          if (ev.event === "cart_update") {
            getCartApi(token).then(setCart).catch(() => {});
          }

          if (ev.event === "confirmation_required") {
            setPendingConf({
              confirmation_id: String(ev.data.confirmation_id || ""),
              total_amount: Number(ev.data.total_amount || 0),
              eta_minutes:
                typeof ev.data.eta_minutes === "number" ? ev.data.eta_minutes : null,
              requires_budget_reconfirm: Boolean(ev.data.requires_budget_reconfirm),
            });
          }

          if (ev.event === "done") {
            if (typeof ev.data.session_id === "string") {
              setSessionId(ev.data.session_id);
            }
            if (typeof ev.data.reply === "string") {
              setMessages((prev) => [
                ...prev,
                {
                  id: `${Date.now()}-a`,
                  role: "assistant",
                  content: String(ev.data.reply),
                },
              ]);
            }
            if (typeof ev.data.last_order_id === "string" && ev.data.last_order_id) {
              setActiveOrderId(ev.data.last_order_id);
              setPendingConf(null);
              getCartApi(token).then(setCart).catch(() => {});
            }
            if (!ev.data.pending_confirmation_id) {
              setPendingConf(null);
            }
          }
        }
      );
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: `${Date.now()}-err`,
          role: "assistant",
          content: err instanceof Error ? err.message : "Error communicating with Genie",
        },
      ]);
    } finally {
      setSending(false);
    }
  };

  const toggleVoice = () => {
    if (listening && recognitionRef.current) {
      recognitionRef.current.stop();
      setListening(false);
      return;
    }
    const win = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionInstance;
      webkitSpeechRecognition?: new () => SpeechRecognitionInstance;
    };
    const SpeechRec = win.SpeechRecognition || win.webkitSpeechRecognition;
    if (!SpeechRec) {
      alert("Web Speech API is not supported in this browser.");
      return;
    }
    const rec = new SpeechRec();
    rec.lang = SPEECH_LANGS[speechLangIdx].code;
    rec.interimResults = false;
    rec.onresult = (ev) => {
      const transcript = ev.results[0]?.[0]?.transcript || "";
      if (transcript) setInput(transcript);
    };
    rec.onend = () => setListening(false);
    rec.onerror = () => setListening(false);
    recognitionRef.current = rec;
    setListening(true);
    rec.start();
  };

  const budgetExceeded =
    (cart?.total_amount ?? 0) > 2000 ||
    (profile?.default_budget != null &&
      (cart?.total_amount ?? 0) > profile.default_budget);

  if (!hasHydrated || !token) return null;

  return (
    <div className="flex min-h-screen flex-col bg-[#FAF9F7]">
      <Navbar />

      <main className="mx-auto grid w-full max-w-[1440px] flex-1 grid-cols-1 gap-4 p-4 lg:grid-cols-12 lg:p-6">
        {/* Left/Center Panel: Streaming Chat & Voice */}
        <section className="flex h-[calc(100vh-120px)] flex-col rounded-2xl border border-zinc-200 bg-white shadow-xs lg:col-span-5">
          <div className="flex items-center justify-between border-b border-zinc-100 px-4 py-3">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-[#EA580C]" />
              <h2 className="text-sm font-bold text-[#18181B]">Genie Chat</h2>
            </div>
            <button
              type="button"
              onClick={() => setSpeechLangIdx((i) => (i + 1) % SPEECH_LANGS.length)}
              className="rounded-full border border-zinc-200 bg-[#FAF9F7] px-2.5 py-0.5 text-[11px] font-semibold text-zinc-700 hover:border-[#EA580C]"
              title="Switch voice recognition language"
            >
              Voice: {SPEECH_LANGS[speechLangIdx].label}
            </button>
          </div>

          <div className="flex-1 space-y-3 overflow-y-auto p-4">
            {messages.map((m) => (
              <div
                key={m.id}
                className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}
              >
                <div
                  className={`max-w-[85%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed ${
                    m.role === "user"
                      ? "bg-[#EA580C] text-white"
                      : "border border-zinc-200 bg-[#FAF9F7] text-[#18181B]"
                  }`}
                >
                  {m.content}
                </div>
              </div>
            ))}

            {pendingConf && (
              <div className="rounded-2xl border border-orange-200 bg-orange-50/70 p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold uppercase tracking-wide text-[#EA580C]">
                    Confirmation Required
                  </span>
                  <span className="text-sm font-bold text-[#18181B]">
                    ₹{pendingConf.total_amount.toFixed(2)}
                  </span>
                </div>
                <p className="mt-1 text-xs text-zinc-600">
                  ETA: {pendingConf.eta_minutes ?? "—"} mins
                </p>
                {pendingConf.requires_budget_reconfirm && (
                  <p className="mt-2 flex items-center gap-1.5 text-xs font-semibold text-[#DC2626]">
                    <AlertTriangle className="h-3.5 w-3.5" />
                    Exceeds ₹2,000 or your default budget threshold
                  </p>
                )}
                <div className="mt-3 flex gap-2">
                  <button
                    type="button"
                    disabled={sending}
                    onClick={() => sendMessage("yes")}
                    className="rounded-xl bg-[#EA580C] px-4 py-1.5 text-xs font-semibold text-white hover:bg-orange-700 disabled:opacity-50"
                  >
                    Confirm & Place Order
                  </button>
                  <button
                    type="button"
                    disabled={sending}
                    onClick={() => sendMessage("no")}
                    className="rounded-xl border border-zinc-200 bg-white px-3 py-1.5 text-xs font-semibold text-zinc-700 hover:bg-zinc-50"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className="border-t border-zinc-100 p-3">
            <div className="mb-2.5 flex flex-wrap gap-1.5">
              {QUICK_PROMPTS.map((q) => (
                <button
                  key={q}
                  type="button"
                  disabled={sending}
                  onClick={() => sendMessage(q)}
                  className="rounded-full border border-zinc-200 bg-[#FAF9F7] px-2.5 py-1 text-[11px] font-medium text-zinc-700 transition hover:border-[#EA580C] hover:text-[#EA580C]"
                >
                  {q}
                </button>
              ))}
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                sendMessage(input);
              }}
              className="flex items-center gap-2"
            >
              <button
                type="button"
                onClick={toggleVoice}
                className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border transition ${
                  listening
                    ? "animate-pulse border-[#EA580C] bg-orange-50 text-[#EA580C]"
                    : "border-zinc-200 bg-[#FAF9F7] text-zinc-600 hover:text-[#18181B]"
                }`}
                title="Voice input"
              >
                {listening ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
              </button>

              <input
                type="text"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Ask Genie in English, Hinglish, or Telugu..."
                className="flex-1 rounded-xl border border-zinc-200 bg-[#FAF9F7] px-3.5 py-2 text-sm outline-none focus:border-[#EA580C]"
              />

              <button
                type="submit"
                disabled={sending || !input.trim()}
                className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[#EA580C] text-white transition hover:bg-orange-700 disabled:opacity-50"
              >
                <Send className="h-4 w-4" />
              </button>
            </form>
          </div>
        </section>

        {/* Middle Panel: Live Tool-Call Trace (G1) */}
        <section className="flex flex-col rounded-2xl border border-zinc-200 bg-white shadow-xs lg:col-span-4 lg:h-[calc(100vh-120px)]">
          <button
            type="button"
            onClick={() => setTraceOpen((v) => !v)}
            className="flex items-center justify-between border-b border-zinc-100 px-4 py-3 text-left"
          >
            <div className="flex items-center gap-2">
              <Terminal className="h-4 w-4 text-zinc-600" />
              <h2 className="text-sm font-bold text-[#18181B]">
                Live MCP Tool Trace ({traces.length})
              </h2>
            </div>
            <span className="lg:hidden">
              {traceOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
            </span>
          </button>

          {traceOpen && (
            <div className="flex-1 space-y-2.5 overflow-y-auto p-4">
              {traces.length === 0 && (
                <p className="text-xs text-zinc-400">
                  MCP tool calls, state transitions, and guardrail blocks will stream here in real time.
                </p>
              )}
              {traces.map((t) => {
                const isBlocked = t.event === "guardrail_blocked";
                const isExpanded = Boolean(expandedTraces[t.id]);
                const toolName = typeof t.data.tool === "string" ? t.data.tool : t.event;
                const badgeIcon = isBlocked ? "✕" : t.event === "tool_result" ? "✓" : "•";
                return (
                  <div
                    key={t.id}
                    className={`rounded-xl border text-xs ${
                      isBlocked
                        ? "border-red-300 bg-red-50 text-[#DC2626]"
                        : "border-zinc-200 bg-[#FAF9F7] text-zinc-700"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedTraces((prev) => ({ ...prev, [t.id]: !prev[t.id] }))
                      }
                      className="flex w-full items-center justify-between px-3 py-2 text-left font-semibold"
                    >
                      <span className="flex items-center gap-1.5">
                        {isBlocked && <ShieldAlert className="h-3.5 w-3.5 shrink-0" />}
                        <span className="font-mono text-[11px]">
                          {toolName} {badgeIcon}
                        </span>
                        <span className="text-[10px] font-normal uppercase opacity-70">
                          {t.event}
                        </span>
                      </span>
                      {isExpanded ? (
                        <ChevronUp className="h-3.5 w-3.5 opacity-60" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5 opacity-60" />
                      )}
                    </button>
                    {isBlocked && typeof t.data.reason === "string" && !isExpanded && (
                      <p className="px-3 pb-2 text-[11px] font-medium">{t.data.reason}</p>
                    )}
                    {isExpanded && (
                      <pre className="overflow-x-auto whitespace-pre-wrap border-t border-zinc-200/70 px-3 py-2 font-mono text-[11px] opacity-90">
                        {JSON.stringify(t.data, null, 2)}
                      </pre>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>

        {/* Right Panel: Live Cart & Order Tracker (G3) */}
        <section className="flex flex-col gap-4 lg:col-span-3 lg:h-[calc(100vh-120px)]">
          {/* Cart Card */}
          <div className="flex flex-1 flex-col rounded-2xl border border-zinc-200 bg-white p-4 shadow-xs">
            <div className="mb-3 flex items-center justify-between border-b border-zinc-100 pb-2.5">
              <div className="flex items-center gap-2">
                <ShoppingBag className="h-4 w-4 text-[#EA580C]" />
                <h2 className="text-sm font-bold text-[#18181B]">Live Cart</h2>
              </div>
              {cart && (
                <span className="rounded-full bg-zinc-100 px-2 py-0.5 text-[11px] font-semibold text-zinc-600">
                  v{cart.version}
                </span>
              )}
            </div>

            {budgetExceeded && (
              <div className="mb-3 flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-2.5 text-xs font-medium text-[#DC2626]">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>
                  Subtotal exceeds ₹2,000 or your default budget (₹
                  {profile?.default_budget ?? 2000}). Explicit confirmation required.
                </span>
              </div>
            )}

            <div className="flex-1 space-y-2 overflow-y-auto">
              {!cart || cart.items.length === 0 ? (
                <p className="text-xs text-zinc-400">Your cart is empty.</p>
              ) : (
                cart.items.map((item) => (
                  <div
                    key={item.id}
                    className="flex items-center justify-between rounded-xl border border-zinc-100 bg-[#FAF9F7] px-3 py-2 text-xs"
                  >
                    <div>
                      <p className="font-semibold text-[#18181B]">{item.dish_name}</p>
                      <p className="text-zinc-500">
                        {item.quantity} × ₹{item.unit_price}
                      </p>
                    </div>
                    <span className="font-bold text-[#18181B]">
                      ₹{item.line_total.toFixed(0)}
                    </span>
                  </div>
                ))
              )}
            </div>

            {cart && cart.items.length > 0 && (
              <div className="mt-3 border-t border-zinc-100 pt-3">
                <div className="mb-2 flex items-center justify-between text-xs text-zinc-500">
                  <span>Restaurant</span>
                  <span className="font-semibold text-[#18181B]">
                    {cart.restaurant_id}
                  </span>
                </div>
                <div className="mb-3 flex items-center justify-between text-sm font-bold text-[#18181B]">
                  <span>Subtotal</span>
                  <span>₹{cart.total_amount.toFixed(2)}</span>
                </div>
                {pendingConf && (
                  <button
                    type="button"
                    disabled={sending}
                    onClick={() => sendMessage("yes")}
                    className="w-full rounded-xl bg-[#EA580C] py-2 text-xs font-semibold text-white hover:bg-orange-700 disabled:opacity-50"
                  >
                    Confirm & Place Order
                  </button>
                )}
              </div>
            )}
          </div>

          {/* Live Order Tracker Card (G3) */}
          <div className="rounded-2xl border border-zinc-200 bg-white p-4 shadow-xs">
            <div className="mb-3 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Clock className="h-4 w-4 text-[#16A34A]" />
                <h2 className="text-sm font-bold text-[#18181B]">Live Order Tracker</h2>
              </div>
              {orderEta !== null && (
                <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-[#16A34A]">
                  ETA {orderEta}m
                </span>
              )}
            </div>

            {!activeOrderId ? (
              <p className="text-xs text-zinc-400">
                Place an order to watch live status transitions here.
              </p>
            ) : (
              <div className="space-y-2">
                <p className="font-mono text-[11px] text-zinc-500">
                  Order: {activeOrderId.slice(0, 8)}…
                </p>
                <div className="space-y-1.5">
                  {ORDER_STEPS.map((step) => {
                    const currentIdx = ORDER_STEPS.indexOf(orderStatus || "PLACED");
                    const stepIdx = ORDER_STEPS.indexOf(step);
                    const reached =
                      orderStatus === "CANCELLED"
                        ? false
                        : stepIdx <= currentIdx;
                    return (
                      <div key={step} className="flex items-center gap-2 text-xs">
                        <CheckCircle2
                          className={`h-3.5 w-3.5 ${
                            reached ? "text-[#16A34A]" : "text-zinc-300"
                          }`}
                        />
                        <span
                          className={
                            reached ? "font-semibold text-[#18181B]" : "text-zinc-400"
                          }
                        >
                          {step.replaceAll("_", " ")}
                        </span>
                      </div>
                    );
                  })}
                  {orderStatus === "CANCELLED" && (
                    <p className="text-xs font-bold text-[#DC2626]">CANCELLED</p>
                  )}
                </div>
                {orderEvents.length > 0 && (
                  <p className="pt-1 text-[10px] text-zinc-400">
                    Last update:{" "}
                    {new Date(
                      orderEvents[orderEvents.length - 1].timestamp
                    ).toLocaleTimeString()}
                  </p>
                )}
              </div>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}
