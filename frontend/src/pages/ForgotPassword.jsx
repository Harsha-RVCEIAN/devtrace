import React, { useState } from "react";
import { ArrowLeft, ArrowRight, CheckCircle2, Mail, Terminal } from "lucide-react";
import { requestPasswordReset } from "../api/client";

export function validateEmailAddress(value) {
  const normalized = String(value || "").trim().toLowerCase();
  if (!normalized || normalized.includes(" ")) {
    return "Enter a valid email address.";
  }
  const parts = normalized.split("@");
  if (parts.length !== 2) {
    return "Enter a valid email address.";
  }
  const [localPart, domain] = parts;
  if (!localPart || !domain || !domain.includes(".") || domain.startsWith(".") || domain.endsWith(".")) {
    return "Enter a valid email address.";
  }
  return null;
}

export function ForgotPassword({ onBackToLogin }) {
  const [email, setEmail] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [successMessage, setSuccessMessage] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError(null);

    const validationError = validateEmailAddress(email);
    if (validationError) {
      setError(validationError);
      return;
    }

    setLoading(true);
    try {
      const data = await requestPasswordReset(email.trim().toLowerCase());
      setSuccessMessage(
        data?.message ||
          "If an account exists for this email, password reset instructions will be sent."
      );
    } catch (err) {
      if (err && typeof err.status === "number") {
        setError(err.message || "Unable to process password reset request.");
      } else {
        setError("Unable to reach the server. Check your connection and try again.");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      style={{
        minHeight: "100vh",
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        padding: "24px",
        background: "var(--bg-app)",
      }}
    >
      <div
        style={{
          width: "100%",
          maxWidth: "400px",
          background: "var(--bg-surface)",
          border: "1px solid var(--border-subtle)",
          borderRadius: "10px",
          padding: "32px 28px",
        }}
      >
        <div style={{ textAlign: "center", marginBottom: "24px" }}>
          <div
            style={{
              width: "40px",
              height: "40px",
              borderRadius: "8px",
              background: "var(--color-primary)",
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              marginBottom: "14px",
            }}
          >
            <Terminal size={20} color="#fff" />
          </div>
          <h1 style={{ fontSize: "22px", fontWeight: 700, letterSpacing: "-0.02em" }}>
            Forgot your password?
          </h1>
          <p style={{ color: "var(--text-secondary)", fontSize: "13px", marginTop: "6px" }}>
            Enter your account email and we&apos;ll send password reset instructions if an account exists.
          </p>
        </div>

        {successMessage ? (
          <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
            <div
              role="status"
              style={{
                display: "flex",
                alignItems: "flex-start",
                gap: "10px",
                padding: "12px",
                borderRadius: "6px",
                background: "rgba(16, 185, 129, 0.1)",
                border: "1px solid rgba(16, 185, 129, 0.3)",
                color: "var(--text-main)",
                fontSize: "13px",
                lineHeight: 1.5,
              }}
            >
              <CheckCircle2 size={16} color="var(--color-human)" style={{ flexShrink: 0, marginTop: "2px" }} />
              <span>{successMessage}</span>
            </div>

            <button
              type="button"
              onClick={onBackToLogin}
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                gap: "6px",
                width: "100%",
                padding: "10px 14px",
                borderRadius: "6px",
                border: "1px solid var(--border-strong)",
                background: "var(--bg-surface-elevated)",
                color: "var(--text-main)",
                fontWeight: 500,
                cursor: "pointer",
              }}
            >
              <ArrowLeft size={14} />
              Return to Login
            </button>
          </div>
        ) : (
          <form onSubmit={handleSubmit} noValidate style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
            <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
              <label
                htmlFor="forgot-password-email"
                style={{ fontSize: "12px", fontWeight: 500, color: "var(--text-secondary)" }}
              >
                Email address
              </label>
              <div style={{ position: "relative", display: "flex", alignItems: "center" }}>
                <Mail
                  size={14}
                  color="var(--text-muted)"
                  style={{ position: "absolute", left: "11px", pointerEvents: "none" }}
                />
                <input
                  id="forgot-password-email"
                  type="email"
                  autoComplete="email"
                  placeholder="you@example.com"
                  value={email}
                  onChange={(e) => {
                    setEmail(e.target.value);
                    if (error) setError(null);
                  }}
                  disabled={loading}
                  required
                  style={{
                    width: "100%",
                    padding: "9px 12px 9px 32px",
                    borderRadius: "6px",
                    border: "1px solid var(--border-subtle)",
                    background: "var(--bg-app)",
                    color: "var(--text-main)",
                  }}
                />
              </div>
            </div>

            {error && (
              <div role="alert" style={{ color: "var(--color-danger)", fontSize: "12px", lineHeight: 1.4 }}>
                {error}
              </div>
            )}

            <button
              type="submit"
              disabled={loading}
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                gap: "6px",
                width: "100%",
                padding: "10px 14px",
                borderRadius: "6px",
                border: "1px solid var(--border-strong)",
                background: "var(--bg-surface-elevated)",
                color: "var(--text-main)",
                fontWeight: 500,
                cursor: loading ? "not-allowed" : "pointer",
                opacity: loading ? 0.65 : 1,
              }}
            >
              {loading ? "Sending instructions..." : "Send reset instructions"}
              {!loading && <ArrowRight size={14} />}
            </button>

            <button
              type="button"
              onClick={onBackToLogin}
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                gap: "6px",
                background: "transparent",
                border: "none",
                color: "var(--text-muted)",
                fontSize: "12px",
                cursor: "pointer",
                marginTop: "6px",
              }}
            >
              <ArrowLeft size={12} />
              Back to Login
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
