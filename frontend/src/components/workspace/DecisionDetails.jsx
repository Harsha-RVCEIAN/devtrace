/**
 * frontend/src/components/workspace/DecisionDetails.jsx
 *
 * Description, rationale, alternatives and evidence of one decision. The
 * alternatives and evidence are fetched when the component mounts, so render it
 * (key it by decision_id) only when the user asks to see the details.
 */

import React, { useEffect, useState } from "react";
import { fetchAlternatives, fetchEvidence } from "../../api/client";

const ALT_COLORS = { selected: "#10b981", rejected: "#ef4444", considered: "#9ca3af" };

const labelStyle = {
  fontSize: "10px",
  fontWeight: 700,
  textTransform: "uppercase",
  color: "var(--text-muted)",
  margin: "10px 0 3px",
};

export function DecisionDetails({ decision }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setDetail(null);
    setError(false);
    Promise.all([fetchAlternatives(decision.decision_id), fetchEvidence(decision.decision_id)])
      .then(([alternatives, evidence]) => {
        if (!cancelled) setDetail({ alternatives, evidence });
      })
      .catch(() => {
        if (!cancelled) setError(true);
      });
    return () => {
      cancelled = true;
    };
  }, [decision.decision_id]);

  return (
    <div style={{ fontSize: "12px", color: "var(--text-secondary)", lineHeight: 1.45 }}>
      {decision.description && <div>{decision.description}</div>}

      <div style={labelStyle}>Rationale ({decision.reason_source_type})</div>
      <div>{decision.reason_text || "No rationale recorded"}</div>

      {error && <div style={{ marginTop: "8px", color: "var(--color-danger)" }}>Could not load details.</div>}
      {!detail && !error && <div style={{ marginTop: "8px" }}>Loading…</div>}

      {detail && (
        <>
          <div style={labelStyle}>Alternatives</div>
          {detail.alternatives.length === 0 ? (
            <div>None recorded</div>
          ) : (
            detail.alternatives.map((a) => (
              <div key={a.alternative_id}>
                <span style={{ color: ALT_COLORS[a.selection_status], fontWeight: 600 }}>{a.selection_status}</span>{" "}
                {a.description}
              </div>
            ))
          )}

          {detail.evidence.length > 0 && (
            <>
              <div style={labelStyle}>Evidence</div>
              {detail.evidence.map((e) => (
                <div key={e.evidence_id} style={{ fontStyle: "italic", marginBottom: "4px" }}>
                  {e.source_reference.length > 260 ? `${e.source_reference.slice(0, 260)}…` : e.source_reference}
                </div>
              ))}
            </>
          )}
        </>
      )}
    </div>
  );
}
