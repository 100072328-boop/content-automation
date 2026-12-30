import React, { useEffect, useState } from "react";

export function GraphicText({ href, title }) {
  const [value, setValue] = useState({ text: null, failed: false });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setValue({ text: null, failed: false });
    (async () => {
      try {
        const response = await fetch(href, { signal: controller.signal, cache: "no-store" });
        if (!response.ok) throw new Error("图文正文读取失败");
        const text = await response.text();
        if (!controller.signal.aborted) setValue({ text, failed: false });
      } catch {
        if (!controller.signal.aborted) setValue({ text: null, failed: true });
      }
    })();
    return () => controller.abort();
  }, [href, attempt]);
  if (value.failed) return <div role="status">
    <p>暂时无法读取正文。</p>
    <button type="button" className="ops-text-button" onClick={() => setAttempt(attempt + 1)}>重试</button>
  </div>;
  if (value.text == null) return <p role="status">正在读取正文…</p>;
  const paragraphs = value.text.trim().split(/\r?\n[ \t]*\r?\n/);
  if (paragraphs[0] === `# ${title}`) paragraphs.shift();
  return paragraphs.map((paragraph, index) => <p key={index}>
    {/^https?:\/\/\S+$/i.test(paragraph)
      ? <a href={paragraph} target="_blank" rel="noreferrer">{paragraph}</a> : paragraph}
  </p>);
}

