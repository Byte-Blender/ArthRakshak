// File: frontend/src/pages/FinTwin.jsx
import { useEffect, useMemo, useRef, useState } from "react";
import axios from "axios";

import { API_BASE } from "../auth";
import {
  Bar,
  Button,
  COLORS,
  Card,
  Field,
  Pill,
  RichText,
  Stat,
  formatMoney,
  inputStyle,
} from "../ui";

const CATEGORIES = [
  ["food", "Food & chai"],
  ["transport", "Transport"],
  ["utilities", "Bills & recharge"],
  ["education", "Education"],
  ["health", "Health"],
  ["shopping", "Shopping"],
  ["entertainment", "Entertainment"],
  ["tobacco_alcohol", "Tobacco / alcohol"],
  ["other", "Other"],
];

const SUGGESTIONS = [
  "I earn ₹25,000 a month",
  "I spend ₹200 daily on food",
  "I want to save ₹5,000 this month",
  "I saved ₹500 today",
];

const STATUS = {
  on_track: { label: "On track", tone: "good" },
  off_track: { label: "Needs a change", tone: "warn" },
  no_goal: { label: "Set a goal", tone: "default" },
  needs_income: { label: "Add your income", tone: "warn" },
};

function errorText(err) {
  const detail = err?.response?.data?.detail;
  if (detail) return typeof detail === "string" ? detail : "Request failed.";
  if (!err?.response) {
    return "Backend not reachable. It may be waking up — try again in a minute.";
  }
  return "Request failed.";
}

export default function FinTwin() {
  const [snapshot, setSnapshot] = useState(null);
  const [expenses, setExpenses] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [setup, setSetup] = useState(null);
  const [showSetup, setShowSetup] = useState(false);
  const [savingSetup, setSavingSetup] = useState(false);

  const [goalForm, setGoalForm] = useState({ target: "", deadline: "" });
  const [goalBusy, setGoalBusy] = useState(false);

  const [expense, setExpense] = useState({ amount: "", category: "food", note: "" });
  const [addingExpense, setAddingExpense] = useState(false);

  const [messages, setMessages] = useState([
    {
      role: "bot",
      text:
        "I'm FinTwin. Tell me a target — “I want to save ₹5,000 this month” — " +
        "and I'll turn it into a monthly amount, a daily spending limit and " +
        "the steps to get there.",
    },
  ]);
  const [input, setInput] = useState("");
  const [thinking, setThinking] = useState(false);

  const endRef = useRef(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, thinking]);

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const [snapRes, expRes] = await Promise.all([
        axios.get(`${API_BASE}/fintwin`),
        axios.get(`${API_BASE}/fintwin/expenses`),
      ]);
      setSnapshot(snapRes.data);
      setExpenses(expRes.data);
      hydrateSetup(snapRes.data);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  };

  const hydrateSetup = (data) => {
    const profile = data.profile;
    const fixed = profile.fixed_expenses || {};
    setSetup({
      income: profile.monthly_income ? String(profile.monthly_income) : "",
      payday: String(profile.payday || 1),
      rent: fixed.rent ? String(fixed.rent) : "",
      emi: fixed.emi ? String(fixed.emi) : "",
      education: fixed.education ? String(fixed.education) : "",
      utilities: fixed.utilities ? String(fixed.utilities) : "",
    });
    setShowSetup(!profile.onboarding_complete);
  };

  const saveSetup = async () => {
    setSavingSetup(true);
    setError(null);
    try {
      const fixed = {};
      ["rent", "emi", "education", "utilities"].forEach((key) => {
        const value = Number(setup[key]);
        if (value > 0) fixed[key] = value;
      });

      const res = await axios.put(`${API_BASE}/fintwin/profile`, {
        monthly_income: Number(setup.income) || 0,
        payday: Number(setup.payday) || 1,
        fixed_expenses: fixed,
      });
      setSnapshot(res.data);
      setShowSetup(false);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSavingSetup(false);
    }
  };

  const createGoal = async () => {
    const target = Number(goalForm.target);
    if (!target || target <= 0) {
      setError("Enter a target amount greater than 0.");
      return;
    }
    setGoalBusy(true);
    setError(null);
    try {
      const res = await axios.post(`${API_BASE}/fintwin/goal`, {
        target_amount: target,
        deadline: goalForm.deadline || null,
      });
      setSnapshot(res.data.snapshot);
      setGoalForm({ target: "", deadline: "" });
    } catch (err) {
      setError(errorText(err));
    } finally {
      setGoalBusy(false);
    }
  };

  const addExpense = async () => {
    const amount = Number(expense.amount);
    if (!amount || amount <= 0) {
      setError("Enter an amount greater than 0.");
      return;
    }
    setAddingExpense(true);
    setError(null);
    try {
      const res = await axios.post(`${API_BASE}/fintwin/expenses`, {
        amount,
        category: expense.category,
        note: expense.note || null,
      });
      setSnapshot(res.data.snapshot);
      setExpense({ amount: "", category: expense.category, note: "" });
      const list = await axios.get(`${API_BASE}/fintwin/expenses`);
      setExpenses(list.data);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setAddingExpense(false);
    }
  };

  const deleteExpense = async (id) => {
    setError(null);
    try {
      const res = await axios.delete(`${API_BASE}/fintwin/expenses/${id}`);
      setSnapshot(res.data.snapshot);
      setExpenses((prev) => prev.filter((item) => item.id !== id));
    } catch (err) {
      setError(errorText(err));
    }
  };

  const sendMessage = async (override) => {
    const text = (override ?? input).trim();
    if (!text || thinking) return;

    setInput("");
    setThinking(true);
    setError(null);
    setMessages((prev) => [...prev, { role: "user", text }]);

    try {
      const res = await axios.post(`${API_BASE}/fintwin/chat`, {
        message: text,
        session_id: "fintwin",
      });
      setMessages((prev) => [
        ...prev,
        { role: "bot", text: res.data.reply, applied: res.data.applied },
      ]);
      setSnapshot(res.data.snapshot);

      if (res.data.applied?.length) {
        const list = await axios.get(`${API_BASE}/fintwin/expenses`);
        setExpenses(list.data);
      }
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        { role: "bot", text: "I could not save that. Please try again." },
      ]);
      setError(errorText(err));
    } finally {
      setThinking(false);
    }
  };

  const plan = snapshot?.plan;
  const goal = snapshot?.goal;
  const profile = snapshot?.profile;

  const status = STATUS[plan?.status] || STATUS.needs_income;

  const topCategories = useMemo(() => {
    if (!snapshot) return [];
    const merged = {};
    Object.entries(snapshot.profile.recurring_expenses || {}).forEach(
      ([key, value]) => {
        merged[key] = (merged[key] || 0) + Number(value || 0);
      }
    );
    Object.entries(snapshot.categories || {}).forEach(([key, item]) => {
      merged[key] = (merged[key] || 0) + Number(item.amount || 0);
    });
    return Object.entries(merged)
      .filter(([, value]) => value > 0)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 5);
  }, [snapshot]);

  if (loading) {
    return (
      <div style={{ padding: 60, textAlign: "center", color: COLORS.muted }}>
        Building your twin…
      </div>
    );
  }

  if (!snapshot) {
    return (
      <div style={{ maxWidth: 640, margin: "40px auto", padding: 20 }}>
        <Card title="FinTwin could not load">
          <p style={{ color: COLORS.muted }}>{error}</p>
          <Button onClick={load}>Retry</Button>
        </Card>
      </div>
    );
  }

  return (
    <div style={{ maxWidth: 1180, margin: "0 auto", padding: 20 }}>
      <header
        style={{
          display: "flex",
          alignItems: "flex-end",
          justifyContent: "space-between",
          gap: 12,
          marginBottom: 16,
          flexWrap: "wrap",
        }}
      >
        <div>
          <h2 style={{ margin: 0, fontSize: 24 }}>FinTwin</h2>
          <p style={{ margin: "4px 0 0", color: COLORS.muted, fontSize: 13 }}>
            Your financial twin: a target in, a daily plan out. It recalculates
            whenever your numbers change.
          </p>
        </div>
        <Pill tone={status.tone}>{status.label}</Pill>
      </header>

      {error && (
        <div
          style={{
            background: COLORS.redSoft,
            border: "1px solid #e0a0a0",
            color: COLORS.red,
            borderRadius: 8,
            padding: "9px 12px",
            marginBottom: 14,
            fontSize: 13,
            display: "flex",
            justifyContent: "space-between",
            gap: 10,
          }}
        >
          <span>{error}</span>
          <button
            onClick={() => setError(null)}
            style={{ background: "none", border: "none", color: COLORS.red, cursor: "pointer" }}
          >
            ✕
          </button>
        </div>
      )}

      <div style={{ display: "flex", gap: 18, alignItems: "flex-start", flexWrap: "wrap" }}>
        {/* ── Plan column ─────────────────────────────── */}
        <div style={{ flex: "1 1 520px", minWidth: 0 }}>
          <Card
            title="This month"
            subtitle={
              plan.status === "needs_income"
                ? "Add your income and FinTwin can calculate everything else."
                : `After fixed costs you have ${formatMoney(plan.capacity)} left, and ${formatMoney(
                    plan.daily_safe_to_spend
                  )} a day is safe to spend.`
            }
            right={
              <Button variant="ghost" onClick={() => setShowSetup((v) => !v)}>
                {showSetup ? "Hide setup" : "Edit setup"}
              </Button>
            }
          >
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 4 }}>
              <Stat label="Monthly income" value={formatMoney(profile.monthly_income)} />
              <Stat label="Committed" value={formatMoney(plan.committed)} hint="Rent, EMI, habits" />
              <Stat
                label="Free to save"
                value={formatMoney(plan.surplus)}
                tone={plan.surplus >= 0 ? "good" : "bad"}
              />
              <Stat
                label="Safe per day"
                value={plan.daily_safe_to_spend === null ? "—" : formatMoney(plan.daily_safe_to_spend)}
                hint={
                  plan.weekly_safe_to_spend
                    ? `${formatMoney(plan.weekly_safe_to_spend)} a week`
                    : undefined
                }
              />
            </div>

            {showSetup && setup && (
              <div
                style={{
                  marginTop: 14,
                  borderTop: `1px solid ${COLORS.line}`,
                  paddingTop: 14,
                }}
              >
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
                    gap: 10,
                  }}
                >
                  <Field label="Monthly income (₹)">
                    <input
                      style={inputStyle}
                      value={setup.income}
                      onChange={(e) => setSetup({ ...setup, income: e.target.value })}
                      inputMode="numeric"
                      placeholder="25000"
                    />
                  </Field>
                  <Field label="Payday (1–28)">
                    <input
                      style={inputStyle}
                      value={setup.payday}
                      onChange={(e) => setSetup({ ...setup, payday: e.target.value })}
                      inputMode="numeric"
                    />
                  </Field>
                  <Field label="Rent (₹/month)">
                    <input
                      style={inputStyle}
                      value={setup.rent}
                      onChange={(e) => setSetup({ ...setup, rent: e.target.value })}
                      inputMode="numeric"
                      placeholder="0"
                    />
                  </Field>
                  <Field label="EMI (₹/month)">
                    <input
                      style={inputStyle}
                      value={setup.emi}
                      onChange={(e) => setSetup({ ...setup, emi: e.target.value })}
                      inputMode="numeric"
                      placeholder="0"
                    />
                  </Field>
                  <Field label="School fees (₹/month)">
                    <input
                      style={inputStyle}
                      value={setup.education}
                      onChange={(e) => setSetup({ ...setup, education: e.target.value })}
                      inputMode="numeric"
                      placeholder="0"
                    />
                  </Field>
                  <Field label="Bills (₹/month)">
                    <input
                      style={inputStyle}
                      value={setup.utilities}
                      onChange={(e) => setSetup({ ...setup, utilities: e.target.value })}
                      inputMode="numeric"
                      placeholder="0"
                    />
                  </Field>
                </div>
                <Button onClick={saveSetup} disabled={savingSetup}>
                  {savingSetup ? "Saving…" : "Save setup"}
                </Button>
              </div>
            )}
          </Card>

          <Card
            title="Savings goal"
            subtitle={
              goal
                ? `${formatMoney(goal.saved_amount)} of ${formatMoney(
                    goal.target_amount
                  )} · ${goal.deadline ? `by ${goal.deadline}` : "no deadline"}`
                : "Set a target, or tell FinTwin “I want to save ₹10,000 in 3 months”."
            }
            right={goal ? <Pill tone={goal.status === "achieved" ? "good" : "default"}>{goal.status}</Pill> : null}
          >
            {goal ? (
              <>
                <Bar
                  value={goal.saved_amount}
                  max={goal.target_amount}
                  color={goal.progress_pct >= 100 ? COLORS.green : COLORS.primary}
                  height={12}
                />
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    fontSize: 12,
                    color: COLORS.muted,
                    marginTop: 6,
                  }}
                >
                  <span>{goal.progress_pct}% reached</span>
                  {plan.required_monthly !== null && (
                    <span>
                      Save {formatMoney(plan.required_monthly)}/month
                    </span>
                  )}
                </div>

                <div style={{ marginTop: 12 }}>
                  <Button
                    variant="ghost"
                    onClick={() => sendMessage("I saved ₹500 today")}
                    disabled={thinking}
                  >
                    I saved ₹500 today
                  </Button>
                </div>

                {plan.gap > 0 && (
                  <div
                    style={{
                      marginTop: 12,
                      background: COLORS.amberSoft,
                      border: "1px solid #f1d7a8",
                      color: COLORS.amber,
                      borderRadius: 8,
                      padding: "9px 12px",
                      fontSize: 13,
                    }}
                  >
                    You need {formatMoney(plan.gap)} more per month to hit this
                    deadline. Extend the date, lower the target, or cut that
                    amount from {topCategories[0]?.[0]?.replace("_", " ") || "your biggest category"}.
                  </div>
                )}
              </>
            ) : (
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "flex-end" }}>
                <Field label="Target (₹)">
                  <input
                    style={{ ...inputStyle, width: 160 }}
                    value={goalForm.target}
                    onChange={(e) => setGoalForm({ ...goalForm, target: e.target.value })}
                    inputMode="numeric"
                    placeholder="10000"
                  />
                </Field>
                <Field label="Deadline (optional)">
                  <input
                    style={{ ...inputStyle, width: 180 }}
                    type="date"
                    value={goalForm.deadline}
                    onChange={(e) => setGoalForm({ ...goalForm, deadline: e.target.value })}
                  />
                </Field>
                <div style={{ marginBottom: 12 }}>
                  <Button onClick={createGoal} disabled={goalBusy}>
                    {goalBusy ? "Creating…" : "Create goal"}
                  </Button>
                </div>
              </div>
            )}
          </Card>

          <Card
            title="Plan"
            subtitle="Regenerated from your current numbers every time something changes."
          >
            {plan.steps.map((step, index) => (
              <div
                key={index}
                style={{
                  display: "flex",
                  gap: 12,
                  padding: "10px 0",
                  borderTop: index === 0 ? "none" : `1px solid ${COLORS.line}`,
                }}
              >
                <div
                  style={{
                    width: 24,
                    height: 24,
                    borderRadius: "50%",
                    background: COLORS.blueSoft,
                    color: COLORS.primaryDark,
                    fontWeight: 700,
                    fontSize: 12,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    flexShrink: 0,
                  }}
                >
                  {index + 1}
                </div>
                <div>
                  <div style={{ fontWeight: 600, fontSize: 14 }}>{step.title}</div>
                  <div style={{ fontSize: 13, color: COLORS.muted, marginTop: 2 }}>
                    {step.detail}
                  </div>
                </div>
              </div>
            ))}
          </Card>

          {topCategories.length > 0 && (
            <Card title="Where the money goes" subtitle="Habits plus logged spends, per month.">
              {topCategories.map(([category, amount]) => {
                const max = topCategories[0][1] || 1;
                return (
                  <div key={category} style={{ marginBottom: 10 }}>
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        fontSize: 13,
                        marginBottom: 4,
                      }}
                    >
                      <span style={{ textTransform: "capitalize" }}>
                        {category.replace("_", " ")}
                      </span>
                      <span style={{ fontWeight: 600 }}>{formatMoney(amount)}</span>
                    </div>
                    <Bar value={amount} max={max} />
                  </div>
                );
              })}
            </Card>
          )}

          <Card
            title="Log an expense"
            subtitle="Quick-add one-off spends. Habits like daily chai are better told to FinTwin in chat."
          >
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "flex-end" }}>
              <Field label="Amount (₹)">
                <input
                  style={{ ...inputStyle, width: 130 }}
                  value={expense.amount}
                  onChange={(e) => setExpense({ ...expense, amount: e.target.value })}
                  inputMode="numeric"
                  placeholder="250"
                />
              </Field>
              <Field label="Category">
                <select
                  style={{ ...inputStyle, width: 170 }}
                  value={expense.category}
                  onChange={(e) => setExpense({ ...expense, category: e.target.value })}
                >
                  {CATEGORIES.map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Note (optional)">
                <input
                  style={{ ...inputStyle, width: 200 }}
                  value={expense.note}
                  onChange={(e) => setExpense({ ...expense, note: e.target.value })}
                  placeholder="groceries"
                />
              </Field>
              <div style={{ marginBottom: 12 }}>
                <Button onClick={addExpense} disabled={addingExpense}>
                  {addingExpense ? "Adding…" : "Add"}
                </Button>
              </div>
            </div>

            {expenses.length === 0 ? (
              <p style={{ color: COLORS.muted, fontSize: 13, margin: 0 }}>
                Nothing logged yet.
              </p>
            ) : (
              <div style={{ marginTop: 4 }}>
                {expenses.slice(0, 12).map((item) => (
                  <div
                    key={item.id}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 10,
                      padding: "7px 0",
                      borderTop: `1px solid ${COLORS.line}`,
                      fontSize: 13,
                    }}
                  >
                    <span style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      <strong>{formatMoney(item.amount)}</strong>{" "}
                      <span style={{ color: COLORS.muted }}>
                        {item.category.replace("_", " ")}
                        {item.note ? ` · ${item.note}` : ""} · {item.spent_on}
                      </span>
                    </span>
                    <button
                      onClick={() => deleteExpense(item.id)}
                      style={{ background: "none", border: "none", color: COLORS.muted, cursor: "pointer" }}
                      title="Delete"
                    >
                      ✕
                    </button>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>

        {/* ── Chat column ─────────────────────────────── */}
        <div style={{ flex: "1 1 340px", minWidth: 0, position: "sticky", top: 16 }}>
          <Card
            title="Talk to your twin"
            subtitle="Say a number. It updates the plan immediately."
            style={{ marginBottom: 0 }}
          >
            <div
              style={{
                height: 400,
                overflowY: "auto",
                border: `1px solid ${COLORS.line}`,
                borderRadius: 10,
                padding: 12,
                background: "#fbfbfe",
                marginBottom: 10,
              }}
            >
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
                      maxWidth: "88%",
                      padding: "9px 12px",
                      borderRadius:
                        message.role === "user"
                          ? "12px 12px 4px 12px"
                          : "12px 12px 12px 4px",
                      background: message.role === "user" ? COLORS.primary : "#fff",
                      color: message.role === "user" ? "#fff" : COLORS.text,
                      border: message.role === "bot" ? `1px solid ${COLORS.line}` : "none",
                      fontSize: 13,
                      lineHeight: 1.5,
                    }}
                  >
                    {message.role === "bot" ? (
                      <RichText text={message.text} />
                    ) : (
                      message.text
                    )}

                    {message.applied?.length > 0 && (
                      <div
                        style={{
                          marginTop: 8,
                          paddingTop: 8,
                          borderTop: `1px dashed ${COLORS.line}`,
                          color: COLORS.green,
                          fontSize: 12,
                        }}
                      >
                        {message.applied.map((item, i) => (
                          <div key={i}>✓ {item}</div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              ))}

              {thinking && (
                <div style={{ color: COLORS.muted, fontSize: 13 }}>
                  FinTwin is recalculating…
                </div>
              )}

              <div ref={endRef} />
            </div>

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 10 }}>
              {SUGGESTIONS.map((text) => (
                <button
                  key={text}
                  onClick={() => sendMessage(text)}
                  disabled={thinking}
                  style={{
                    padding: "6px 10px",
                    borderRadius: 999,
                    border: `1px solid ${COLORS.line}`,
                    background: COLORS.blueSoft,
                    color: COLORS.primaryDark,
                    fontSize: 11,
                    cursor: "pointer",
                  }}
                >
                  {text}
                </button>
              ))}
            </div>

            <div style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
              <textarea
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    sendMessage();
                  }
                }}
                rows={2}
                placeholder="I want to save ₹5,000 this month"
                style={{ ...inputStyle, flex: 1, resize: "none" }}
              />
              <Button onClick={() => sendMessage()} disabled={thinking || !input.trim()}>
                {thinking ? "…" : "Send"}
              </Button>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
