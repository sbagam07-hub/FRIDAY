const canvas = document.getElementById("field");
const ctx = canvas.getContext("2d");
const meters = document.getElementById("meters");
const processes = document.getElementById("processes");
const telemetry = document.getElementById("telemetry");
const historyBox = document.getElementById("history");
const statusEl = document.getElementById("status");
const routeEl = document.getElementById("route");
const heardEl = document.getElementById("heard");
const replyEl = document.getElementById("reply");
const scanPanel = document.getElementById("scanPanel");
const scanStage = document.getElementById("scanStage");
const evidenceCards = document.getElementById("evidenceCards");
const evidenceText = document.getElementById("evidenceText");
const evidenceDialog = document.getElementById("evidenceDialog");
const speakToggle = document.getElementById("speakToggle");
const debugToggle = document.getElementById("debugToggle");
const form = document.getElementById("commandForm");
const input = document.getElementById("commandInput");
const micButton = document.getElementById("micButton");

let particles = [];
let history = [];

function resize() {
  canvas.width = innerWidth * devicePixelRatio;
  canvas.height = innerHeight * devicePixelRatio;
  canvas.style.width = `${innerWidth}px`;
  canvas.style.height = `${innerHeight}px`;
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  particles = Array.from({ length: 100 }, () => ({
    x: Math.random() * innerWidth,
    y: Math.random() * innerHeight,
    vx: (Math.random() - 0.5) * 0.35,
    vy: (Math.random() - 0.5) * 0.35,
    r: Math.random() * 1.8 + 0.3,
  }));
}

function drawField() {
  ctx.clearRect(0, 0, innerWidth, innerHeight);
  const grad = ctx.createRadialGradient(innerWidth / 2, innerHeight / 2, 0, innerWidth / 2, innerHeight / 2, innerWidth * 0.65);
  grad.addColorStop(0, "rgba(0,246,255,.09)");
  grad.addColorStop(0.42, "rgba(255,77,243,.04)");
  grad.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, innerWidth, innerHeight);

  ctx.strokeStyle = "rgba(0,246,255,.055)";
  ctx.lineWidth = 1;
  for (let x = 0; x < innerWidth; x += 64) {
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, innerHeight); ctx.stroke();
  }
  for (let y = 0; y < innerHeight; y += 64) {
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(innerWidth, y); ctx.stroke();
  }

  for (const p of particles) {
    p.x += p.vx; p.y += p.vy;
    if (p.x < 0 || p.x > innerWidth) p.vx *= -1;
    if (p.y < 0 || p.y > innerHeight) p.vy *= -1;
    ctx.fillStyle = "rgba(0,246,255,.55)";
    ctx.beginPath(); ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2); ctx.fill();
  }
  requestAnimationFrame(drawField);
}

function setStatus(value) {
  statusEl.textContent = value;
  statusEl.className = "status";
  if (value === "THINKING") statusEl.classList.add("thinking");
  if (value === "SPEAKING") statusEl.classList.add("speaking");
  if (value === "ONLINE" || value === "LISTENING") statusEl.classList.add("online");
}

function meter(name, value, detail = "") {
  return `
    <div class="meter">
      <div class="meter-head"><span>${name}</span><span>${value == null ? "N/A" : value.toFixed(1) + "%"}</span></div>
      <div class="bar"><span style="width:${Math.max(0, Math.min(100, value || 0))}%"></span></div>
      ${detail ? `<div class="processes">${detail}</div>` : ""}
    </div>
  `;
}

async function updateStats() {
  try {
    const stats = await fetch("/api/stats").then(r => r.json());
    meters.innerHTML = [
      meter("CPU", stats.cpu, `${stats.cpuCores} cores ${stats.cpuFreq ? " @ " + stats.cpuFreq + " MHz" : ""}`),
      meter("MEMORY", stats.memory, `${stats.memoryUsedGb} / ${stats.memoryTotalGb} GB`),
      meter("STORAGE", stats.disk, `${stats.diskUsedGb} / ${stats.diskTotalGb} GB`),
      meter("POWER", stats.battery ?? 100, stats.battery == null ? "desktop power" : (stats.plugged ? "charging" : "battery")),
    ].join("");
    processes.innerHTML = stats.processes.map(p => `<div>${p.name.padEnd(20, " ")} ${p.memory.toFixed(1)}%</div>`).join("");
    telemetry.innerHTML = `
      <div>DOWNLINK ${stats.netDownKb} KB/s</div>
      <div>UPLINK ${stats.netUpKb} KB/s</div>
      <div>UPTIME ${Math.floor(stats.uptimeSeconds / 3600)}h ${Math.floor((stats.uptimeSeconds % 3600) / 60)}m</div>
      <div>SESSION ${Math.floor(stats.sessionSeconds / 60)}m ${stats.sessionSeconds % 60}s</div>
    `;
  } catch {
    telemetry.textContent = "telemetry unavailable";
  }
}

function pushHistory(line) {
  history.unshift(line);
  history = history.slice(0, 6);
  historyBox.innerHTML = history.map(x => `<div>${escapeHtml(x)}</div>`).join("");
}

function escapeHtml(text) {
  return text.replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" }[c]));
}

async function ask(text) {
  if (!text.trim()) return;
  heardEl.textContent = `YOU: ${text}`;
  replyEl.textContent = "Working through the request...";
  evidenceCards.innerHTML = "";
  scanPanel.classList.remove("hidden");
  scanStage.textContent = "routing";
  pushHistory(`YOU: ${text}`);
  setStatus("THINKING");
  try {
    const started = await fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, speak: speakToggle.checked }),
    }).then(r => r.json());
    if (started.error) throw new Error(started.error);
    const result = await waitForJob(started.jobId);
    replyEl.textContent = result.visible || result.message || "";
    routeEl.textContent = `route: ${result.route}`;
    evidenceText.textContent = result.evidence || "No evidence attached.";
    renderEvidenceCards(result.sources || []);
    pushHistory(`FRIDAY: ${result.visible || result.message || ""}`);
    if (debugToggle.checked) pushHistory(`DEBUG: ${result.reason || ""}`);
    setStatus(speakToggle.checked ? "SPEAKING" : "ONLINE");
    setTimeout(() => setStatus("ONLINE"), 1200);
  } catch (error) {
    replyEl.textContent = String(error);
    pushHistory(`ERROR: ${error}`);
    setStatus("ONLINE");
  } finally {
    scanPanel.classList.add("hidden");
  }
}

async function waitForJob(jobId) {
  const started = Date.now();
  while (true) {
    const job = await fetch(`/api/job?id=${encodeURIComponent(jobId)}`).then(r => r.json());
    scanStage.textContent = `${job.stage || job.state || "working"} - ${Math.round((Date.now() - started) / 1000)}s`;
    if (job.state === "done") return job.result;
    if (job.state === "error") throw new Error(job.error || "FRIDAY job failed");
    if (job.state === "missing") throw new Error("FRIDAY lost the job state");
    await new Promise(resolve => setTimeout(resolve, 700));
  }
}

function renderEvidenceCards(sources) {
  if (!sources.length) {
    evidenceCards.innerHTML = "";
    return;
  }
  evidenceCards.innerHTML = sources.slice(0, 6).map((url, index) => `
    <div class="source-card">
      <div class="label">SOURCE ${String(index + 1).padStart(2, "0")}</div>
      <a href="${escapeHtml(url)}" target="_blank" rel="noreferrer">${escapeHtml(shortUrl(url))}</a>
    </div>
  `).join("");
}

function shortUrl(url) {
  try {
    const parsed = new URL(url);
    return `${parsed.hostname}${parsed.pathname}`.slice(0, 90);
  } catch {
    return url.slice(0, 90);
  }
}

form.addEventListener("submit", event => {
  event.preventDefault();
  const text = input.value;
  input.value = "";
  ask(text);
});

document.getElementById("evidenceButton").addEventListener("click", () => evidenceDialog.showModal());
document.getElementById("closeEvidence").addEventListener("click", () => evidenceDialog.close());

micButton.addEventListener("click", () => {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    replyEl.textContent = "Browser speech recognition is not available. Type instead.";
    return;
  }
  const recog = new SpeechRecognition();
  recog.lang = "en-US";
  recog.interimResults = false;
  setStatus("LISTENING");
  recog.onresult = event => ask(event.results[0][0].transcript);
  recog.onerror = event => {
    replyEl.textContent = `Mic error: ${event.error}`;
    setStatus("ONLINE");
  };
  recog.onend = () => setStatus("ONLINE");
  recog.start();
});

resize();
drawField();
updateStats();
setInterval(updateStats, 1000);
addEventListener("resize", resize);
