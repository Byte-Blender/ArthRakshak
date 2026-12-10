// File: frontend/src/auth.jsx
import {
  createContext,
  useContext,
  useEffect,
  useState,
} from "react";
import { Navigate, useLocation } from "react-router-dom";
import axios from "axios";

export const API_BASE = import.meta.env.VITE_API_BASE || "http://localhost:8000";

const TOKEN_KEY = "arthrakshak.token";

// Set the header at module load, not in a provider effect: child effects run
// before parent effects, so a page's first request could otherwise go out
// without the token after a refresh.
export function authHeaders() {
  const token = localStorage.getItem(TOKEN_KEY);
  return token ? { Authorization: `Bearer ${token}` } : {};
}

const existing = localStorage.getItem(TOKEN_KEY);
if (existing) {
  axios.defaults.headers.common.Authorization = `Bearer ${existing}`;
}

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [token, setToken] = useState(existing);
  const [user, setUser] = useState(null);
  const [booting, setBooting] = useState(Boolean(existing));

  useEffect(() => {
    if (token) {
      axios.defaults.headers.common.Authorization = `Bearer ${token}`;
    } else {
      delete axios.defaults.headers.common.Authorization;
    }
  }, [token]);

  useEffect(() => {
    let cancelled = false;

    async function loadUser() {
      if (!token) {
        setUser(null);
        setBooting(false);
        return;
      }
      try {
        const res = await axios.get(`${API_BASE}/auth/me`);
        if (!cancelled) setUser(res.data.user);
      } catch {
        if (!cancelled) {
          localStorage.removeItem(TOKEN_KEY);
          delete axios.defaults.headers.common.Authorization;
          setToken(null);
          setUser(null);
        }
      } finally {
        if (!cancelled) setBooting(false);
      }
    }

    loadUser();
    return () => {
      cancelled = true;
    };
  }, [token]);

  const applySession = (data) => {
    localStorage.setItem(TOKEN_KEY, data.token);
    axios.defaults.headers.common.Authorization = `Bearer ${data.token}`;
    setToken(data.token);
    setUser(data.user);
  };

  const login = async (email, password) => {
    const res = await axios.post(`${API_BASE}/auth/login`, { email, password });
    applySession(res.data);
    return res.data.user;
  };

  const signup = async ({ name, email, password, phone }) => {
    const res = await axios.post(`${API_BASE}/auth/signup`, {
      name,
      email,
      password,
      phone: phone || null,
    });
    applySession(res.data);
    return res.data.user;
  };

  const logout = () => {
    localStorage.removeItem(TOKEN_KEY);
    delete axios.defaults.headers.common.Authorization;
    setToken(null);
    setUser(null);
  };

  const refreshUser = async () => {
    const res = await axios.get(`${API_BASE}/auth/me`);
    setUser(res.data.user);
    return res.data.user;
  };

  return (
    <AuthContext.Provider
      value={{ user, token, booting, login, signup, logout, refreshUser }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  return useContext(AuthContext);
}

export function ProtectedRoute({ children }) {
  const { user, booting } = useAuth();
  const location = useLocation();

  if (booting) {
    return (
      <div style={{ padding: 60, textAlign: "center", color: "#667085" }}>
        Checking your session…
      </div>
    );
  }

  if (!user) {
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: location.pathname }}
      />
    );
  }

  return children;
}
