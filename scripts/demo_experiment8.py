"""
DevTrace Experiment 8 Demo Script: Forms, Security, and Validation
Run with: .venv/bin/python scripts/demo_experiment8.py
"""

import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from uuid import uuid4
from fastapi.testclient import TestClient
from app.main import app
from app.db.session import SessionLocal
from app.models import User, Project, ProjectMember, GitCommit, Decision
from sqlalchemy.exc import IntegrityError

client = TestClient(app)

GREEN = "\033[92m"
RED = "\033[91m"
BLUE = "\033[94m"
YELLOW = "\033[93m"
RESET = "\033[0m"
BOLD = "\033[1m"

def print_header(title):
    print(f"\n{BOLD}{BLUE}{'='*60}{RESET}")
    print(f"{BOLD}{BLUE}>>> {title}{RESET}")
    print(f"{BOLD}{BLUE}{'='*60}{RESET}")

def print_pass(msg):
    print(f"  {GREEN}[BLOCKED/VERIFIED]{RESET} {msg}")

def demo_form_validation():
    print_header("DEMO 1: Form Validation & Boundary Type Checks (Pydantic v2)")

    # 1. Invalid Email
    resp = client.post("/users", json={"name": "Alice", "email": "alice_without_domain"})
    assert resp.status_code == 422, f"Expected 422, got {resp.status_code}"
    print_pass("Invalid Email rejected with HTTP 422 (malformed email format)")

    # 2. Invalid Commit Hash (Must be 7-64 hex chars)
    resp = client.post("/commits", json={
        "project_id": str(uuid4()),
        "commit_hash": "non-hex-commit-hash-!",
        "message": "Initial commit",
        "commit_time": "2026-01-01T00:00:00Z",
        "changes": []
    })
    assert resp.status_code == 422
    print_pass("Malformed commit hash rejected with HTTP 422 (regex hex check failed)")

    # 3. Numeric range check (Confidence > 1.0)
    resp = client.post(f"/projects/{uuid4()}/decisions", json={
        "title": "Use FastAPI",
        "decision_type": "architecture",
        "status": "proposed",
        "reason_source": "EXPLICIT",
        "confidence": 1.75  # Must be <= 1.0
    })
    assert resp.status_code == 422
    print_pass("Confidence score > 1.0 rejected with HTTP 422 (out-of-bounds)")

    # 4. Negative Line Count
    resp = client.post("/commits", json={
        "project_id": str(uuid4()),
        "commit_hash": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
        "message": "Negative line test",
        "commit_time": "2026-01-01T00:00:00Z",
        "changes": [
            {
                "file_path": "test.py",
                "change_type": "modified",
                "origin": "human",
                "lines_added": -50  # Must be >= 0
            }
        ]
    })
    assert resp.status_code == 422
    print_pass("Negative lines added (-50) rejected with HTTP 422 (ge=0 bound)")

def demo_mass_assignment():
    print_header("DEMO 2: Security — Mass Assignment Attack Prevention (extra='forbid')")

    # Attacker tries to inject unauthorized admin role during user registration
    payload = {
        "name": "Attacker",
        "email": f"attacker_{uuid4().hex[:6]}@example.com",
        "role": "superadmin",         # Unauthorized field
        "is_admin": True              # Unauthorized field
    }
    resp = client.post("/users", json=payload)
    assert resp.status_code == 422
    err_detail = str(resp.json())
    assert "extra_forbidden" in err_detail or "Extra inputs are not permitted" in err_detail
    print_pass("Injected 'role' and 'is_admin' fields rejected with HTTP 422 (extra='forbid')")

def demo_bola_idor():
    print_header("DEMO 3: Security — Broken Object-Level Authorization (BOLA/IDOR)")

    # Create user A and project A
    user_a_email = f"usera_{uuid4().hex[:6]}@example.com"
    r_user = client.post("/users", json={"name": "User A", "email": user_a_email})
    user_a_id = r_user.json()["user_id"]

    r_proj = client.post(
        "/projects",
        json={"project_name": "Classified Project A"},
        headers={"X-User-ID": user_a_id}
    )
    proj_a_id = r_proj.json()["project_id"]

    # Attacker (User B: authenticated user, but NOT a member of Project A)
    user_b_email = f"userb_{uuid4().hex[:6]}@example.com"
    r_user_b = client.post("/users", json={"name": "User B", "email": user_b_email})
    user_b_id = r_user_b.json()["user_id"]

    resp = client.get(f"/projects/{proj_a_id}/decisions", headers={"X-User-ID": user_b_id})
    assert resp.status_code == 404, f"Expected 404 concealment, got {resp.status_code}"
    print_pass(f"Non-member access returned HTTP 404 Not Found (BOLA resource concealment)")

def demo_sql_injection():
    print_header("DEMO 4: Security — SQL Injection (SQLi) Immunity")

    sqli_payload = "' OR '1'='1' --"
    user_email = f"sqli_{uuid4().hex[:6]}@example.com"
    r_user = client.post("/users", json={"name": "SQLi Test", "email": user_email})
    user_id = r_user.json()["user_id"]

    # Ingest project with SQL injection string in project name
    r_proj = client.post(
        "/projects",
        json={"project_name": f"Project {sqli_payload}"},
        headers={"X-User-ID": user_id}
    )
    assert r_proj.status_code == 201
    proj_name = r_proj.json()["project_name"]
    assert sqli_payload in proj_name
    print_pass(f"SQL injection fragment '{sqli_payload}' safely escaped & parameterized by SQLAlchemy")

def demo_database_constraints():
    print_header("DEMO 5: Database Layer Relational & Domain Integrity (PostgreSQL 16)")

    db = SessionLocal()
    try:
        # 1. Unique email constraint
        dup_email = f"dup_{uuid4().hex[:6]}@example.com"
        u1 = User(name="User 1", email=dup_email)
        db.add(u1)
        db.commit()

        u2 = User(name="User 2", email=dup_email)
        db.add(u2)
        try:
            db.commit()
            assert False, "Should have raised IntegrityError"
        except IntegrityError:
            db.rollback()
            print_pass("PostgreSQL UNIQUE(email) constraint caught duplicate email at DB layer")

        # 2. Check Constraint on status or confidence
        try:
            # Direct SQL with invalid confidence to test PostgreSQL CHECK constraint
            from sqlalchemy import text
            db.execute(text(
                "INSERT INTO decision (project_id, title, decision_type, status, reason_confidence) "
                "VALUES (:pid, 'Test', 'arch', 'proposed', 9.99)"
            ), {"pid": uuid4()})
            db.commit()
            assert False, "Should have raised CHECK constraint violation"
        except IntegrityError:
            db.rollback()
            print_pass("PostgreSQL CHECK(reason_confidence <= 1) enforced directly by database engine")

    finally:
        db.close()

if __name__ == "__main__":
    print(f"\n{BOLD}{GREEN}DevTrace DBMS Lab — Experiment 8 Live Verification{RESET}")
    demo_form_validation()
    demo_mass_assignment()
    demo_bola_idor()
    demo_sql_injection()
    demo_database_constraints()
    print(f"\n{BOLD}{GREEN}All 5 Experiment 8 Security & Validation Demos Succeeded!{RESET}\n")
