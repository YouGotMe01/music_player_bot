import { useState } from "react";
import { Disc3 } from "lucide-react";
import { useAuth } from "../context/AuthContext";

export function LoginPage() {
  const { login } = useAuth();
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      await login(username.trim(), password);
    } catch (err) {
      setError(err.message || "Sign in failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="login-page">
      <form className="login-card" onSubmit={handleSubmit}>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <Disc3 size={28} className="brand-icon" />
          <div>
            <h1 style={{ margin: 0, fontSize: 22 }}>WaveVault</h1>
            <p style={{ margin: "2px 0 0", fontSize: 13, color: "var(--text-secondary)" }}>
              Personal Telegram Music Library
            </p>
          </div>
        </div>

        {error && (
          <div className="error-banner" role="alert" style={{ marginBottom: 0 }}>
            {error}
          </div>
        )}

        <div className="form-group">
          <label className="form-label" htmlFor="login-username">
            Username
          </label>
          <input
            id="login-username"
            className="input-field"
            type="text"
            autoComplete="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
          />
        </div>

        <div className="form-group">
          <label className="form-label" htmlFor="login-password">
            Password
          </label>
          <input
            id="login-password"
            className="input-field"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </div>

        <button
          type="submit"
          className="btn-primary"
          style={{ justifyContent: "center", marginTop: 4 }}
          disabled={submitting}
        >
          {submitting ? "Signing in..." : "Sign In"}
        </button>
      </form>
    </main>
  );
}
