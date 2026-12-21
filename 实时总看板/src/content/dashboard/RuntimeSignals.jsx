import React, { useEffect, useRef } from "react";

export const POLL_SECONDS = 5;
export const HEARTBEAT_LIMIT = 12;

const HEADER_PARTICLES = Array.from({ length: 72 }, (_, index) => {
  const lane = index % 4;
  const position = (Math.floor(index / 4) + lane * .22) / 17.75;
  const height = 49 + Math.sin(position * Math.PI * 4.2 + lane * .35) * 19 + (lane - 1.5) * 12;
  return {
    "--particle-x": `${(position * 100).toFixed(2)}%`,
    "--particle-y": `${height.toFixed(2)}%`,
    "--particle-size": `${[2, 3, 2.5, 2][lane]}px`,
    "--particle-delay": `${(-position * 5.2 - lane * .13).toFixed(2)}s`,
  };
});

export function RuntimeParticles() {
  return <div className="ops-hero-particles ws-header-particles" aria-hidden="true">
    {HEADER_PARTICLES.map((style, index) => <i key={index} style={style} />)}
  </div>;
}

const ORB_SIZE = 480;
const MIDPOINT = ORB_SIZE / 2;
const ORB_RADIUS = 176;
const FIELD_RADIUS = 162;
const OUTER_RADIUS = 211;
const TILT = .24;
const SIN_TILT = Math.sin(TILT);
const COS_TILT = Math.cos(TILT);
const POINT_COUNT = 1180;
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
const ORB_POINTS = Array.from({ length: POINT_COUNT }, (_, index) => {
  const y = 1 - (index + .5) * 2 / POINT_COUNT;
  const radius = Math.sqrt(1 - y * y);
  const angle = index * GOLDEN_ANGLE + .35;
  return {
    x: Math.cos(angle) * radius,
    y,
    z: Math.sin(angle) * radius,
    size: .76 + .24 * Math.sin(angle * .65 + y * 14),
  };
});
const COMPACT_ORB_POINTS = ORB_POINTS.filter((_, index) => index % 3 === 0);
const ORB_COLORS = {
  ok: ["#a6cfc2", "#75b5a2", "#419c84", "#18866d", "#0c7059"],
  attention: ["#e0cba5", "#d0ac72", "#c08d42", "#aa701b", "#8c5411"],
  offline: ["#e4c3c7", "#d69aa4", "#c77884", "#b65060", "#a33d50"],
};

function drawOrb(context, palette, motion, magnet, compact) {
  const sinYaw = Math.sin(motion.angle);
  const cosYaw = Math.cos(motion.angle);
  const baseRadius = ORB_RADIUS + 3.5 * Math.sin(motion.seconds * 1.65);
  const pointerX = magnet.x - MIDPOINT;
  const pointerY = magnet.y - MIDPOINT;
  const distance = Math.hypot(pointerX, pointerY);
  const axisX = pointerX / Math.max(1, distance);
  const axisY = pointerY / Math.max(1, distance);
  const stretch = magnet.power * Math.min(1, distance / ORB_RADIUS);
  const swirl = .46 + .14 * Math.sin(motion.seconds * 3.1);
  const layers = palette.map(() => []);
  const trails = [];
  context.clearRect(0, 0, ORB_SIZE, ORB_SIZE);
  for (const point of compact ? COMPACT_ORB_POINTS : ORB_POINTS) {
    const x = point.x * cosYaw + point.z * sinYaw;
    const depth = point.z * cosYaw - point.x * sinYaw;
    const y = point.y * COS_TILT - depth * SIN_TILT;
    const front = depth * COS_TILT + point.y * SIN_TILT;
    const perspective = baseRadius * (1 + front * .11);
    const projectedX = x * perspective;
    const projectedY = y * perspective;
    const dx = pointerX - projectedX;
    const dy = pointerY - projectedY;
    const reach = Math.max(0, 1 - (dx * dx + dy * dy) / FIELD_RADIUS ** 2);
    const influence = magnet.power * reach ** 2 * (.68 + front * .3);

    // The near side stretches toward the pointer while nearby particles curve into it.
    const facing = Math.max(0, x * axisX + y * axisY);
    const warp = stretch * (6 + 29 * facing ** 2);
    const pull = influence * (1.13 - .24 * reach);
    let offsetX = projectedX + axisX * warp + dx * pull - dy * influence * swirl;
    let offsetY = projectedY + axisY * warp + dy * pull + dx * influence * swirl;
    if (magnet.power) {
      const radius = Math.hypot(offsetX, offsetY);
      if (radius > OUTER_RADIUS) {
        const scale = (OUTER_RADIUS + 13 * (1 - Math.exp((OUTER_RADIUS - radius) / 13))) / radius;
        offsetX *= scale;
        offsetY *= scale;
      }
    }

    const px = MIDPOINT + offsetX;
    const py = MIDPOINT + offsetY;
    const pulse = .045 * Math.sin(motion.seconds * 2.4 - y * 3);
    const light = Math.max(0, .48 + front * .41 - x * .16 - y * .11 + pulse + influence * .7);
    const layer = Math.min(palette.length - 1, Math.floor(light * palette.length));
    const size = (1.14 + Math.max(0, front) * 1.28) * point.size * (compact ? 1.9 : 1.2);
    layers[layer].push([px, py, size * (1 + influence * .42)]);
    if (influence > .15) {
      trails.push([px, py, px - (offsetX - projectedX) * .42, py - (offsetY - projectedY) * .42]);
    }
  }
  if (trails.length) {
    context.strokeStyle = palette[3];
    context.globalAlpha = .37 * magnet.power;
    context.lineWidth = 1;
    context.beginPath();
    for (const [x, y, tailX, tailY] of trails) {
      context.moveTo(tailX, tailY);
      context.lineTo(x, y);
    }
    context.stroke();
    context.globalAlpha = 1;
  }
  for (const [index, points] of layers.entries()) {
    context.fillStyle = palette[index];
    context.beginPath();
    for (const [x, y, radius] of points) {
      context.moveTo(x + radius, y);
      context.arc(x, y, radius, 0, Math.PI * 2);
    }
    context.fill();
  }
}

export function RuntimeOrb({ state, compact = false }) {
  const field = useRef(null);
  const canvas = useRef(null);
  const motion = useRef({ angle: .35, seconds: 0 });

  useEffect(() => {
    const surface = field.current;
    const element = canvas.current;
    const context = element.getContext("2d");
    if (!context) return;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const palette = ORB_COLORS[state];
    const magnet = { x: MIDPOINT, y: MIDPOINT, power: 0 };
    const target = { ...magnet };
    let visible = false;
    let frame = 0;
    let last = 0;

    function canAnimate() {
      return visible && !document.hidden && !reduced.matches && state === "ok";
    }

    function tick(now) {
      const elapsed = now - last;
      if (elapsed >= (target.power || magnet.power ? 14 : 30)) {
        const step = Math.min(elapsed, 60);
        const follow = 1 - Math.exp(-step / 48);
        const ease = 1 - Math.exp(-step / (target.power ? 74 : 140));
        magnet.x += (target.x - magnet.x) * follow;
        magnet.y += (target.y - magnet.y) * follow;
        magnet.power += (target.power - magnet.power) * ease;
        if (Math.abs(target.power - magnet.power) < .003) magnet.power = target.power;
        const seconds = step / 1000;
        motion.current.angle = (motion.current.angle + seconds * (.21 - .14 * magnet.power)) % (2 * Math.PI);
        motion.current.seconds += seconds;
        drawOrb(context, palette, motion.current, magnet, compact);
        last = now;
      }
      frame = requestAnimationFrame(tick);
    }

    function track(event) {
      if (event.pointerType === "touch" || !canAnimate()) return;
      const bounds = element.getBoundingClientRect();
      if (!bounds.width || !bounds.height) return;
      target.x = Math.max(0, Math.min(ORB_SIZE, (event.clientX - bounds.left) * ORB_SIZE / bounds.width));
      target.y = Math.max(0, Math.min(ORB_SIZE, (event.clientY - bounds.top) * ORB_SIZE / bounds.height));
      if (!magnet.power) {
        magnet.x = target.x;
        magnet.y = target.y;
      }
      target.power = 1;
    }

    function release() {
      target.power = 0;
    }

    function syncMotion() {
      cancelAnimationFrame(frame);
      if (canAnimate()) {
        last = performance.now();
        frame = requestAnimationFrame(tick);
        return;
      }
      target.power = 0;
      magnet.power = 0;
      drawOrb(context, palette, motion.current, magnet, compact);
    }

    drawOrb(context, palette, motion.current, magnet, compact);
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      syncMotion();
    });
    observer.observe(surface);
    surface.addEventListener("pointerenter", track);
    surface.addEventListener("pointermove", track);
    surface.addEventListener("pointerleave", release);
    surface.addEventListener("pointercancel", release);
    reduced.addEventListener("change", syncMotion);
    document.addEventListener("visibilitychange", syncMotion);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      surface.removeEventListener("pointerenter", track);
      surface.removeEventListener("pointermove", track);
      surface.removeEventListener("pointerleave", release);
      surface.removeEventListener("pointercancel", release);
      reduced.removeEventListener("change", syncMotion);
      document.removeEventListener("visibilitychange", syncMotion);
    };
  }, [state, compact]);

  return <span ref={field} className="ops-orb" data-status={state} aria-hidden="true">
    <canvas ref={canvas} width={ORB_SIZE} height={ORB_SIZE} />
  </span>;
}

export function Heartbeat({ checks, stamp }) {
  const latest = checks.at(-1);
  const successes = checks.filter(check => check.ok).length;
  return <section className="ops-panel ops-heartbeat" aria-labelledby="ops-heartbeat-title">
    <div className="ops-heartbeat-head">
      <h2 id="ops-heartbeat-title">连接心跳</h2>
      <span>每 {POLL_SECONDS} 秒</span>
    </div>
    <div className="ops-heartbeat-reading">
      <span>本机请求</span>
      <strong className={latest && !latest.ok ? "failed" : ""}>
        {latest ? latest.ok ? <>{latest.duration} <small>ms</small></> : "请求失败" : "等待响应"}
      </strong>
    </div>
    <div className="ops-heartbeat-plot" role="img"
      data-latest={latest ? latest.ok ? "ok" : "failed" : undefined}
      style={{ "--heartbeat-limit": HEARTBEAT_LIMIT, "--heartbeat-interval": `${POLL_SECONDS}s` }}
      aria-label={checks.length ? `最近 ${checks.length} 次请求，成功 ${successes} 次，失败 ${checks.length - successes} 次` : "等待首次请求"}>
      <div className="ops-heartbeat-trace">
        <div key={latest?.id} className="ops-heartbeat-track">
          {Array.from({ length: HEARTBEAT_LIMIT - checks.length }, (_, index) => <i key={`empty-${index}`} />)}
          {checks.map(check => <i key={check.id} className={check.ok ? "ok" : "failed"}
            title={`${stamp(check.at)} · ${check.ok ? `${check.duration} ms` : "请求失败"}`} />)}
        </div>
      </div>
    </div>
    <div className="ops-heartbeat-meta">
      <span>{checks.length ? `最近 ${checks.length} 次请求` : "等待首次请求"}</span>
      {latest && <time dateTime={new Date(latest.at).toISOString()}>{stamp(latest.at)}</time>}
    </div>
  </section>;
}
