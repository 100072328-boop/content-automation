import React, { useEffect, useId, useRef, useState } from "react";

function GraphicThumbnail({ card, onOpen }) {
  const [unavailable, setUnavailable] = useState(false);
  return <li>
    {unavailable ? <span className="ops-preview-card-error">图卡暂不可读</span> :
      <button type="button" className="ops-graphic-thumbnail" aria-haspopup="dialog"
        aria-label={`查看大图 · ${card.label}`} onClick={onOpen}>
        <img src={card.href} alt={card.label} loading="lazy" onError={() => setUnavailable(true)} />
      </button>}
    <span className="ops-preview-caption">{card.label}</span>
  </li>;
}

function GraphicImage({ card }) {
  const [failed, setFailed] = useState(false);
  return failed ? <p role="status">这张图卡暂时无法读取。</p> :
    <img src={card.href} alt={card.label} onError={() => setFailed(true)} />;
}

function GraphicDialog({ cards, startAt, onClose }) {
  const dialog = useRef(null);
  const close = useRef(null);
  const titleId = useId();
  const [index, setIndex] = useState(startAt);
  const card = cards[index];
  const lastIndex = cards.length - 1;

  useEffect(() => {
    const element = dialog.current;
    if (!element.open) element.showModal();
    close.current.focus();
  }, []);

  function move(step) {
    setIndex(current => Math.min(lastIndex, Math.max(0, current + step)));
  }

  function handleKey(event) {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    move(event.key === "ArrowLeft" ? -1 : 1);
  }

  return <dialog className="ops-graphic-dialog" ref={dialog} aria-labelledby={titleId}
    onClose={onClose} onCancel={event => event.stopPropagation()} onKeyDown={handleKey}
    onClick={event => { if (event.target === event.currentTarget) dialog.current.close(); }}>
    <div className="ops-graphic-viewer">
      <header className="ops-graphic-viewer-header">
        <h2 id={titleId}>图卡预览</h2>
        <button type="button" ref={close} onClick={() => dialog.current.close()}>关闭</button>
      </header>
      <div className="ops-graphic-viewer-image">
        <GraphicImage key={card.href} card={card} />
      </div>
      <footer className="ops-graphic-viewer-position" aria-live="polite" aria-atomic="true">
        <strong>{index + 1} / {cards.length}</strong>
        <span>{card.label}</span>
      </footer>
    </div>
    <button type="button" className="ops-graphic-nav ops-graphic-prev" aria-label="上一张"
      aria-disabled={index === 0} onClick={() => move(-1)}>
      <span className="ops-graphic-nav-arrow" aria-hidden="true" />
      <span className="ops-graphic-nav-label">上一张</span>
    </button>
    <button type="button" className="ops-graphic-nav ops-graphic-next" aria-label="下一张"
      aria-disabled={index === lastIndex} onClick={() => move(1)}>
      <span className="ops-graphic-nav-label">下一张</span>
      <span className="ops-graphic-nav-arrow" aria-hidden="true" />
    </button>
  </dialog>;
}

export function GraphicGallery({ cards, compact = false }) {
  const [gallery, setGallery] = useState(null);
  const opener = useRef(null);
  return <>
    <ol className={compact ? "ops-preview-cards ops-preview-cards-compact" : "ops-preview-cards"} aria-label="图卡">
      {cards.map((card, index) => <GraphicThumbnail key={card.href} card={card} onOpen={event => {
        opener.current = event.currentTarget;
        setGallery({ cards, startAt: index });
      }} />)}
    </ol>
    {gallery && <GraphicDialog {...gallery} onClose={() => {
      setGallery(null);
      opener.current?.focus({ preventScroll: true });
    }} />}
  </>;
}
