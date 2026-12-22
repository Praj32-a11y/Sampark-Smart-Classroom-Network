const state = {
  experimentId: null,
  pollTimer: null,
  chartInstances: {},
};

const $ = (id) => document.getElementById(id);

async function fetchJSON(url, options = {}) {
  const response = await fetch(url, options);
  let data;
  try {
    data = await response.json();
  } catch (_error) {
    throw new Error("The server returned an unreadable response.");
  }
  if (!response.ok) {
    throw new Error(data.error || `Request failed (${response.status})`);
  }
  return data;
}

function showToast(message, isError = false) {
  const toast = $("toast");
  toast.textContent = message;
  toast.className = `toast show${isError ? " error" : ""}`;
  window.setTimeout(() => {
    toast.className = "toast";
  }, 3500);
}

function formatDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      });
}

function metricValue(value, unit, digits = 1) {
  if (value === null || value === undefined) return "N/A";
  return `${Number(value).toFixed(digits)} ${unit}`;
}

function setBackendStatus(health) {
  const element = $("backendStatus");
  const socketReady =
    health.socket_service && health.socket_service.tcp && health.socket_service.udp;
  element.className = `status-pill ${socketReady ? "online" : "offline"}`;
  element.innerHTML = `<span></span> ${
    socketReady ? "Backend & sockets online" : "Backend online · sockets unavailable"
  }`;
}

async function loadHealth() {
  try {
    setBackendStatus(await fetchJSON("/api/health"));
  } catch (error) {
    const element = $("backendStatus");
    element.className = "status-pill offline";
    element.innerHTML = "<span></span> Backend unavailable";
    showToast(error.message, true);
  }
}

function renderDashboard(summary) {
  $("experimentCount").textContent = summary.experiment_count || 0;
  const latest = summary.latest;
  if (!latest || !latest.result) {
    $("latestStatus").textContent = "Not tested yet";
    $("latestTimestamp").textContent = "Run an experiment to begin";
    $("clientCountSummary").textContent = "—";
    $("dashResponse").textContent = "Not tested yet";
    $("dashThroughput").textContent = "Not tested yet";
    $("dashDelivery").textContent = "Not tested yet";
    $("dashUsers").textContent = "Not tested yet";
    $("dashSuccess").textContent = "Not tested yet";
    return;
  }
  const result = latest.result;
  $("latestStatus").textContent =
    latest.status === "complete" ? "Complete" : latest.status;
  $("latestTimestamp").textContent = formatDate(latest.created_at);
  $("clientCountSummary").textContent = latest.client_count;
  $("dashResponse").textContent = metricValue(
    result.average_response_ms,
    "ms"
  );
  $("dashThroughput").textContent = metricValue(
    result.throughput_per_user_mbps,
    "Mbps",
    3
  );
  $("dashDelivery").textContent = metricValue(
    result.packet_delivery_ratio_percent,
    "%"
  );
  $("dashUsers").textContent =
    result.maximum_simultaneous_users === null
      ? "Not established"
      : String(result.maximum_simultaneous_users);
  $("dashSuccess").textContent = metricValue(
    result.service_success_percent,
    "%"
  );
}

function renderRecent(experiments) {
  const rows = $("recentExperimentRows");
  if (!experiments.length) {
    rows.innerHTML =
      '<tr><td colspan="5" class="empty-state">No experiments have been run yet.</td></tr>';
    return;
  }
  rows.innerHTML = experiments
    .slice(0, 5)
    .map(
      (item) =>
        `<tr><td>${formatDate(item.created_at)}</td><td>${item.protocol}</td><td>${item.client_count}</td><td>${item.traffic_condition}</td><td>${item.status}</td></tr>`
    )
    .join("");
}

function renderHistory(experiments) {
  const rows = $("historyTableRows");
  if (!experiments.length) {
    rows.innerHTML =
      '<tr><td colspan="9" class="empty-state">No experiments have been saved yet.</td></tr>';
    return;
  }
  rows.innerHTML = experiments
    .map((item) => {
      const result = item.result;
      return `<tr>
        <td>${formatDate(item.created_at)}</td>
        <td>${item.protocol}</td>
        <td>${item.client_count}</td>
        <td>${item.traffic_condition}</td>
        <td>${result ? metricValue(result.average_response_ms, "ms") : "—"}</td>
        <td>${result ? metricValue(result.throughput_per_user_mbps, "Mbps", 3) : "—"}</td>
        <td>${result ? metricValue(result.packet_delivery_ratio_percent, "%") : "—"}</td>
        <td>${result ? metricValue(result.service_success_percent, "%") : "—"}</td>
        <td>${item.status}</td>
      </tr>`;
    })
    .join("");
}

function chartEmpty(canvasId, emptyId, show) {
  $(canvasId).style.display = show ? "none" : "block";
  $(emptyId).style.display = show ? "block" : "none";
}

function destroyChart(id) {
  if (state.chartInstances[id]) {
    state.chartInstances[id].destroy();
    delete state.chartInstances[id];
  }
}

function renderLineChart(canvasId, emptyId, experiments, metric, label, unit) {
  destroyChart(canvasId);
  const datasets = experiments
    .filter((item) => item.result && item.result.steps)
    .map((item) => ({
      label: `${item.protocol} #${item.id}`,
      data: item.result.steps
        .filter((step) => step[metric] !== null)
        .map((step) => ({
          x: step.client_count,
          y: step[metric],
        })),
      borderColor: item.protocol === "TCP" ? "#087f94" : "#2268d9",
      backgroundColor: "rgba(21,184,209,.10)",
      tension: 0.25,
      pointRadius: 4,
    }))
    .filter((dataset) => dataset.data.length);

  if (!window.Chart || !datasets.length) {
    chartEmpty(canvasId, emptyId, true);
    return;
  }
  chartEmpty(canvasId, emptyId, false);
  state.chartInstances[canvasId] = new Chart($(canvasId), {
    type: "line",
    data: { datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { position: "bottom" } },
      scales: {
        x: {
          type: "linear",
          title: { display: true, text: "Simulated concurrent users" },
          ticks: { precision: 0 },
        },
        y: {
          beginAtZero: true,
          title: { display: true, text: `${label} (${unit})` },
        },
      },
    },
  });
}

function renderProtocolChart(experiments) {
  const canvasId = "protocolChart";
  const emptyId = "protocolChartEmpty";
  destroyChart(canvasId);
  const protocols = ["TCP", "UDP"];
  const latestByProtocol = {};
  protocols.forEach((protocol) => {
    const match = experiments.find(
      (item) => item.protocol === protocol && item.result
    );
    if (match) latestByProtocol[protocol] = match.result;
  });
  if (!window.Chart || !Object.keys(latestByProtocol).length) {
    chartEmpty(canvasId, emptyId, true);
    return;
  }
  chartEmpty(canvasId, emptyId, false);
  const labels = protocols.filter((protocol) => latestByProtocol[protocol]);
  state.chartInstances[canvasId] = new Chart($(canvasId), {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Average response (ms)",
          data: labels.map(
            (protocol) => latestByProtocol[protocol].average_response_ms
          ),
          backgroundColor: "#15b8d1",
          yAxisID: "y",
        },
        {
          label: "Throughput per user (Mbps)",
          data: labels.map(
            (protocol) => latestByProtocol[protocol].throughput_per_user_mbps
          ),
          backgroundColor: "#2268d9",
          yAxisID: "y1",
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { position: "bottom" } },
      scales: {
        y: {
          beginAtZero: true,
          position: "left",
          title: { display: true, text: "Response time (ms)" },
        },
        y1: {
          beginAtZero: true,
          position: "right",
          grid: { drawOnChartArea: false },
          title: { display: true, text: "Throughput (Mbps)" },
        },
      },
    },
  });
}

function renderCharts(experiments) {
  const complete = experiments.filter(
    (item) => item.status === "complete" && item.result
  );
  renderLineChart(
    "responseChart",
    "responseChartEmpty",
    complete,
    "average_response_ms",
    "Average response",
    "ms"
  );
  renderLineChart(
    "throughputChart",
    "throughputChartEmpty",
    complete,
    "throughput_per_user_mbps",
    "Throughput per user",
    "Mbps"
  );
  renderLineChart(
    "deliveryChart",
    "deliveryChartEmpty",
    complete,
    "packet_delivery_ratio_percent",
    "Packet delivery",
    "%"
  );
  renderLineChart(
    "successChart",
    "successChartEmpty",
    complete,
    "service_success_percent",
    "Service success",
    "%"
  );
  renderProtocolChart(complete);
}

async function loadData() {
  try {
    const [summary, history] = await Promise.all([
      fetchJSON("/api/metrics/summary"),
      fetchJSON("/api/experiments"),
    ]);
    renderDashboard(summary);
    renderRecent(history.experiments);
    renderHistory(history.experiments);
    renderCharts(history.experiments);
  } catch (error) {
    showToast(error.message, true);
  }
}

function renderExperimentResult(result) {
  $("experimentResults").hidden = false;
  $("resultProtocol").textContent = `${result.protocol} · ${result.traffic_condition}`;
  $("resultResponse").textContent = metricValue(
    result.average_response_ms,
    "ms"
  );
  $("resultThroughput").textContent = metricValue(
    result.throughput_per_user_mbps,
    "Mbps",
    3
  );
  $("resultDelivery").textContent = metricValue(
    result.packet_delivery_ratio_percent,
    "%"
  );
  $("resultUsers").textContent =
    result.maximum_simultaneous_users === null
      ? "Not established"
      : String(result.maximum_simultaneous_users);
  $("resultSuccess").textContent = metricValue(
    result.service_success_percent,
    "%"
  );
  $("resultVerification").textContent =
    `Payload bytes: ${result.payload_bytes ?? "N/A"} · ` +
    `Duration: ${metricValue(result.duration_seconds, "s", 3)} · ` +
    `Aggregate throughput: ${metricValue(
      result.aggregate_throughput_mbps,
      "Mbps",
      3
    )}`;
  $("resultNote").textContent = result.note;
}

function setExperimentRunning(running) {
  $("runExperiment").disabled = running;
  $("stopExperiment").disabled = !running;
  $("runExperiment").textContent = running
    ? "Experiment running…"
    : "Run Experiment";
}

function updateExperimentProgress(experiment) {
  $("progressPanel").hidden = false;
  $("progressPercent").textContent = `${experiment.progress || 0}%`;
  $("progressBar").style.width = `${experiment.progress || 0}%`;
  $("experimentStatus").textContent =
    experiment.status === "complete"
      ? "Experiment complete"
      : experiment.status === "failed"
      ? "Experiment failed"
      : experiment.status === "stopped"
      ? "Experiment stopped"
      : "Experiment running";
  if (experiment.status === "complete" && experiment.result) {
    renderExperimentResult(experiment.result);
  }
}

async function pollExperiment() {
  if (!state.experimentId) return;
  try {
    const experiment = await fetchJSON(
      `/api/experiments/${state.experimentId}`
    );
    updateExperimentProgress(experiment);
    if (["complete", "failed", "stopped"].includes(experiment.status)) {
      window.clearInterval(state.pollTimer);
      state.pollTimer = null;
      state.experimentId = null;
      setExperimentRunning(false);
      await loadData();
      if (experiment.status === "complete") {
        showToast("Experiment complete");
      } else if (experiment.status === "failed") {
        showToast(experiment.error || "Experiment failed", true);
      } else {
        showToast("Experiment stopped");
      }
      return;
    }
  } catch (error) {
    window.clearInterval(state.pollTimer);
    state.pollTimer = null;
    state.experimentId = null;
    setExperimentRunning(false);
    showToast(error.message, true);
  }
}

async function startExperiment(event) {
  event.preventDefault();
  const config = {
    client_count: Number($("clientCount").value),
    requests_per_client: Number($("requestsPerClient").value),
    payload_size: Number($("payloadSize").value),
    traffic_condition: $("trafficCondition").value,
    protocol: $("protocol").value,
    packet_drop_percent: Number($("packetDrop").value),
    delay_ms: Number($("delayMs").value),
    rate_limit_per_second: Number($("rateLimit").value),
    max_response_ms: Number($("maxResponse").value),
    min_success_percent: Number($("minSuccess").value),
  };
  setExperimentRunning(true);
  $("progressPanel").hidden = false;
  $("experimentStatus").textContent = "Starting experiment";
  try {
    const response = await fetchJSON("/api/experiments", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(config),
    });
    state.experimentId = response.experiment_id;
    state.pollTimer = window.setInterval(pollExperiment, 1000);
    await pollExperiment();
  } catch (error) {
    setExperimentRunning(false);
    showToast(error.message, true);
  }
}

async function stopExperiment() {
  if (!state.experimentId) return;
  try {
    await fetchJSON(`/api/experiments/${state.experimentId}/stop`, {
      method: "POST",
    });
    $("experimentStatus").textContent = "Stopping experiment";
  } catch (error) {
    showToast(error.message, true);
  }
}

function renderCommunicationResult(containerId, heading, status, details) {
  const container = $(containerId);
  container.replaceChildren();
  const card = document.createElement("div");
  card.className = "communication-result";
  const title = document.createElement("div");
  title.className = "communication-result-heading";
  const strong = document.createElement("strong");
  strong.textContent = heading;
  const statusElement = document.createElement("span");
  statusElement.className = `communication-status ${status}`;
  statusElement.textContent =
    status === "success" ? "Communication successful" : "Communication failed";
  title.append(strong, statusElement);
  card.append(title);

  details.forEach(([label, value]) => {
    const row = document.createElement("div");
    row.className = "communication-detail";
    const key = document.createElement("span");
    key.textContent = label;
    const val = document.createElement("strong");
    val.textContent = value;
    row.append(key, val);
    card.append(row);
  });
  container.append(card);
}

function renderHttpResult(result) {
  renderCommunicationResult(
    "messageLog",
    "HTTP classroom message",
    result.status,
    [
      ["Sent by", result.displayName],
      ["Sent message", result.sentMessage],
      ["Server response", result.serverResponse],
      ["Round-trip response time", metricValue(result.roundTripMs, "ms", 3)],
      [
        "Server processing time",
        metricValue(result.serverProcessingMs, "ms", 3),
      ],
      ["Timestamp", result.timestamp ? formatDate(result.timestamp) : "N/A"],
      ["Request ID", result.requestId || "N/A"],
    ]
  );
}

function renderSocketResult(result) {
  renderCommunicationResult(
    "socketResult",
    `${result.protocol} socket communication`,
    result.status,
    [
      ["Selected protocol", result.protocol],
      ["Sent message", result.sentMessage],
      ["Server response", result.serverResponse],
      ["Round-trip response time", metricValue(result.roundTripMs, "ms", 3)],
      [
        "Socket response time",
        metricValue(result.socketElapsedMs, "ms", 3),
      ],
      [
        "Payload size",
        result.payloadBytes === null
          ? "N/A"
          : `${result.payloadBytes} bytes`,
      ],
      ["Timestamp", result.timestamp ? formatDate(result.timestamp) : "N/A"],
    ]
  );
}

function applyPreset(name) {
  const presets = {
    Normal: {
      clients: 5,
      requests: 10,
      payload: 512,
      traffic: "Normal",
      drop: 0,
      delay: 0,
      rate: 0,
    },
    Medium: {
      clients: 10,
      requests: 20,
      payload: 512,
      traffic: "Medium",
      drop: 3,
      delay: 0,
      rate: 0,
    },
    High: {
      clients: 20,
      requests: 50,
      payload: 1024,
      traffic: "High",
      drop: 8,
      delay: 0,
      rate: 0,
    },
    Limited: {
      clients: 8,
      requests: 20,
      payload: 512,
      traffic: "Limited",
      drop: 5,
      delay: 25,
      rate: 100,
    },
  };
  const preset = presets[name];
  $("clientCount").value = preset.clients;
  $("requestsPerClient").value = preset.requests;
  $("payloadSize").value = String(preset.payload);
  $("trafficCondition").value = preset.traffic;
  $("packetDrop").value = preset.drop;
  $("delayMs").value = preset.delay;
  $("rateLimit").value = preset.rate;
  showToast(`${name} traffic preset selected`);
}

async function sendMessage(event) {
  event.preventDefault();
  const displayName = $("displayName").value.trim();
  const message = $("classroomMessage").value.trim();
  if (!displayName || !message) {
    showToast("Enter both a display name and message.", true);
    return;
  }
  const started = performance.now();
  try {
    const response = await fetchJSON("/api/message", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ display_name: displayName, message }),
    });
    renderHttpResult({
      status: "success",
      displayName: response.display_name,
      sentMessage: response.message,
      serverResponse: response.response,
      roundTripMs: performance.now() - started,
      serverProcessingMs: response.server_processing_ms,
      timestamp: response.timestamp,
      requestId: response.request_id,
    });
    $("classroomMessage").value = "";
  } catch (error) {
    renderHttpResult({
      status: "failed",
      displayName,
      sentMessage: message,
      serverResponse: error.message,
      roundTripMs: performance.now() - started,
      serverProcessingMs: null,
      timestamp: null,
      requestId: null,
    });
    showToast(error.message, true);
  }
}

async function testSocket(event) {
  event.preventDefault();
  const protocol = $("socketProtocol").value;
  const message = $("socketMessage").value.trim();
  if (!message) {
    showToast("Enter a socket test message.", true);
    return;
  }
  const started = performance.now();
  try {
    const response = await fetchJSON("/api/socket-test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ protocol, message }),
    });
    renderSocketResult({
      status: "success",
      protocol: response.protocol,
      sentMessage: response.sent_message,
      serverResponse: response.response,
      roundTripMs: performance.now() - started,
      socketElapsedMs: response.elapsed_ms,
      payloadBytes: response.payload_bytes,
      timestamp: response.timestamp,
    });
  } catch (error) {
    renderSocketResult({
      status: "failed",
      protocol,
      sentMessage: message,
      serverResponse: error.message,
      roundTripMs: performance.now() - started,
      socketElapsedMs: null,
      payloadBytes: null,
      timestamp: null,
    });
    showToast(error.message, true);
  }
}

function bindNavigation() {
  document.querySelectorAll("[data-scroll]").forEach((element) => {
    element.addEventListener("click", () => {
      document.querySelector(element.dataset.scroll)?.scrollIntoView({
        behavior: "smooth",
      });
    });
  });
  $("navToggle").addEventListener("click", () => {
    const open = $("mainNav").classList.toggle("open");
    $("navToggle").setAttribute("aria-expanded", String(open));
  });
  document.querySelectorAll("#mainNav a").forEach((link) =>
    link.addEventListener("click", () =>
      $("mainNav").classList.remove("open")
    )
  );
}

document.addEventListener("DOMContentLoaded", () => {
  bindNavigation();
  $("messageForm").addEventListener("submit", sendMessage);
  $("socketTestForm").addEventListener("submit", testSocket);
  $("experimentForm").addEventListener("submit", startExperiment);
  $("stopExperiment").addEventListener("click", stopExperiment);
  document.querySelectorAll(".preset").forEach((button) =>
    button.addEventListener("click", () => applyPreset(button.dataset.preset))
  );
  loadHealth();
  loadData();
});
