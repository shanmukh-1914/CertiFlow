(() => {
  console.info("[CertiFlow] space-background.js loaded");

  function initSpaceBackground() {
    if (!document.body || document.getElementById("certiflow-space-bg")) {
      return;
    }

    const canvas = document.createElement("canvas");
    canvas.id = "certiflow-space-bg";
    canvas.setAttribute("aria-hidden", "true");
    document.body.appendChild(canvas);
    console.info("[CertiFlow] space-background canvas created:", canvas.id);

    const ctx = canvas.getContext("2d");
    if (!ctx) {
      return;
    }

  const reducedMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
  let width = 0;
  let height = 0;
  let dpr = 1;
  let rafId = null;
  let mouseX = 0;
  let mouseY = 0;
  let targetMouseX = 0;
  let targetMouseY = 0;

  const PARTICLE_COLORS = [
    "#FFD76A", // Gold (dominant)
    "#F5C84C", // Warm Yellow (dominant)
    "#FFD76A", // Gold (weighted)
    "#FFFFFF", // Soft White
    "#A9CCFF", // Light Blue
  ];

  let particles = [];
  let certificates = [];
  let dustClusters = [];

  function resize() {
    width = window.innerWidth || 1280;
    height = window.innerHeight || 720;
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    initScene();
  }

  function initScene() {
    const area = width * height;
    const particleCount = Math.min(180, Math.max(55, Math.floor(area / 9500)));
    const certCount = width < 768 ? 3 : 6;

    particles = Array.from({ length: particleCount }, (_, idx) => {
      const layer = idx % 3; // 0: bg, 1: mid, 2: fg
      const depth = layer === 0 ? 0.28 + Math.random() * 0.2 : layer === 1 ? 0.52 + Math.random() * 0.25 : 0.82 + Math.random() * 0.28;
      const baseRadius = layer === 0 ? 1.0 + Math.random() * 0.8 : layer === 1 ? 1.6 + Math.random() * 1.2 : 2.3 + Math.random() * 1.4;
      const color = PARTICLE_COLORS[Math.floor(Math.random() * PARTICLE_COLORS.length)];
      return {
        x: Math.random() * width,
        y: Math.random() * height,
        z: depth,
        r: baseRadius,
        vx: (Math.random() - 0.5) * 0.25 * depth,
        vy: (-0.1 - Math.random() * 0.24) * depth,
        color,
        glow: layer === 2 || color === "#FFD76A" || color === "#F5C84C",
        twinklePhase: Math.random() * Math.PI * 2,
        twinkleSpeed: 0.008 + Math.random() * 0.015,
      };
    });

    dustClusters = Array.from({ length: 3 }, (_, i) => ({
      x: width * (0.2 + i * 0.3),
      y: height * (0.25 + (i % 2) * 0.45),
      r: Math.min(width, height) * (0.18 + i * 0.04),
      vx: (i % 2 === 0 ? 1 : -1) * 0.06,
      vy: -0.04,
      color: i === 1 ? "rgba(169, 204, 255, 0.08)" : "rgba(255, 215, 106, 0.09)",
    }));

    certificates = Array.from({ length: certCount }, (_, i) => {
      const depth = 0.55 + (i / certCount) * 0.45;
      return {
        x: Math.random() * width,
        y: Math.random() * height,
        z: depth,
        w: 72 * depth,
        h: 50 * depth,
        angle: (Math.random() - 0.5) * 0.35,
        vAngle: (Math.random() - 0.5) * 0.0012,
        vx: (Math.random() - 0.5) * 0.14 * depth,
        vy: (-0.06 - Math.random() * 0.12) * depth,
        floatPhase: Math.random() * Math.PI * 2,
      };
    });
  }

  function drawMiniatureCertificate(cert, time) {
    const bobY = Math.sin(time * 0.0008 + cert.floatPhase) * 4 * cert.z;
    const px = cert.x + mouseX * 18 * cert.z;
    const py = cert.y + bobY + mouseY * 18 * cert.z;

    ctx.save();
    ctx.translate(px, py);
    ctx.rotate(cert.angle);
    ctx.globalAlpha = 0.48 * cert.z;
    ctx.shadowBlur = 12;
    ctx.shadowColor = "rgba(245, 200, 76, 0.35)";

    // Paper card
    const hw = cert.w / 2;
    const hh = cert.h / 2;
    ctx.fillStyle = "rgba(32, 60, 104, 0.88)";
    ctx.strokeStyle = "#FFD76A";
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.roundRect(-hw, -hh, cert.w, cert.h, 5);
    ctx.fill();
    ctx.stroke();

    ctx.shadowBlur = 0;

    // Document lines
    ctx.fillStyle = "rgba(255, 255, 255, 0.78)";
    ctx.fillRect(-hw + 8, -hh + 10, cert.w * 0.55, 2.5);
    ctx.fillRect(-hw + 8, -hh + 18, cert.w * 0.7, 2);
    ctx.fillRect(-hw + 8, -hh + 26, cert.w * 0.45, 2);

    // Golden seal
    ctx.fillStyle = "#FFD76A";
    ctx.beginPath();
    ctx.arc(hw - 12, hh - 12, 5.5 * cert.z, 0, Math.PI * 2);
    ctx.fill();

    ctx.restore();
  }

  function renderFrame(time) {
    ctx.clearRect(0, 0, width, height);

    // Subtle atmospheric glow
    const grad = ctx.createRadialGradient(
      width * 0.78 + mouseX * 25,
      height * 0.2 + mouseY * 25,
      20,
      width * 0.78,
      height * 0.2,
      Math.max(width, height) * 0.65
    );
    grad.addColorStop(0, "rgba(245, 200, 76, 0.06)");
    grad.addColorStop(0.5, "rgba(23, 39, 71, 0.03)");
    grad.addColorStop(1, "rgba(16, 27, 53, 0)");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, width, height);

    mouseX += (targetMouseX - mouseX) * 0.05;
    mouseY += (targetMouseY - mouseY) * 0.05;

    for (let i = 0; i < dustClusters.length; i++) {
      const d = dustClusters[i];
      if (!reducedMotionQuery.matches) {
        d.x += d.vx;
        d.y += d.vy;
        if (d.y < -d.r) d.y = height + d.r;
        if (d.x < -d.r) d.x = width + d.r;
        if (d.x > width + d.r) d.x = -d.r;
      }
      const dg = ctx.createRadialGradient(d.x, d.y, 4, d.x, d.y, d.r);
      dg.addColorStop(0, d.color);
      dg.addColorStop(1, "rgba(8, 19, 41, 0)");
      ctx.fillStyle = dg;
      ctx.fillRect(d.x - d.r, d.y - d.r, d.r * 2, d.r * 2);
    }

    for (let i = 0; i < particles.length; i++) {
      const p = particles[i];
      if (!reducedMotionQuery.matches) {
        p.x += p.vx;
        p.y += p.vy;
        p.twinklePhase += p.twinkleSpeed;
        if (p.y < -10) p.y = height + 10;
        if (p.x < -10) p.x = width + 10;
        if (p.x > width + 10) p.x = -10;
      }

      const px = p.x + mouseX * 26 * p.z;
      const py = p.y + mouseY * 26 * p.z;
      const alpha = 0.65 + 0.35 * Math.sin(p.twinklePhase);

      ctx.save();
      ctx.globalAlpha = Math.max(0.35, alpha);
      if (p.glow) {
        ctx.shadowBlur = 10 * p.z;
        ctx.shadowColor = p.color;
      }
      ctx.fillStyle = p.color;
      ctx.beginPath();
      ctx.arc(px, py, p.r, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    for (let i = 0; i < certificates.length; i++) {
      const c = certificates[i];
      if (!reducedMotionQuery.matches) {
        c.x += c.vx;
        c.y += c.vy;
        c.angle += c.vAngle;
        if (c.y < -50) c.y = height + 50;
        if (c.x < -60) c.x = width + 60;
        if (c.x > width + 60) c.x = -60;
      }
      drawMiniatureCertificate(c, time);
    }
  }

  function loop(time) {
    if (!document.hidden) {
      renderFrame(time);
    }
    if (!reducedMotionQuery.matches) {
      rafId = window.requestAnimationFrame(loop);
    }
  }

  window.addEventListener("resize", resize, { passive: true });
  window.addEventListener(
    "mousemove",
    (e) => {
      if (width > 0 && height > 0) {
        targetMouseX = (e.clientX / width - 0.5) * 2;
        targetMouseY = (e.clientY / height - 0.5) * 2;
      }
    },
    { passive: true }
  );

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !reducedMotionQuery.matches && !rafId) {
      rafId = window.requestAnimationFrame(loop);
    } else if (document.hidden && rafId) {
      window.cancelAnimationFrame(rafId);
      rafId = null;
    }
  });

    resize();
    if (reducedMotionQuery.matches) {
      renderFrame(0);
      console.info("[CertiFlow] space-background initialized (reduced-motion static frame)");
    } else {
      rafId = window.requestAnimationFrame(loop);
      console.info("[CertiFlow] space-background animation initialized");
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initSpaceBackground);
  } else {
    initSpaceBackground();
  }
})();

