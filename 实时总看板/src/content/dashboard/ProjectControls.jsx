import React, { useEffect, useRef, useState } from "react";
import "./project-controls.css";

const ACTIONS = {
  pause: { title: "暂停项目", detail: "停止接新任务。正在运行的任务会先收尾。", confirm: "确认暂停" },
  resume: { title: "开启项目", detail: "恢复接单，继续按线索时效规则运行。", confirm: "确认开启" },
  reset: {
    title: "重置线索与题池",
    detail: "清空当前项目的线索、分析结果和题池，并取消旧的采集待办。重置后项目保持暂停。",
    confirm: "确认重置",
  },
};
const PREVIEW = [
  ["signals", "已采集线索"],
  ["backupSignals", "其中 24–36 小时的线索"],
  ["analysisBatches", "已完成的分析批次"],
  ["handoffAngles", "已审核待交接角度"],
  ["standbyTopics", "备选选题"],
  ["officialTopics", "正式题池"],
  ["collectorTasks", "待取消的采集任务"],
];

function formatCount(value) {
  return value.toLocaleString("zh-CN");
}

function ConfirmAction({ action, onClose, onApplied, readOnlyPreview }) {
  const dialog = useRef(null);
  const password = useRef(null);
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const item = ACTIONS[action];

  useEffect(() => {
    dialog.current.showModal();
    if (action !== "reset") return;
    const request = new AbortController();
    async function loadPreview() {
      try {
        const response = await fetch("/api/project/reset-preview", { signal: request.signal, cache: "no-store" });
        if (!response.ok) throw new Error();
        setPreview(await response.json());
        password.current?.focus();
      } catch {
        if (!request.signal.aborted) setError("暂时无法读取清空范围。关闭后可重新打开。");
      }
    }
    loadPreview();
    return () => request.abort();
  }, [action]);

  async function submit(event) {
    event.preventDefault();
    if (readOnlyPreview || busy || (action === "reset" && !preview)) return;
    const entered = password.current.value;
    password.current.value = "";
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`/api/project/${action}`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: entered }),
      });
      const payload = await response.json();
      if (!response.ok) {
        setError(payload.error || "暂时无法执行，请重试。");
        return;
      }
      onApplied(payload.control);
      onClose();
    } catch {
      setError("暂时无法连接总看板。请关闭窗口并刷新状态。");
    } finally {
      setBusy(false);
    }
  }

  return <dialog className="ops-control-dialog" ref={dialog} aria-labelledby="ops-control-title"
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}>
    <form onSubmit={submit}>
      <h2 id="ops-control-title">{item.title}</h2>
      <p>{item.detail}</p>
      {action === "reset" && <>
        {preview ? <dl className="ops-reset-counts">{PREVIEW.map(([key, label]) =>
          <div key={key}><dt>{label}</dt><dd>{formatCount(preview[key])}</dd></div>
        )}</dl> : !error && <p role="status">正在统计清空范围…</p>}
        <p><strong>额度恢复：</strong>采集、分析、选题、策划、图文制作。</p>
        <p><strong>保留：</strong>已发布归档、各平台数据、已占用的发布额度、Bot 配置、采集规则和历史工单。</p>
      </>}
      {readOnlyPreview ? <p className="ops-preview-control-note" role="note">只读预览 · 正式替换后按原管理密码验证流程执行。</p> :
        <label className="ops-control-password">管理密码
          <input ref={password} type="password" autoComplete="off" required maxLength={128}
            readOnly={busy} autoFocus={action !== "reset"} />
        </label>}
      {error && <p className="ops-control-error" role="alert">{error}</p>}
      <div className="ops-control-dialog-actions">
        <button type="button" className="ops-control-button" disabled={busy} onClick={onClose}>取消</button>
        <button type="submit" className="ops-control-button" data-danger={action === "reset"}
          disabled={readOnlyPreview || busy || (action === "reset" && !preview)}>{busy ? "正在验证…" : item.confirm}</button>
      </div>
    </form>
  </dialog>;
}

export function ProjectControls({ control, unavailable, onApplied, readOnlyPreview = false }) {
  const [action, setAction] = useState(null);
  if (!control) return null;
  const { mode, passwordReady, cleared, lastResetAt } = control;
  const runAction = mode === "running" ? "pause" : "resume";
  const runLabel = ACTIONS[runAction].title;
  const canOperate = !unavailable && (passwordReady || readOnlyPreview) && mode !== "resetting";
  return <div className="ops-project-controls">
    <div className="ops-project-actions" aria-label="项目管理">
      <button type="button" className="ops-control-button" onClick={() => setAction(runAction)}
        disabled={!canOperate || !["running", "paused"].includes(mode)}>{runLabel}</button>
      <button type="button" className="ops-control-button" data-danger="true" onClick={() => setAction("reset")}
        disabled={!canOperate || mode === "pausing"}>{mode === "reset_failed" ? "重试重置" : ACTIONS.reset.title}</button>
    </div>
    {(!passwordReady || mode === "reset_failed" || (mode === "paused" && cleared && lastResetAt)) &&
      <p className="ops-control-note" role="status">{!passwordReady ? "请先设置管理密码。" :
        mode === "reset_failed" ? "重置未完成，项目继续暂停。可重新确认重置。" :
          `上次重置清空 ${formatCount(cleared.signals)} 条线索、${formatCount(cleared.officialTopics)} 道正式选题。`}</p>}
    {action && <ConfirmAction action={action} onClose={() => setAction(null)} onApplied={onApplied} readOnlyPreview={readOnlyPreview} />}
  </div>;
}
