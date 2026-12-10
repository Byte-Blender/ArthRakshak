// File: frontend/src/pages/Onboarding.jsx
import { useState } from "react";
import axios from "axios";

import { API_BASE } from "../auth";
import { Button, COLORS, Field, inputStyle } from "../ui";

const STEPS = [
  {
    title: "About you",
    hint: "So the plan matches your real income.",
  },
  {
    title: "Fixed costs",
    hint: "Money that leaves every month no matter what.",
  },
  {
    title: "Daily spends",
    hint: "Rough numbers are fine — they get refined as you log expenses.",
  },
  {
    title: "First goal",
    hint: "What are you saving towards? This one is optional.",
  },
];

export default function Onboarding({ onDone }) {
  const [step, setStep] = useState(0);
  const [form, setForm] = useState({
    income: "",
    payday: "1",
    rent: "",
    emi: "",
    education: "",
    utilities: "",
    food: "",
    transport: "",
    other: "",
    target: "",
    deadline: "",
  });
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const set = (key) => (event) =>
    setForm((prev) => ({ ...prev, [key]: event.target.value }));

  const number = (key) => Number(form[key]) || 0;

  const finish = async () => {
    if (!(number("income") > 0)) {
      setStep(0);
      setError("Enter your monthly income first, or skip for now.");
      return;
    }

    const fixed = {};
    if (number("rent") > 0) fixed.rent = number("rent");
    if (number("emi") > 0) fixed.emi = number("emi");
    if (number("education") > 0) fixed.education = number("education");
    if (number("utilities") > 0) fixed.utilities = number("utilities");

    // Daily habits are stored per month: ₹200 a day on food is ₹6,000.
    const recurring = {};
    if (number("food") > 0) recurring.food = number("food") * 30;
    if (number("transport") > 0) recurring.transport = number("transport") * 30;
    if (number("other") > 0) recurring.other = number("other");

    setBusy(true);
    setError(null);
    try {
      await axios.post(`${API_BASE}/fintwin/onboarding`, {
        monthly_income: number("income"),
        payday: Math.min(Math.max(Number(form.payday) || 1, 1), 28),
        fixed_expenses: fixed,
        recurring_expenses: recurring,
        goal_target: number("target") > 0 ? number("target") : null,
        goal_deadline: form.deadline || null,
      });
      onDone(true);
    } catch (err) {
      const detail = err?.response?.data?.detail;
      setError(
        typeof detail === "string"
          ? detail
          : "Could not save your details. Check your connection and try again."
      );
    } finally {
      setBusy(false);
    }
  };

  const current = STEPS[step];
  const last = step === STEPS.length - 1;

  return (
    <div
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(26,26,46,.55)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 20,
        zIndex: 50,
      }}
    >
      <div
        style={{
          width: "min(560px, 100%)",
          background: "#fff",
          borderRadius: 16,
          padding: 24,
          boxShadow: "0 24px 60px rgba(0,0,0,.25)",
        }}
      >
        <div style={{ display: "flex", gap: 6, marginBottom: 18 }}>
          {STEPS.map((item, index) => (
            <div
              key={item.title}
              style={{
                flex: 1,
                height: 5,
                borderRadius: 999,
                background: index <= step ? COLORS.primary : COLORS.line,
              }}
            />
          ))}
        </div>

        <h2 style={{ margin: 0, fontSize: 20 }}>{current.title}</h2>
        <p style={{ margin: "4px 0 16px", color: COLORS.muted, fontSize: 13 }}>
          {current.hint}
        </p>

        {step === 0 && (
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <Field label="Monthly income (₹)">
              <input
                style={inputStyle}
                value={form.income}
                onChange={set("income")}
                inputMode="numeric"
                placeholder="25000"
                autoFocus
              />
            </Field>
            <Field label="Payday (1–28)" hint="When your income arrives.">
              <input
                style={inputStyle}
                value={form.payday}
                onChange={set("payday")}
                inputMode="numeric"
              />
            </Field>
          </div>
        )}

        {step === 1 && (
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <Field label="Rent (₹/month)">
              <input style={inputStyle} value={form.rent} onChange={set("rent")} inputMode="numeric" placeholder="0" />
            </Field>
            <Field label="Loan EMI (₹/month)">
              <input style={inputStyle} value={form.emi} onChange={set("emi")} inputMode="numeric" placeholder="0" />
            </Field>
            <Field label="School / tuition fees">
              <input style={inputStyle} value={form.education} onChange={set("education")} inputMode="numeric" placeholder="0" />
            </Field>
            <Field label="Bills & recharge">
              <input style={inputStyle} value={form.utilities} onChange={set("utilities")} inputMode="numeric" placeholder="0" />
            </Field>
          </div>
        )}

        {step === 2 && (
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <Field label="Food & chai (₹/day)">
              <input style={inputStyle} value={form.food} onChange={set("food")} inputMode="numeric" placeholder="200" autoFocus />
            </Field>
            <Field label="Travel (₹/day)">
              <input style={inputStyle} value={form.transport} onChange={set("transport")} inputMode="numeric" placeholder="50" />
            </Field>
            <Field label="Everything else (₹/month)">
              <input style={inputStyle} value={form.other} onChange={set("other")} inputMode="numeric" placeholder="0" />
            </Field>
          </div>
        )}

        {step === 3 && (
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <Field label="Save up to (₹)">
              <input style={inputStyle} value={form.target} onChange={set("target")} inputMode="numeric" placeholder="10000" autoFocus />
            </Field>
            <Field label="By when (optional)" hint="Defaults to the end of this month.">
              <input style={inputStyle} type="date" value={form.deadline} onChange={set("deadline")} />
            </Field>
          </div>
        )}

        {error && (
          <div style={{ color: COLORS.red, fontSize: 13, marginBottom: 10 }}>
            {error}
          </div>
        )}

        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            gap: 10,
            marginTop: 8,
          }}
        >
          <Button
            variant="ghost"
            onClick={() => onDone(false)}
            disabled={busy}
          >
            Skip for now
          </Button>

          <div style={{ display: "flex", gap: 8 }}>
            {step > 0 && (
              <Button
                variant="ghost"
                onClick={() => setStep((value) => value - 1)}
                disabled={busy}
              >
                Back
              </Button>
            )}
            {last ? (
              <Button onClick={finish} disabled={busy}>
                {busy ? "Saving…" : "Build my plan"}
              </Button>
            ) : (
              <Button onClick={() => setStep((value) => value + 1)} disabled={busy}>
                Next
              </Button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
