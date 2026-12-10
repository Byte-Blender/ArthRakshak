// File: frontend/src/pages/Laxmi.jsx | Location: frontend/src/pages/Laxmi.jsx
import { useState, useEffect } from "react";
import axios from "axios";
 
const API_BASE = import.meta.env.VITE_API_BASE || "http://localhost:8000";
 
// Turn a failed request into something a human can act on.
// Covers both axios errors (session/history calls) and fetch failures from the
// streaming endpoint, which throw plain Errors carrying the backend's detail.
function isTransportFailure(err) {
  return (
    err?.code === "ERR_NETWORK" ||
    err?.name === "TypeError" || // fetch: "Failed to fetch"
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
 
export default function Laxmi() {
  const [sessions, setSessions] = useState([]);
  const [activeSessionId, setActiveSessionId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [sending, setSending] = useState(false);
 
  // On first load: fetch all sessions, pick the most recent one (or create one if none exist)
  useEffect(() => {
    const init = async () => {
      try {
        const res = await axios.get(`${API_BASE}/chat/sessions`);
        if (res.data.length > 0) {
          setSessions(res.data);
          selectSession(res.data[0].id, res.data);
        } else {
          await startNewChat();
        }
      } catch (err) {
        // Backend unreachable or still booting. Free-tier hosts sleep, so the
        // first request can take up to ~90s — worth saying out loud instead of
        // showing an empty conversation.
        setError(errorText(err));
        setLoading(false);
      }
    };
    init();
  }, []);
 
  const refreshSessions = async () => {
    try {
      const res = await axios.get(`${API_BASE}/chat/sessions`);
      setSessions(res.data);
      return res.data;
    } catch (err) {
      return sessions;
    }
  };
 
  const selectSession = async (sessionId, sessionList = sessions) => {
    setActiveSessionId(sessionId);
    setLoading(true);
    try {
      const res = await axios.get(`${API_BASE}/chat/history/${sessionId}`);
      setMessages(res.data);
    } catch (err) {
      setMessages([]);
    } finally {
      setLoading(false);
    }
  };
 
  const startNewChat = async () => {
    try {
      const res = await axios.post(`${API_BASE}/chat/sessions`);
      const newSession = res.data;
      setSessions((prev) => [newSession, ...prev]);
      setActiveSessionId(newSession.id);
      setMessages([]);
      setLoading(false);
    } catch (err) {
      setLoading(false);
    }
  };
 
  const deleteSession = async (sessionId, e) => {
    e.stopPropagation();
    try {
      await axios.delete(`${API_BASE}/chat/sessions/${sessionId}`);
    } catch (err) {
      // ignore — still remove from UI
    }
    const remaining = sessions.filter((s) => s.id !== sessionId);
    setSessions(remaining);
 
    if (sessionId === activeSessionId) {
      if (remaining.length > 0) {
        selectSession(remaining[0].id, remaining);
      } else {
        startNewChat();
      }
    }
  };
 
  const sendMessage = async () => {
    if (!input.trim() || !activeSessionId || sending) return;
    setError(null);

    const currentInput = input;
    setInput("");
    setSending(true);

    // the empty bot bubble is the streaming placeholder
    setMessages((prev) => [
      ...prev,
      { role: "user", text: currentInput },
      { role: "bot", text: "" },
    ]);

    let answer = "";

    const renderAnswer = (text) => {
      setMessages((prev) => {
        const next = [...prev];
        next[next.length - 1] = { role: "bot", text };
        return next;
      });
    };

    try {
      const response = await fetch(`${API_BASE}/chat/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: currentInput,
          session_id: activeSessionId,
        }),
      });

      if (!response.ok || !response.body) {
        // A backend that predates /chat/stream answers 404 here. Fall back to
        // the non-streaming route so a frontend deploy that lands before the
        // backend one does not break chat for everyone.
        if (response.status === 404 || response.status === 405) {
          const res = await axios.post(`${API_BASE}/chat`, {
            message: currentInput,
            session_id: activeSessionId,
          });
          answer = res.data.reply;
          renderAnswer(answer);
          refreshSessions();
          return;
        }

        let detail = `Request failed (${response.status}).`;
        try {
          const payload = await response.json();
          if (payload.detail) detail = payload.detail;
        } catch {
          // non-JSON error body — keep the status message
        }
        throw new Error(detail);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      const handleFrame = (frame) => {
        const line = frame.split("\n").find((l) => l.startsWith("data:"));
        if (!line) return;

        let payload;
        try {
          payload = JSON.parse(line.slice(5).trim());
        } catch {
          return;
        }

        if (payload.type === "delta") {
          answer += payload.text;
          renderAnswer(answer);
        } else if (payload.type === "done") {
          answer = payload.reply; // authoritative version, incl. guardrail note
          renderAnswer(answer);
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
          const next = [...prev];
          if (next.length && next[next.length - 1].role === "bot" && !next[next.length - 1].text) {
            next.pop();
          }
          return next;
        });
      }

      // pick up the auto-generated title / updated ordering after the first message
      refreshSessions();
    } catch (err) {
      setMessages((prev) => {
        const next = [...prev];
        if (next.length && next[next.length - 1].role === "bot" && !next[next.length - 1].text) {
          next.pop();
        }
        return next;
      });
      setError(errorText(err));
      if (isTransportFailure(err)) {
        // keep the failed turn visible instead of a silent gap
        setMessages((prev) => [
          ...prev,
          { role: "bot", text: "Backend not reachable." },
        ]);
      }
    } finally {
      setSending(false);
    }
  };
 
  return (
    <div style={{ display: "flex", height: "calc(100vh - 60px)" }}>
      {/* Sidebar */}
      <div
        style={{
          width: 260,
          background: "#1a1a2e",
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
            border: "1px solid #6C63FF",
            background: "transparent",
            color: "#fff",
            cursor: "pointer",
            marginBottom: 12,
            textAlign: "left",
          }}
        >
          + New Chat
        </button>
 
        <div style={{ overflowY: "auto", flex: 1 }}>
          {sessions.map((s) => (
            <div
              key={s.id}
              onClick={() => selectSession(s.id)}
              style={{
                padding: "10px 12px",
                borderRadius: 8,
                marginBottom: 6,
                cursor: "pointer",
                background:
                  s.id === activeSessionId ? "#6C63FF" : "transparent",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                fontSize: 14,
              }}
            >
              <span
                style={{
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {s.title}
              </span>
              <span
                onClick={(e) => deleteSession(s.id, e)}
                style={{ marginLeft: 8, opacity: 0.6 }}
                title="Delete chat"
              >
                ✕
              </span>
            </div>
          ))}
        </div>
      </div>
 
      {/* Main chat area */}
      <div style={{ flex: 1, maxWidth: 800, margin: "0 auto", padding: 20 }}>
        <h2>Lakshmi — Your Financial Advisor</h2>
 
        <div
          style={{
            height: 450,
            overflowY: "auto",
            border: "1px solid #ccc",
            padding: 15,
            borderRadius: 10,
          }}
        >
          {loading && (
            <div style={{ textAlign: "center", color: "#888", marginTop: 20 }}>
              Loading conversation...
            </div>
          )}

          {error && (
            <div
              style={{
                background: "#fff4f4",
                border: "1px solid #e0a0a0",
                color: "#a33",
                borderRadius: 8,
                padding: "10px 14px",
                marginBottom: 12,
                fontSize: 14,
                display: "flex",
                gap: 12,
                alignItems: "center",
                justifyContent: "space-between",
              }}
            >
              <span>{error}</span>
              <button
                onClick={() => {
                  setError(null);
                  setLoading(true);
                  window.location.reload();
                }}
                style={{
                  border: "1px solid #a33",
                  background: "transparent",
                  color: "#a33",
                  borderRadius: 6,
                  padding: "4px 10px",
                  cursor: "pointer",
                  whiteSpace: "nowrap",
                }}
              >
                Retry
              </button>
            </div>
          )}
 
          {!loading && !error && messages.length === 0 && (
            <div style={{ textAlign: "center", color: "#888", marginTop: 20 }}>
              Ask Lakshmi anything about savings, credit, loans, or government schemes.
            </div>
          )}
 
          {messages.map((m, i) => (
            <div
              key={i}
              style={{
                textAlign: m.role === "user" ? "right" : "left",
                margin: "10px 0",
              }}
            >
              <span
                style={{
                  background: m.role === "user" ? "#6C63FF" : "#f1f1f1",
                  color: m.role === "user" ? "#fff" : "#000",
                  padding: "10px 14px",
                  borderRadius: 18,
                  display: "inline-block",
                }}
              >
                {m.text || "…"}
              </span>
            </div>
          ))}
        </div>
 
        <div style={{ display: "flex", gap: 10, marginTop: 15 }}>
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && sendMessage()}
            placeholder="Ask Lakshmi..."
            style={{
              flex: 1,
              padding: "12px",
              borderRadius: 8,
              border: "1px solid #ccc",
            }}
          />
 
          <button
            onClick={sendMessage}
            disabled={sending}
            style={{
              padding: "12px 18px",
              borderRadius: 8,
              border: "none",
              background: "#6C63FF",
              color: "white",
              cursor: sending ? "default" : "pointer",
              opacity: sending ? 0.6 : 1,
            }}
          >
            {sending ? "…" : "Send"}
          </button>
        </div>
      </div>
    </div>
  );
}
 