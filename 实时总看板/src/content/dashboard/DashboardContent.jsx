import React, { useCallback, useEffect, useRef, useState } from "react";
import { HEARTBEAT_LIMIT, POLL_SECONDS } from "./RuntimeSignals.jsx";
import { WorkspaceDashboard } from "./WorkspaceDashboard.jsx";
import "./dashboard.css";

function useOverview() {
  const [value, setValue] = useState(null);
  const [error, setError] = useState(false);
  const [working, setWorking] = useState(false);
  const [checks, setChecks] = useState([]);
  const ongoing = useRef(null);

  const refresh = useCallback(async () => {
    if (ongoing.current) return;
    const request = new AbortController();
    const started = performance.now();
    ongoing.current = request;
    setWorking(true);
    const timeout = setTimeout(() => request.abort("timeout"), 6500);
    let ok = false;
    try {
      const response = await fetch("/api/dashboard/overview", { cache: "no-store", signal: request.signal });
      if (!response.ok) throw new Error("Overview unavailable");
      const payload = await response.json();
      if (!Array.isArray(payload.stages) || !payload.generatedAt) throw new Error("Invalid overview");
      ok = true;
      if (ongoing.current === request) {
        setValue(payload);
        setError(false);
      }
    } catch {
      if (ongoing.current === request) setError(true);
    } finally {
      clearTimeout(timeout);
      if (ongoing.current === request) {
        const check = { id: started, at: Date.now(), ok, duration: Math.round(performance.now() - started) };
        setChecks(previous => [...previous.slice(-(HEARTBEAT_LIMIT - 1)), check]);
        ongoing.current = null;
        setWorking(false);
      }
    }
  }, []);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, POLL_SECONDS * 1000);
    return () => {
      clearInterval(timer);
      const request = ongoing.current;
      ongoing.current = null;
      request?.abort();
    };
  }, [refresh]);

  function applyControl(control) {
    const request = ongoing.current;
    ongoing.current = null;
    request?.abort();
    setValue(previous => previous ? { ...previous, control } : previous);
    refresh();
  }
  return { value, error, working, refresh, checks, applyControl };
}

export function DashboardContent() {
  const { value, error, working, refresh, checks, applyControl } = useOverview();
  return <WorkspaceDashboard value={value} error={error} working={working}
    refresh={refresh} checks={checks} applyControl={applyControl} />;
}
