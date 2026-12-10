// File: frontend/src/pages/Saheli.jsx
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import axios from "axios";

import { API_BASE } from "../auth";
import {
  Bar,
  Button,
  COLORS,
  Card,
  Pill,
  Stat,
  formatMoney,
} from "../ui";

function errorText(err) {
  const detail = err?.response?.data?.detail;
  if (detail) return typeof detail === "string" ? detail : "Request failed.";
  if (!err?.response) {
    return "Backend not reachable. It may be waking up — try again in a minute.";
  }
  return "Could not load the analysis.";
}

export default function Saheli() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    load();
  }, []);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await axios.get(`${API_BASE}/saheli/analysis`);
      setData(res.data);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  };

  if (loading) {
    return (
      <div style={{ padding: 60, textAlign: "center", color: COLORS.muted }}>
        Reading your numbers…
      </div>
    );
  }

  return (
    <div style={{ maxWidth: 1000, margin: "0 auto", padding: 20 }}>
      <header
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-end",
          gap: 12,
          marginBottom: 16,
          flexWrap: "wrap",
        }}
      >
        <div>
          <h2 style={{ margin: 0, fontSize: 24 }}>Saheli</h2>
          <p style={{ margin: "4px 0 0", color: COLORS.muted, fontSize: 13 }}>
            Where your money leaks, why the goal slips, and what to change first.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <Button variant="ghost" onClick={load}>
            Re-analyse
          </Button>
          <Link to="/fintwin" style={{ textDecoration: "none" }}>
            <Button>Open FinTwin</Button>
          </Link>
        </div>
      </header>

      {error && (
        <Card>
          <p style={{ color: COLORS.red, marginTop: 0 }}>{error}</p>
          <Button onClick={load}>Retry</Button>
        </Card>
      )}

      {!error && data && !data.ready && (
        <Card title="Not enough data yet">
          <p style={{ color: COLORS.muted, marginTop: 0 }}>
            Saheli needs two things before it can find leaks:
          </p>
          <ul style={{ color: COLORS.text, paddingLeft: 20 }}>
            {data.missing?.includes("income") && (
              <li>Your monthly income</li>
            )}
            {data.missing?.includes("expenses") && (
              <li>A few days of expenses</li>
            )}
          </ul>
          <p style={{ color: COLORS.muted }}>
            Both take about a minute in FinTwin — say “I earn ₹25,000 a month”
            and log two or three spends.
          </p>
          <Link to="/fintwin" style={{ textDecoration: "none" }}>
            <Button>Set it up in FinTwin</Button>
          </Link>
        </Card>
      )}

      {!error && data && data.ready && (
        <>
          <Card
            title="The verdict"
            subtitle={data.generated_on ? `Analysed ${data.generated_on}` : undefined}
            right={
              data.plan?.status === "on_track" ? (
                <Pill tone="good">Goal reachable</Pill>
              ) : (
                <Pill tone="warn">Goal at risk</Pill>
              )
            }
          >
            <p
              style={{
                margin: 0,
                fontSize: 16,
                lineHeight: 1.6,
                background: COLORS.blueSoft,
                border: `1px solid #dcdefb`,
                borderRadius: 10,
                padding: 14,
              }}
            >
              {data.summary}
            </p>
          </Card>

          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 16 }}>
            <Stat label="Income" value={formatMoney(data.stats.income)} />
            <Stat label="Spending" value={formatMoney(data.stats.spend_total)} />
            <Stat
              label="Surplus"
              value={formatMoney(data.stats.surplus)}
              tone={data.stats.surplus >= 0 ? "good" : "bad"}
              hint={`${data.stats.savings_rate_pct}% of income kept`}
            />
            <Stat
              label="Safe per day"
              value={
                data.stats.daily_safe === null || data.stats.daily_safe === undefined
                  ? "—"
                  : formatMoney(data.stats.daily_safe)
              }
            />
            <Stat
              label="Goal needs"
              value={
                data.stats.required_monthly === null ||
                data.stats.required_monthly === undefined
                  ? "—"
                  : `${formatMoney(data.stats.required_monthly)}/mo`
              }
              tone={data.stats.gap > 0 ? "warn" : "good"}
              hint={
                data.stats.gap > 0
                  ? `${formatMoney(data.stats.gap)} short`
                  : "within reach"
              }
            />
          </div>

          <Card
            title="Where money leaks"
            subtitle="Compared with usual share-of-income guidelines, not a strict budget."
          >
            {data.leaks?.length === 0 && (
              <p style={{ color: COLORS.muted, margin: 0 }}>
                No category is clearly above its guideline. The leak is more
                likely a missing goal than a single habit.
              </p>
            )}

            {data.leaks?.map((leak) => (
              <div key={leak.category} style={{ marginBottom: 14 }}>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    gap: 10,
                    fontSize: 14,
                    marginBottom: 4,
                    flexWrap: "wrap",
                  }}
                >
                  <strong style={{ textTransform: "capitalize" }}>
                    {leak.category.replace("_", " ")}
                  </strong>
                  <span style={{ color: COLORS.muted }}>
                    {formatMoney(leak.amount)} · {leak.share_pct}% of income ·{" "}
                    guideline {leak.benchmark_pct}%
                  </span>
                </div>
                <Bar
                  value={leak.share_pct}
                  max={Math.max(60, leak.share_pct)}
                  color={COLORS.red}
                  height={10}
                />
                <div style={{ fontSize: 12, color: COLORS.red, marginTop: 4 }}>
                  About {formatMoney(leak.excess)} a month above the guideline
                  {leak.transactions ? ` across ${leak.transactions} payments` : ""}.
                </div>
              </div>
            ))}

            {data.observed && (
              <div style={{ marginTop: 6 }}>
                <div
                  style={{
                    fontSize: 12,
                    fontWeight: 600,
                    color: COLORS.muted,
                    marginBottom: 8,
                  }}
                >
                  MONTHLY SPENDING BY CATEGORY
                </div>
                {Object.entries(data.observed)
                  .filter(([, item]) => item.amount > 0)
                  .sort((a, b) => b[1].amount - a[1].amount)
                  .map(([category, item]) => {
                    const max = Math.max(
                      ...Object.values(data.observed).map((row) => row.amount)
                    );
                    return (
                      <div key={category} style={{ marginBottom: 8 }}>
                        <div
                          style={{
                            display: "flex",
                            justifyContent: "space-between",
                            fontSize: 13,
                            marginBottom: 3,
                          }}
                        >
                          <span style={{ textTransform: "capitalize" }}>
                            {category.replace("_", " ")}
                          </span>
                          <span>{formatMoney(item.amount)}</span>
                        </div>
                        <Bar value={item.amount} max={max} height={7} />
                      </div>
                    );
                  })}
              </div>
            )}
          </Card>

          <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
            <div style={{ flex: "1 1 320px", minWidth: 0 }}>
              <Card title="Why the goal slips">
                {data.causes?.length ? (
                  <ol style={{ margin: 0, paddingLeft: 20, lineHeight: 1.6 }}>
                    {data.causes.map((cause, index) => (
                      <li key={index} style={{ marginBottom: 8 }}>
                        {cause}
                      </li>
                    ))}
                  </ol>
                ) : (
                  <p style={{ color: COLORS.muted, margin: 0 }}>
                    No single cause stands out yet.
                  </p>
                )}
              </Card>
            </div>

            <div style={{ flex: "1 1 320px", minWidth: 0 }}>
              <Card title="What to change first">
                {data.fixes?.length ? (
                  data.fixes.map((fix, index) => (
                    <div
                      key={index}
                      style={{
                        display: "flex",
                        gap: 10,
                        padding: "8px 0",
                        borderTop: index === 0 ? "none" : `1px solid ${COLORS.line}`,
                        fontSize: 14,
                        lineHeight: 1.5,
                      }}
                    >
                      <span style={{ color: COLORS.green, fontWeight: 700 }}>✓</span>
                      <span>{fix}</span>
                    </div>
                  ))
                ) : (
                  <p style={{ color: COLORS.muted, margin: 0 }}>
                    Log a few expenses and re-run the analysis.
                  </p>
                )}
              </Card>
            </div>
          </div>

          {data.goal && (
            <Card
              title="Goal status"
              subtitle={data.goal.deadline ? `Deadline ${data.goal.deadline}` : undefined}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  fontSize: 14,
                  marginBottom: 6,
                }}
              >
                <span>{data.goal.title}</span>
                <strong>
                  {formatMoney(data.goal.saved_amount)} /{" "}
                  {formatMoney(data.goal.target_amount)}
                </strong>
              </div>
              <Bar
                value={data.goal.saved_amount}
                max={data.goal.target_amount}
                color={COLORS.primary}
                height={12}
              />
              <div style={{ fontSize: 12, color: COLORS.muted, marginTop: 6 }}>
                {data.goal.progress_pct}% reached
                {data.plan?.projection_months
                  ? ` · at the current surplus you finish in about ${data.plan.projection_months} months`
                  : ""}
              </div>
            </Card>
          )}
        </>
      )}
    </div>
  );
}
