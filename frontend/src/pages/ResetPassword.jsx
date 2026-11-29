import React, { useState } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, CheckCircle2, Eye, EyeOff, Terminal } from "lucide-react";
import { resetPassword } from "../api/client";

export function validateNewPassword(password, confirmPassword) {
  if (!password || password.length < 8) {
    return "Password must be at least 8 characters long.";
  }
  if (password.length > 128) {
    return "Password must be 128 characters or fewer.";
  }
  if (!password.trim()) {
    return "Password cannot consist only of spaces.";
  }
  if (password !== confirmPassword) {
    return "Passwords do not match.";
  }
  return null;
}

export function ResetPassword({ token, onBackToLogin, onRequestNewLink, onResetSuccess }) {
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showNewPassword, setShowNewPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [tokenError, setTokenError] = useState(false);
  const [successMessage, setSuccessMessage] = useState(null);

  const trimmedToken = String(token || "").trim();
  const hasToken = trimmedToken.length > 0;
  const passwordsMismatch = confirmPassword.length > 0 && newPassword !== confirmPassword;

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError(null);
    setTokenError(false);

    if (!hasToken) {
      setTokenError(true);
      setError("This password reset link is missing a token. Please request a new reset link.");
      return;
    }

    const validationError = validateNewPassword(newPassword, confirmPassword);
    if (validationError) {
      setError(validationError);
      return;
    }

    setLoading(true);
    try {
      const data = await resetPassword(trimmedToken, newPassword);
      setSuccessMessage(
        data?.message ||
          "Your password has been reset successfully. You can now sign in with your new password."
      );
      setNewPassword("");
      setConfirmPassword("");
      if (typeof window !== "undefined" && window.history && window.history.replaceState) {
        window.history.replaceState({}, "", "/reset-password");
      }
      if (onResetSuccess) {
        onResetSuccess();
      }
    } catch (err) {
      if (err && typeof err.status === "number") {
        if (err.status === 400) {
          setTokenError(true);
        }
        setError(err.message || "Unable to reset password.");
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
            Set a new password
          </h1>
          <p style={{ color: "var(--text-secondary)", fontSize: "13px", marginTop: "6px" }}>
            Choose a strong password of at least 8 characters for your DevTrace account.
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
              Return to Login
              <ArrowRight size={14} />
            </button>
          </div>
        ) : !hasToken ? (
          <div style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
            <div
              role="alert"
              style={{
                display: "flex",
                alignItems: "flex-start",
                gap: "10px",
                padding: "12px",
                borderRadius: "6px",
                background: "rgba(239, 68, 68, 0.1)",
                border: "1px solid rgba(239, 68, 68, 0.3)",
                color: "var(--text-main)",
                fontSize: "13px",
                lineHeight: 1.5,
              }}
            >
              <AlertCircle size={16} color="var(--color-danger)" style={{ flexShrink: 0, marginTop: "2px" }} />
              <span>
                This password reset link is invalid or incomplete. Request a new password reset email to continue.
              </span>
            </div>

            {onRequestNewLink && (
              <button
                type="button"
                onClick={onRequestNewLink}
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
                Request a new reset link
                <ArrowRight size={14} />
              </button>
            )}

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
              }}
            >
              <ArrowLeft size={12} />
              Back to Login
            </button>
          </div>
        ) : (
          <form onSubmit={handleSubmit} noValidate style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
            <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
              <label
                htmlFor="reset-new-password"
                style={{ fontSize: "12px", fontWeight: 500, color: "var(--text-secondary)" }}
              >
                New password
              </label>
              <div style={{ position: "relative", display: "flex", alignItems: "center" }}>
                <input
                  id="reset-new-password"
                  type={showNewPassword ? "text" : "password"}
                  autoComplete="new-password"
                  placeholder="New password (min 8 chars)"
                  value={newPassword}
                  onChange={(e) => {
                    setNewPassword(e.target.value);
                    if (error) setError(null);
                  }}
                  disabled={loading}
                  required
                  minLength={8}
                  maxLength={128}
                  style={{
                    width: "100%",
                    padding: "9px 36px 9px 12px",
                    borderRadius: "6px",
                    border: "1px solid var(--border-subtle)",
                    background: "var(--bg-app)",
                    color: "var(--text-main)",
                  }}
                />
                <button
                  type="button"
                  onClick={() => setShowNewPassword((v) => !v)}
                  aria-label={showNewPassword ? "Hide new password" : "Show new password"}
                  style={{
                    position: "absolute",
                    right: "8px",
                    background: "transparent",
                    border: "none",
                    color: "var(--text-muted)",
                    cursor: "pointer",
                    display: "inline-flex",
                    alignItems: "center",
                    padding: "4px",
                  }}
                >
                  {showNewPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
              <label
                htmlFor="reset-confirm-password"
                style={{ fontSize: "12px", fontWeight: 500, color: "var(--text-secondary)" }}
              >
                Confirm new password
              </label>
              <div style={{ position: "relative", display: "flex", alignItems: "center" }}>
                <input
                  id="reset-confirm-password"
                  type={showConfirmPassword ? "text" : "password"}
                  autoComplete="new-password"
                  placeholder="Confirm new password"
                  value={confirmPassword}
                  onChange={(e) => {
                    setConfirmPassword(e.target.value);
                    if (error) setError(null);
                  }}
                  disabled={loading}
                  required
                  minLength={8}
                  maxLength={128}
                  style={{
                    width: "100%",
                    padding: "9px 36px 9px 12px",
                    borderRadius: "6px",
                    border: `1px solid ${passwordsMismatch ? "var(--color-danger)" : "var(--border-subtle)"}`,
                    background: "var(--bg-app)",
                    color: "var(--text-main)",
                  }}
                />
                <button
                  type="button"
                  onClick={() => setShowConfirmPassword((v) => !v)}
                  aria-label={showConfirmPassword ? "Hide confirm password" : "Show confirm password"}
                  style={{
                    position: "absolute",
                    right: "8px",
                    background: "transparent",
                    border: "none",
                    color: "var(--text-muted)",
                    cursor: "pointer",
                    display: "inline-flex",
                    alignItems: "center",
                    padding: "4px",
                  }}
                >
                  {showConfirmPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
              {passwordsMismatch && (
                <div style={{ color: "var(--color-danger)", fontSize: "12px" }}>
                  Passwords do not match.
                </div>
              )}
            </div>

            {error && (
              <div role="alert" style={{ color: "var(--color-danger)", fontSize: "12px", lineHeight: 1.4 }}>
                {error}
              </div>
            )}

            <button
              type="submit"
              disabled={loading || passwordsMismatch}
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
                cursor: loading || passwordsMismatch ? "not-allowed" : "pointer",
                opacity: loading || passwordsMismatch ? 0.65 : 1,
              }}
            >
              {loading ? "Resetting password..." : "Reset password"}
              {!loading && <ArrowRight size={14} />}
            </button>

            {tokenError && onRequestNewLink && (
              <button
                type="button"
                onClick={onRequestNewLink}
                style={{
                  background: "transparent",
                  border: "none",
                  color: "var(--color-primary)",
                  fontSize: "12px",
                  cursor: "pointer",
                  textDecoration: "underline",
                }}
              >
                Request a new password reset link
              </button>
            )}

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
                marginTop: "4px",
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
