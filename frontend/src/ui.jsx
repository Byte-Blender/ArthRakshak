// File: frontend/src/ui.jsx
// Small shared visual pieces. No UI library: inline styles keep the bundle
// small and match the existing look of the app.

export const COLORS = {
  primary: "#6C63FF",
  primaryDark: "#4a41cc",
  dark: "#1a1a2e",
  bg: "#f6f7fb",
  text: "#1f2430",
  muted: "#667085",
  line: "#e4e7ec",
  green: "#16a34a",
  greenSoft: "#e9f8ef",
  red: "#dc2626",
  redSoft: "#fdecec",
  amber: "#b45309",
  amberSoft: "#fff7e6",
  blueSoft: "#eef0ff",
};

export function Card({ title, subtitle, right, children, style }) {
  return (
    <section
      style={{
        background: "#fff",
        border: `1px solid ${COLORS.line}`,
        borderRadius: 14,
        padding: 18,
        marginBottom: 16,
        ...style,
      }}
    >
      {(title || right) && (
        <header
          style={{
            display: "flex",
            alignItems: "flex-start",
            justifyContent: "space-between",
            gap: 12,
            marginBottom: subtitle ? 2 : 12,
          }}
        >
          <div>
            {title && (
              <h3 style={{ margin: 0, fontSize: 16, color: COLORS.text }}>
                {title}
              </h3>
            )}
            {subtitle && (
              <p style={{ margin: "4px 0 0", fontSize: 13, color: COLORS.muted }}>
                {subtitle}
              </p>
            )}
          </div>
          {right}
        </header>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, hint, tone = "default" }) {
  const toneColor =
    tone === "good"
      ? COLORS.green
      : tone === "bad"
      ? COLORS.red
      : tone === "warn"
      ? COLORS.amber
      : COLORS.text;

  return (
    <div
      style={{
        border: `1px solid ${COLORS.line}`,
        borderRadius: 12,
        padding: "12px 14px",
        background: "#fff",
        minWidth: 140,
        flex: 1,
      }}
    >
      <div style={{ fontSize: 12, color: COLORS.muted, letterSpacing: 0.2 }}>
        {label}
      </div>
      <div
        style={{
          fontSize: 22,
          fontWeight: 700,
          color: toneColor,
          margin: "4px 0 2px",
        }}
      >
        {value}
      </div>
      {hint && <div style={{ fontSize: 12, color: COLORS.muted }}>{hint}</div>}
    </div>
  );
}

export function Pill({ children, tone = "default" }) {
  const palette = {
    good: { bg: COLORS.greenSoft, fg: COLORS.green },
    bad: { bg: COLORS.redSoft, fg: COLORS.red },
    warn: { bg: COLORS.amberSoft, fg: COLORS.amber },
    default: { bg: COLORS.blueSoft, fg: COLORS.primaryDark },
  }[tone];

  return (
    <span
      style={{
        background: palette.bg,
        color: palette.fg,
        borderRadius: 999,
        padding: "4px 10px",
        fontSize: 12,
        fontWeight: 600,
        whiteSpace: "nowrap",
      }}
    >
      {children}
    </span>
  );
}

export function Bar({ value, max, color = COLORS.primary, height = 8 }) {
  const pct = max > 0 ? Math.min((value / max) * 100, 100) : 0;
  return (
    <div
      style={{
        background: COLORS.line,
        borderRadius: 999,
        height,
        overflow: "hidden",
      }}
    >
      <div
        style={{
          width: `${pct}%`,
          background: color,
          height: "100%",
          borderRadius: 999,
          transition: "width .3s ease",
        }}
      />
    </div>
  );
}

// Minimal markdown for model output: **bold**, "- " bullets, "### " headings
// and pipe tables. Built as React nodes so nothing is injected as HTML.
export function RichText({ text }) {
  if (!text) return null;

  const blocks = [];
  const lines = String(text).split("\n");
  let bullets = [];
  let table = [];

  const flushBullets = () => {
    if (!bullets.length) return;
    blocks.push(
      <ul key={`ul-${blocks.length}`} style={{ margin: "6px 0", paddingLeft: 20 }}>
        {bullets.map((item, i) => (
          <li key={i} style={{ marginBottom: 4 }}>
            {inline(item)}
          </li>
        ))}
      </ul>
    );
    bullets = [];
  };

  const flushTable = () => {
    if (!table.length) return;
    blocks.push(
      <pre
        key={`tbl-${blocks.length}`}
        style={{
          overflowX: "auto",
          background: "#f8f9fc",
          padding: 10,
          borderRadius: 8,
          fontSize: 12,
          margin: "8px 0",
        }}
      >
        {table.join("\n")}
      </pre>
    );
    table = [];
  };

  lines.forEach((line, index) => {
    const trimmed = line.trim();

    if (/^\|.*\|$/.test(trimmed)) {
      flushBullets();
      table.push(trimmed);
      return;
    }
    flushTable();

    if (/^[-*•]\s+/.test(trimmed)) {
      bullets.push(trimmed.replace(/^[-*•]\s+/, ""));
      return;
    }
    flushBullets();

    if (/^#{1,4}\s+/.test(trimmed)) {
      blocks.push(
        <div
          key={`h-${index}`}
          style={{ fontWeight: 700, margin: "10px 0 4px", fontSize: 15 }}
        >
          {inline(trimmed.replace(/^#{1,4}\s+/, ""))}
        </div>
      );
      return;
    }

    if (!trimmed) {
      blocks.push(<div key={`sp-${index}`} style={{ height: 6 }} />);
      return;
    }

    blocks.push(
      <p key={`p-${index}`} style={{ margin: "4px 0", lineHeight: 1.55 }}>
        {inline(trimmed)}
      </p>
    );
  });

  flushBullets();
  flushTable();

  return <div>{blocks}</div>;
}

function inline(text) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, index) => {
    if (/^\*\*[^*]+\*\*$/.test(part)) {
      return (
        <strong key={index}>{part.slice(2, -2)}</strong>
      );
    }
    return <span key={index}>{part}</span>;
  });
}

export function Field({ label, children, hint }) {
  return (
    <label style={{ display: "block", marginBottom: 12 }}>
      <span
        style={{
          display: "block",
          fontSize: 12,
          fontWeight: 600,
          color: COLORS.muted,
          marginBottom: 4,
        }}
      >
        {label}
      </span>
      {children}
      {hint && (
        <span style={{ display: "block", fontSize: 11, color: COLORS.muted, marginTop: 3 }}>
          {hint}
        </span>
      )}
    </label>
  );
}

export const inputStyle = {
  width: "100%",
  padding: "10px 12px",
  borderRadius: 8,
  border: `1px solid ${COLORS.line}`,
  fontSize: 14,
  boxSizing: "border-box",
  background: "#fff",
  color: COLORS.text,
};

export function Button({
  children,
  onClick,
  type = "button",
  variant = "primary",
  disabled,
  style,
}) {
  const palette =
    variant === "ghost"
      ? { background: "transparent", color: COLORS.primary, border: `1px solid ${COLORS.primary}` }
      : variant === "danger"
      ? { background: "transparent", color: COLORS.red, border: `1px solid ${COLORS.red}` }
      : { background: COLORS.primary, color: "#fff", border: "1px solid transparent" };

  return (
    <button
      type={type}
      onClick={onClick}
      disabled={disabled}
      style={{
        padding: "10px 16px",
        borderRadius: 8,
        fontSize: 14,
        fontWeight: 600,
        cursor: disabled ? "default" : "pointer",
        opacity: disabled ? 0.6 : 1,
        ...palette,
        ...style,
      }}
    >
      {children}
    </button>
  );
}

export function formatMoney(value, fallback = "—") {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return fallback;
  }
  return `₹${Number(value).toLocaleString("en-IN", {
    maximumFractionDigits: 0,
  })}`;
}
