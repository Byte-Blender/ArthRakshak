// File: frontend/src/pages/Guide.jsx
import { useEffect, useRef, useState } from "react";
import axios from "axios";

import { API_BASE, authHeaders, useAuth } from "../auth";
import { Button, COLORS, RichText, inputStyle } from "../ui";

const SUGGESTIONS = [
  "How do I start an emergency fund?",
  "What is a healthy savings rate?",
  "How can I improve my CIBIL score?",
  "Which government scheme helps small savers?",
];

function isTransportFailure(err) {
  return (
    err?.code === "ERR_NETWORK" ||
    err?.name === "TypeError" ||
    (!err?.response && !err?.message)
  );
}

function errorText(err) {
  const detail = err?.response?.data?.detail;
  if (detail) return `Backend error: ${detail}`;

  if (isTransportFailure(err)) {
    return (
      "Backend not reachable. If it is on a free host, the server may be " +
      "asleep and take up to a minute to wake up — press Retry."
    );
  }

  if (err?.message) return `Backend error: ${err.message}`;
  return "Request failed.";
}

export default function Guide() {
  const { user } = useAuth();

  const [sessions, setSessions] = useState([]);
  const [activeSessionId, setActiveSessionId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [sending, setSending] = useState(false);

  const endRef = useRef(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, sending]);

  useEffect(() => {
    const init = async () => {
      try {
        const res = await axios.get(`${API_BASE}/chat/sessions`);
        if (res.data.length > 0) {
          setSessions(res.data);
          await selectSession(res.data[0].id);
        } else {
          await startNewChat();
        }
      } catch (err) {
        setError(errorText(err));
        setLoading(false);
      }
    };
    init();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const startNewChat = async () => {
    try {
      const res = await axios.post(`${API_BASE}/chat/sessions`);
      const session = res.data;
      setSessions((prev) => [session, ...prev]);
      setActiveSessionId(session.id);
      setMessages([]);
      setError(null);
      setLoading(false);
    } catch (err) {
      setError(errorText(err));
      setLoading(false);
    }
  };

  const selectSession = async (sessionId) => {
    setActiveSessionId(sessionId);
    setLoading(true);
    setError(null);
    try {
      const res = await axios.get(`${API_BASE}/chat/history/${sessionId}`);
      setMessages(res.data);
    } catch (err) {
      setMessages([]);
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  };

  const deleteSession = async (sessionId, event) => {
    event.stopPropagation();
    try {
      await axios.delete(`${API_BASE}/chat/sessions/${sessionId}`);
    } catch {
      // remove from the UI anyway; the next refresh corrects it
    }

    const remaining = sessions.filter((item) => item.id !== sessionId);
    setSessions(remaining);

    if (sessionId === activeSessionId) {
      if (remaining.length > 0) {
        selectSession(remaining[0].id);
      } else {
        startNewChat();
      }
    }
  };

  const sendMessage = async (override) => {
    const text = (override ?? input).trim();
    if (!text || !activeSessionId || sending) return;

    setError(null);
    setInput("");
    setSending(true);

    setMessages((prev) => [
      ...prev,
      { role: "user", text },
      { role: "bot", text: "" },
    ]);

    let answer = "";
    let sources = [];

    const renderAnswer = (next, nextSources) => {
      setMessages((prev) => {
        const copy = [...prev];
        copy[copy.length - 1] = {
          role: "bot",
          text: next,
          sources: nextSources ?? sources,
        };
        return copy;
      });
    };

    try {
      const response = await fetch(`${API_BASE}/chat/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ message: text, session_id: activeSessionId }),
      });

      if (!response.ok || !response.body) {
        // A backend that predates /chat/stream answers 404 here. Fall back to
        // the non-streaming route so a staggered deploy does not break chat.
        if (response.status === 404 || response.status === 405) {
          const res = await axios.post(`${API_BASE}/chat`, {
            message: text,
            session_id: activeSessionId,
          });
          answer = res.data.reply;
          sources = res.data.sources || [];
          renderAnswer(answer, sources);
          refreshSessions();
          return;
        }

        let detail = `Request failed (${response.status}).`;
        try {
          const payload = await response.json();
          if (payload.detail) detail = payload.detail;
        } catch {
          // non-JSON error body
        }
        throw new Error(detail);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      const handleFrame = (frame) => {
        const line = frame.split("\n").find((row) => row.startsWith("data:"));
        if (!line) return;

        let payload;
        try {
          payload = JSON.parse(line.slice(5).trim());
        } catch {
          return;
        }

        if (payload.type === "sources") {
          sources = payload.sources || [];
        } else if (payload.type === "delta") {
          answer += payload.text;
          renderAnswer(answer, sources);
        } else if (payload.type === "done") {
          answer = payload.reply;
          renderAnswer(answer, sources);
        } else if (payload.type === "error") {
          setError(`Backend error: ${payload.detail}`);
        }
      };

      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });

        let boundary;
        while ((boundary = buffer.indexOf("\n\n")) !== -1) {
          handleFrame(buffer.slice(0, boundary));
          buffer = buffer.slice(boundary + 2);
        }
      }

      if (buffer.trim()) handleFrame(buffer);

      if (!answer) {
        setMessages((prev) => {
          const copy = [...prev];
          if (copy.length && copy[copy.length - 1].role === "bot" && !copy[copy.length - 1].text) {
            copy.pop();
          }
          return copy;
        });
      }

      refreshSessions();
    } catch (err) {
      setMessages((prev) => {
        const copy = [...prev];
        if (copy.length && copy[copy.length - 1].role === "bot" && !copy[copy.length - 1].text) {
          copy.pop();
        }
        return copy;
      });
      setError(errorText(err));
    } finally {
      setSending(false);
    }
  };

  const refreshSessions = async () => {
    try {
      const res = await axios.get(`${API_BASE}/chat/sessions`);
      setSessions(res.data);
    } catch {
      // harmless: the sidebar keeps its last known state
    }
  };

  return (
    <div
      style={{
        display: "flex",
        height: "calc(100vh - 60px)",
        overflow: "hidden",
      }}
    >
      <aside
        style={{
          width: 260,
          flexShrink: 0,
          background: COLORS.dark,
          color: "#fff",
          display: "flex",
          flexDirection: "column",
          padding: 12,
        }}
      >
        <button
          onClick={startNewChat}
          style={{
            padding: "10px 14px",
            borderRadius: 8,
            border: "1px solid rgba(143,136,255,.7)",
            background: "rgba(108,99,255,.18)",
            color: "#fff",
            fontWeight: 600,
            cursor: "pointer",
            marginBottom: 12,
            textAlign: "left",
          }}
        >
          + New chat
        </button>

        <div style={{ fontSize: 11, letterSpacing: 1, color: "rgba(255,255,255,.45)", margin: "2px 6px 8px" }}>
          YOUR CHATS
        </div>

        <div style={{ overflowY: "auto", flex: 1 }}>
          {sessions.length === 0 && (
            <div style={{ fontSize: 12, color: "rgba(255,255,255,.5)", padding: 8 }}>
              No chats yet.
            </div>
          )}

          {sessions.map((session) => {
            const active = session.id === activeSessionId;
            return (
              <div
                key={session.id}
                onClick={() => selectSession(session.id)}
                style={{
                  padding: "9px 10px",
                  borderRadius: 8,
                  marginBottom: 5,
                  cursor: "pointer",
                  background: active ? COLORS.primary : "transparent",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 8,
                  fontSize: 13,
                }}
              >
                <span
                  style={{
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  {session.title || "New Chat"}
                </span>
                <span
                  onClick={(event) => deleteSession(session.id, event)}
                  title="Delete chat"
                  style={{ opacity: 0.55, fontSize: 12 }}
                >
                  ✕
                </span>
              </div>
            );
          })}
        </div>

        <div
          style={{
            borderTop: "1px solid rgba(255,255,255,.12)",
            paddingTop: 10,
            fontSize: 11,
            color: "rgba(255,255,255,.5)",
            lineHeight: 1.5,
          }}
        >
          Signed in as
          <div style={{ color: "#fff", fontSize: 12, marginTop: 2 }}>
            {user?.name || user?.email}
          </div>
          <div style={{ marginTop: 6 }}>Chats are saved to this account.</div>
        </div>
      </aside>

      <main
        style={{
          flex: 1,
          display: "flex",
          flexDirection: "column",
          maxWidth: 860,
          width: "100%",
          margin: "0 auto",
          padding: 20,
          boxSizing: "border-box",
          minWidth: 0,
        }}
      >
        <header style={{ marginBottom: 10 }}>
          <h2 style={{ margin: 0, fontSize: 22 }}>Guide</h2>
          <p style={{ margin: "3px 0 0", color: COLORS.muted, fontSize: 13 }}>
            Plain-language answers on savings, credit, loans and schemes.
          </p>
        </header>

        {error && (
          <div
            style={{
              background: COLORS.redSoft,
              border: "1px solid #e0a0a0",
              color: COLORS.red,
              borderRadius: 8,
              padding: "9px 12px",
              marginBottom: 10,
              fontSize: 13,
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 10,
            }}
          >
            <span>{error}</span>
            <Button
              variant="danger"
              onClick={() => {
                setError(null);
                if (activeSessionId) selectSession(activeSessionId);
                else window.location.reload();
              }}
              style={{ padding: "4px 10px", fontSize: 12 }}
            >
              Retry
            </Button>
          </div>
        )}

        <div
          style={{
            flex: 1,
            overflowY: "auto",
            border: `1px solid ${COLORS.line}`,
            background: "#fff",
            padding: 16,
            borderRadius: 12,
          }}
        >
          {loading && (
            <div style={{ textAlign: "center", color: COLORS.muted, marginTop: 24 }}>
              Loading conversation…
            </div>
          )}

          {!loading && messages.length === 0 && (
            <div style={{ marginTop: 18 }}>
              <p style={{ color: COLORS.muted, marginTop: 0 }}>
                Ask Guide anything. It will explain it simply and end with one
                thing you can do today.
              </p>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                {SUGGESTIONS.map((text) => (
                  <button
                    key={text}
                    onClick={() => sendMessage(text)}
                    style={{
                      padding: "7px 12px",
                      borderRadius: 999,
                      border: `1px solid ${COLORS.line}`,
                      background: COLORS.blueSoft,
                      color: COLORS.primaryDark,
                      fontSize: 12,
                      cursor: "pointer",
                    }}
                  >
                    {text}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((message, index) => (
            <div
              key={index}
              style={{
                display: "flex",
                justifyContent: message.role === "user" ? "flex-end" : "flex-start",
                marginBottom: 10,
              }}
            >
              <div
                style={{
                  maxWidth: "82%",
                  padding: "10px 13px",
                  borderRadius:
                    message.role === "user"
                      ? "14px 14px 4px 14px"
                      : "14px 14px 14px 4px",
                  background: message.role === "user" ? COLORS.primary : "#f4f5fa",
                  color: message.role === "user" ? "#fff" : COLORS.text,
                  fontSize: 14,
                  lineHeight: 1.55,
                  whiteSpace: message.role === "user" ? "pre-wrap" : "normal",
                }}
              >
                {message.role === "user" ? (
                  message.text
                ) : message.text ? (
                  <RichText text={message.text} />
                ) : (
                  <span style={{ color: COLORS.muted }}>
                    {sending ? "Guide is thinking…" : "…"}
                  </span>
                )}

                {message.role === "bot" && message.sources?.length > 0 && (
                  <div
                    style={{
                      marginTop: 10,
                      paddingTop: 8,
                      borderTop: `1px solid ${COLORS.line}`,
                      fontSize: 11,
                      color: COLORS.muted,
                      lineHeight: 1.5,
                    }}
                  >
                    <div style={{ fontWeight: 600, marginBottom: 3 }}>
                      Sources
                    </div>
                    {message.sources.map((src) => (
                      <div key={src.index}>
                        [{src.index}] {src.source}
                        {src.page ? `, page ${src.page}` : ""}
                        {src.section ? ` — ${src.section}` : ""}
                        {typeof src.similarity === "number"
                          ? ` (match ${Math.round(src.similarity * 100)}%)`
                          : ""}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ))}

          <div ref={endRef} />
        </div>

        <div style={{ display: "flex", gap: 10, marginTop: 12, alignItems: "flex-end" }}>
          <textarea
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                sendMessage();
              }
            }}
            placeholder="Ask Guide…  (Enter to send, Shift+Enter for a new line)"
            rows={2}
            style={{ ...inputStyle, resize: "none", flex: 1 }}
          />
          <Button onClick={() => sendMessage()} disabled={sending || !input.trim()}>
            {sending ? "…" : "Send"}
          </Button>
        </div>
      </main>
    </div>
  );
}
