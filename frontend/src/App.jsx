import React, { useEffect, useState } from "react";
import { Navbar } from "./components/Navbar";
import { CandidateStudio } from "./pages/CandidateStudio";
import { ForgotPassword } from "./pages/ForgotPassword";
import { Login } from "./pages/Login";
import { Projects } from "./pages/Projects";
import { ProjectWorkspace } from "./pages/ProjectWorkspace";
import { ResetPassword } from "./pages/ResetPassword";
import { fetchCurrentUser, logout } from "./api/client";

function readRecoveryRoute() {
  if (typeof window === "undefined") {
    return { view: "default", token: "" };
  }
  const pathname = window.location.pathname.replace(/\/+$/, "") || "/";
  if (pathname === "/forgot-password") {
    return { view: "forgot-password", token: "" };
  }
  if (pathname === "/reset-password") {
    const params = new URLSearchParams(window.location.search);
    return { view: "reset-password", token: params.get("token") || "" };
  }
  return { view: "default", token: "" };
}

export default function App() {
  const [user, setUser] = useState(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [activeTab, setActiveTab] = useState("projects");
  const [offlineNlpMode, setOfflineNlpMode] = useState(false);
  const [workspaceProject, setWorkspaceProject] = useState(null);
  const [recoveryRoute, setRecoveryRoute] = useState(readRecoveryRoute);

  const navigatePath = (nextPath) => {
    if (typeof window !== "undefined" && window.history && window.history.pushState) {
      window.history.pushState({}, "", nextPath);
    }
    setRecoveryRoute(readRecoveryRoute());
  };

  useEffect(() => {
    const handlePopState = () => {
      setRecoveryRoute(readRecoveryRoute());
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  useEffect(() => {
    async function checkAuth() {
      try {
        const me = await fetchCurrentUser();
        setUser(me);
        if (me) setActiveTab("projects");
      } catch {
        setUser(null);
      } finally {
        setAuthChecked(true);
      }
    }
    checkAuth();
  }, []);

  const handleLogout = async () => {
    await logout().catch(() => { });
    setUser(null);
    setOfflineNlpMode(false);
    setWorkspaceProject(null);
  };

  const openWorkspace = (project) => {
    setWorkspaceProject(project);
  };

  const closeWorkspace = () => {
    setWorkspaceProject(null);
  };

  if (recoveryRoute.view === "forgot-password") {
    return <ForgotPassword onBackToLogin={() => navigatePath("/")} />;
  }

  if (recoveryRoute.view === "reset-password") {
    return (
      <ResetPassword
        token={recoveryRoute.token}
        onBackToLogin={() => {
          setOfflineNlpMode(false);
          setWorkspaceProject(null);
          navigatePath("/");
        }}
        onRequestNewLink={() => navigatePath("/forgot-password")}
        onResetSuccess={() => {
          setUser(null);
          setWorkspaceProject(null);
        }}
      />
    );
  }

  if (!authChecked) {
    return (
      <div style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center", color: "var(--text-muted)" }}>
        Loading DevTrace...
      </div>
    );
  }

  if (!user && !offlineNlpMode) {
    return (
      <Login
        onAuthSuccess={(loggedInUser) => {
          setUser(loggedInUser);
          setActiveTab("projects");
        }}
        onOpenNlpOffline={() => {
          setOfflineNlpMode(true);
          setActiveTab("nlp");
        }}
        onForgotPassword={() => navigatePath("/forgot-password")}
      />
    );
  }

  // Workspace view replaces everything when a project is open
  if (workspaceProject && user) {
    return (
      <ProjectWorkspace
        key={workspaceProject.project_id}
        project={workspaceProject}
        currentUser={user}
        onBack={closeWorkspace}
      />
    );
  }

  return (
    <div style={{ minHeight: "100vh", display: "flex", flexDirection: "column" }}>
      <Navbar
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        user={user}
        onLogout={handleLogout}
        onBackToLogin={() => setOfflineNlpMode(false)}
      />
      <main style={{ flex: 1 }}>
        {activeTab === "projects" && user && (
          <Projects user={user} onOpenWorkspace={openWorkspace} />
        )}
        {activeTab === "nlp" && <CandidateStudio />}
      </main>
    </div>
  );
}
