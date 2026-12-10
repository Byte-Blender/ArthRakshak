// File: frontend/src/pages/Auth.jsx
import { useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "../auth";
import { Button, COLORS, Field, inputStyle } from "../ui";

function errorText(err) {
  const detail = err?.response?.data?.detail;
  if (Array.isArray(detail)) {
    return detail.map((item) => item.msg).join(" ");
  }
  if (detail) return detail;
  if (!err?.response) {
    return (
      "Backend not reachable. On a free host it may be asleep — wait a " +
      "minute and try again."
    );
  }
  return "Something went wrong. Try again.";
}

export default function Auth() {
  const { user, login, signup } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = location.state?.from || "/";

  const [mode, setMode] = useState("login");
  const [form, setForm] = useState({
    name: "",
    email: "",
    password: "",
    phone: "",
  });
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  if (user) return <Navigate to={from} replace />;

  const set = (key) => (event) =>
    setForm((prev) => ({ ...prev, [key]: event.target.value }));

  const submit = async (event) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      if (mode === "login") {
        await login(form.email, form.password);
      } else {
        await signup(form);
      }
      navigate(from, { replace: true });
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const useDemo = () => {
    setMode("login");
    setForm((prev) => ({
      ...prev,
      email: "demo@arthrakshak.in",
      password: "demo12345",
    }));
  };

  return (
    <div
      style={{
        minHeight: "calc(100vh - 60px)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 24,
        background: "linear-gradient(135deg, #eef0ff 0%, #f9f7ff 50%, #eefaf3 100%)",
      }}
    >
      <div
        style={{
          display: "flex",
          width: "min(920px, 100%)",
          borderRadius: 20,
          overflow: "hidden",
          background: "#fff",
          border: `1px solid ${COLORS.line}`,
          boxShadow: "0 24px 60px rgba(26,26,46,.12)",
          flexWrap: "wrap",
        }}
      >
        <div
          style={{
            flex: "1 1 320px",
            background: "linear-gradient(160deg, #1a1a2e 0%, #2d2a55 60%, #4a41cc 100%)",
            color: "#fff",
            padding: 34,
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            gap: 14,
          }}
        >
          <div style={{ fontSize: 13, letterSpacing: 2, opacity: 0.75 }}>
            ARTHRAKSHAK
          </div>
          <h1 style={{ margin: 0, fontSize: 30, lineHeight: 1.2 }}>
            Your money,
            <br />
            with a plan.
          </h1>
          <p style={{ margin: 0, fontSize: 14, lineHeight: 1.6, opacity: 0.85 }}>
            Lakshmi answers your questions, FinTwin turns a target into a
            daily plan, and Saheli shows exactly where the money leaks.
          </p>
          <div
            style={{
              marginTop: 6,
              fontSize: 13,
              opacity: 0.7,
              borderTop: "1px solid rgba(255,255,255,.2)",
              paddingTop: 12,
            }}
          >
            One account keeps your chats, goals and expenses together.
          </div>
        </div>

        <div style={{ flex: "1 1 360px", padding: 30 }}>
          <div style={{ display: "flex", gap: 6, marginBottom: 20 }}>
            {["login", "signup"].map((item) => (
              <button
                key={item}
                onClick={() => {
                  setMode(item);
                  setError(null);
                }}
                style={{
                  flex: 1,
                  padding: "9px 12px",
                  borderRadius: 8,
                  border: `1px solid ${mode === item ? COLORS.primary : COLORS.line}`,
                  background: mode === item ? COLORS.blueSoft : "#fff",
                  color: mode === item ? COLORS.primaryDark : COLORS.muted,
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                {item === "login" ? "Log in" : "Create account"}
              </button>
            ))}
          </div>

          <form onSubmit={submit}>
            {mode === "signup" && (
              <Field label="Name">
                <input
                  style={inputStyle}
                  value={form.name}
                  onChange={set("name")}
                  placeholder="Your name"
                  autoComplete="name"
                  required
                />
              </Field>
            )}

            <Field label="Email">
              <input
                style={inputStyle}
                type="email"
                value={form.email}
                onChange={set("email")}
                placeholder="you@example.com"
                autoComplete="email"
                required
              />
            </Field>

            <Field
              label="Password"
              hint={mode === "signup" ? "At least 8 characters." : undefined}
            >
              <input
                style={inputStyle}
                type="password"
                value={form.password}
                onChange={set("password")}
                placeholder="••••••••"
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                required
              />
            </Field>

            {mode === "signup" && (
              <Field
                label="WhatsApp number (optional)"
                hint="10 digits. Saved for when WhatsApp reminders are enabled."
              >
                <input
                  style={inputStyle}
                  value={form.phone}
                  onChange={set("phone")}
                  placeholder="9876543210"
                  inputMode="numeric"
                />
              </Field>
            )}

            {error && (
              <div
                style={{
                  background: COLORS.redSoft,
                  color: COLORS.red,
                  border: `1px solid #f3b4b4`,
                  borderRadius: 8,
                  padding: "9px 12px",
                  fontSize: 13,
                  marginBottom: 12,
                }}
              >
                {error}
              </div>
            )}

            <Button type="submit" disabled={busy} style={{ width: "100%" }}>
              {busy
                ? "Please wait…"
                : mode === "login"
                ? "Log in"
                : "Create account"}
            </Button>
          </form>

          <button
            onClick={useDemo}
            style={{
              marginTop: 14,
              width: "100%",
              background: "transparent",
              border: "none",
              color: COLORS.muted,
              fontSize: 12,
              cursor: "pointer",
              textDecoration: "underline",
            }}
          >
            Use the demo account (demo@arthrakshak.in / demo12345)
          </button>
        </div>
      </div>
    </div>
  );
}
