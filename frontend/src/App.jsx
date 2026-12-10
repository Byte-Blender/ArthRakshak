// File: frontend/src/App.jsx
import { Link, NavLink, Route, Routes, useNavigate } from "react-router-dom";
import { BrowserRouter } from "react-router-dom";

import { AuthProvider, ProtectedRoute, useAuth } from "./auth";
import Auth from "./pages/Auth";
import FinTwin from "./pages/FinTwin";
import Lakshmi from "./pages/Laxmi";
import Saheli from "./pages/Saheli";
import { COLORS } from "./ui";

function NavLinkItem({ to, children }) {
  return (
    <NavLink
      to={to}
      end={to === "/"}
      style={({ isActive }) => ({
        color: isActive ? "#fff" : "rgba(255,255,255,.72)",
        textDecoration: "none",
        fontSize: 14,
        fontWeight: 600,
        padding: "6px 2px",
        borderBottom: isActive ? "2px solid #8f88ff" : "2px solid transparent",
      })}
    >
      {children}
    </NavLink>
  );
}

function Shell() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  const signOut = () => {
    logout();
    navigate("/login", { replace: true });
  };

  return (
    <div style={{ minHeight: "100vh", background: COLORS.bg }}>
      <nav
        style={{
          padding: "10px 22px",
          background: COLORS.dark,
          display: "flex",
          alignItems: "center",
          gap: 22,
          flexWrap: "wrap",
          minHeight: 60,
          boxSizing: "border-box",
        }}
      >
        <Link
          to={user ? "/" : "/login"}
          style={{ color: "#8f88ff", fontWeight: 800, fontSize: 20, textDecoration: "none" }}
        >
          ArthRakshak
        </Link>

        {user && (
          <>
            <NavLinkItem to="/">Lakshmi</NavLinkItem>
            <NavLinkItem to="/fintwin">FinTwin</NavLinkItem>
            <NavLinkItem to="/saheli">Saheli</NavLinkItem>
          </>
        )}

        <div style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 12 }}>
          {user ? (
            <>
              <div
                style={{
                  width: 30,
                  height: 30,
                  borderRadius: "50%",
                  background: COLORS.primary,
                  color: "#fff",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  fontWeight: 700,
                  fontSize: 13,
                }}
                title={user.email}
              >
                {(user.name || user.email || "?").slice(0, 1).toUpperCase()}
              </div>
              <span style={{ color: "#fff", fontSize: 13, maxWidth: 160, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {user.name || user.email}
              </span>
              <button
                onClick={signOut}
                style={{
                  background: "transparent",
                  color: "rgba(255,255,255,.75)",
                  border: "1px solid rgba(255,255,255,.3)",
                  borderRadius: 7,
                  padding: "5px 10px",
                  fontSize: 12,
                  cursor: "pointer",
                }}
              >
                Log out
              </button>
            </>
          ) : (
            <span style={{ color: "rgba(255,255,255,.6)", fontSize: 13 }}>
              Financial planning that fits your life
            </span>
          )}
        </div>
      </nav>

      <Routes>
        <Route path="/login" element={<Auth />} />
        <Route
          path="/"
          element={
            <ProtectedRoute>
              <Lakshmi />
            </ProtectedRoute>
          }
        />
        <Route
          path="/fintwin"
          element={
            <ProtectedRoute>
              <FinTwin />
            </ProtectedRoute>
          }
        />
        <Route
          path="/saheli"
          element={
            <ProtectedRoute>
              <Saheli />
            </ProtectedRoute>
          }
        />
        <Route
          path="*"
          element={
            <div style={{ padding: 60, textAlign: "center", color: COLORS.muted }}>
              That page does not exist.{" "}
              <Link to="/" style={{ color: COLORS.primary }}>
                Go to Lakshmi
              </Link>
            </div>
          }
        />
      </Routes>
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Shell />
      </AuthProvider>
    </BrowserRouter>
  );
}
