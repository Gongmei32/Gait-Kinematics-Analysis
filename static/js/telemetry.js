let isRecording = false;

// 1. Live Knee Flexion Waveform Chart
const ctx = document.getElementById('liveChart').getContext('2d');
const maxPoints = 40;
const liveChart = new Chart(ctx, {
  type: 'line',
  data: {
    labels: Array(maxPoints).fill(''),
    datasets: [
      {
        label: 'Left Knee (°)',
        data: Array(maxPoints).fill(180),
        borderColor: '#00e5ff',
        borderWidth: 2,
        tension: 0.3,
        pointRadius: 0
      },
      {
        label: 'Right Knee (°)',
        data: Array(maxPoints).fill(180),
        borderColor: '#ffb300',
        borderWidth: 2,
        tension: 0.3,
        pointRadius: 0
      }
    ]
  },
  options: {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    scales: {
      y: { min: 80, max: 185, grid: { color: 'rgba(255,255,255,0.06)' }, ticks: { color: '#64748b' } },
      x: { grid: { display: false } }
    },
    plugins: {
      legend: { labels: { color: '#94a3b8', font: { family: 'JetBrains Mono' } } }
    }
  }
});

// 2. Start / Stop Session Recording
async function toggleSession() {
  const patient = document.getElementById('patient-input').value.trim() || 'Subject_01';
  const recBtn = document.getElementById('btn-record');
  const recBadge = document.getElementById('rec-status');

  if (!isRecording) {
    const res = await fetch('/api/session/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ patient_name: patient })
    });
    if (res.ok) {
      isRecording = true;
      recBtn.innerText = 'STOP RECORDING & LOG';
      recBtn.classList.add('btn-stop');
      recBadge.innerText = 'LOGGING TELEMETRY';
      recBadge.style.color = '#ff3366';
    }
  } else {
    const res = await fetch('/api/session/stop', { method: 'POST' });
    if (res.ok) {
      const data = await res.json();
      isRecording = false;
      recBtn.innerText = 'START RECORDING';
      recBtn.classList.remove('btn-stop');
      recBadge.innerText = data.csv_file ? `LOGGED: ${data.csv_file}` : 'SESSION COMPLETE';
      recBadge.style.color = '#00e5ff';
    }
  }
}

// 3. Reset all live telemetry and chart values
async function resetAllTelemetry() {
    const confirmed = confirm(
        "Reset all live gait measurements and current session data?"
    );

    if (!confirmed) return;

    const resetBtn = document.getElementById("btn-reset");

    try {
        resetBtn.disabled = true;
        resetBtn.innerText = "RESETTING...";

        const response = await fetch("/api/reset", {
            method: "POST"
        });

        if (!response.ok) {
            throw new Error("Reset request failed");
        }

        isRecording = false;

        // Reset recording controls
        const recBtn = document.getElementById("btn-record");
        const recBadge = document.getElementById("rec-status");

        recBtn.innerText = "START RECORDING";
        recBtn.classList.remove("btn-stop");

        recBadge.innerText = "STANDBY";
        recBadge.style.color = "#00e5ff";

        // Reset live metric displays
        document.getElementById("si-val").innerText = "0.0%";
        document.getElementById("cadence-val").innerHTML =
            '0.0 <span class="unit">SPM</span>';

        document.getElementById("steps-val").innerText = "0";
        document.getElementById("l-rom").innerText = "0.0°";
        document.getElementById("r-rom").innerText = "0.0°";

        document.getElementById("l-phase").innerText = "L: STANCE";
        document.getElementById("r-phase").innerText = "R: STANCE";

        const siStatus = document.getElementById("si-status");
        siStatus.innerText = "NOMINAL";
        siStatus.style.color = "#00e5ff";

        // Reset live chart
        liveChart.data.datasets.forEach(dataset => {
            dataset.data = Array(maxPoints).fill(null);
        });

        liveChart.update("none");

        // Reset subject identifier
        document.getElementById("patient-input").value = "Subject_01";

        console.log("[AEGIS-GAIT] All live telemetry reset.");

    } catch (error) {
        console.error("[AEGIS-GAIT] Reset error:", error);
        alert("Unable to reset telemetry. Check the Flask server.");
    } finally {
        resetBtn.disabled = false;
        resetBtn.innerText = "RESET ALL";
    }
}

// 3. Telemetry Sync Loop (30 Hz)
setInterval(async () => {
  try {
    const res = await fetch('/api/telemetry');
    const data = await res.json();

    document.getElementById('si-val').innerText = `${data.knee_si}%`;
    document.getElementById('cadence-val').innerHTML = `${data.cadence_spm} <span class="unit">SPM</span>`;
    document.getElementById('steps-val').innerText = data.step_count;
    document.getElementById('l-rom').innerText = `${data.l_peak_rom}°`;
    document.getElementById('r-rom').innerText = `${data.r_peak_rom}°`;
    document.getElementById('l-phase').innerText = `L: ${data.l_state}`;
    document.getElementById('r-phase').innerText = `R: ${data.r_state}`;

    const siEl = document.getElementById('si-status');
    if (data.knee_si <= 8.0) {
      siEl.innerText = "NOMINAL"; siEl.style.color = "#00e5ff";
    } else if (data.knee_si <= 15.0) {
      siEl.innerText = "DRIFT DETECTED"; siEl.style.color = "#ffb300";
    } else {
      siEl.innerText = "ASYMMETRIC BIAS"; siEl.style.color = "#ff3366";
    }

    if (data.legs_visible) {
      liveChart.data.datasets[0].data.push(data.l_knee_angle);
      liveChart.data.datasets[0].data.shift();
      liveChart.data.datasets[1].data.push(data.r_knee_angle);
      liveChart.data.datasets[1].data.shift();
      liveChart.update();
    }
  } catch (err) {
    console.error("Telemetry sync error:", err);
  }
}, 33);
async function scanCameras() {
    const select = document.getElementById("camera-select");
    const status = document.getElementById("camera-status");

    status.innerText = "SCANNING...";

    try {
        const response = await fetch("/api/cameras");
        const data = await response.json();

        select.innerHTML = '<option value="">Select camera...</option>';

        data.cameras.forEach(camera => {
            const option = document.createElement("option");
            option.value = camera.index;
            option.textContent = camera.name;
            select.appendChild(option);
        });

        status.innerText = data.cameras.length
            ? "CAMERAS FOUND"
            : "NO CAMERAS FOUND";

    } catch (error) {
        status.innerText = "SCAN FAILED";
        console.error(error);
    }
}

async function connectCamera() {
    const index = document.getElementById("camera-select").value;
    const status = document.getElementById("camera-status");

    if (index === "") {
        alert("Select a camera first.");
        return;
    }

    status.innerText = "CONNECTING...";

    try {
        const response = await fetch("/api/camera/select", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                index: Number(index)
            })
        });

        const result = await response.json();

        if (!response.ok) {
            throw new Error(result.error || "Camera connection failed");
        }

        status.innerText = "CAMERA CONNECTED";

        // Refresh the video feed.
        document.getElementById("video-feed").src =
            "/video_feed?t=" + Date.now();

    } catch (error) {
        status.innerText = "CONNECTION FAILED";
        alert(error.message);
    }
}

window.addEventListener("DOMContentLoaded", scanCameras);

// =========================================================
// AEGIS-GAIT CAMERA SELECTION
// =========================================================

async function scanCameras() {
    const select = document.getElementById("camera-select");
    const status = document.getElementById("camera-status");
    const scanButton = document.getElementById("btn-scan-camera");

    status.textContent = "SCANNING DEVICES...";
    scanButton.disabled = true;

    try {
        const response = await fetch("/api/cameras");

        if (!response.ok) {
            throw new Error("Camera scan failed");
        }

        const data = await response.json();

        select.innerHTML = '<option value="">Select camera...</option>';

        data.cameras.forEach(device => {
            const option = document.createElement("option");

            option.value = device.index;
            option.textContent = device.name;

            select.appendChild(option);
        });

        status.textContent = data.cameras.length
            ? `${data.cameras.length} CAMERA(S) FOUND`
            : "NO CAMERAS FOUND";

    } catch (error) {
        console.error("[CAMERA SCAN]", error);
        status.textContent = "SCAN FAILED";
    } finally {
        scanButton.disabled = false;
    }
}


// =========================================================
// CONNECT SELECTED CAMERA
// =========================================================

async function connectCamera() {
    const select = document.getElementById("camera-select");
    const status = document.getElementById("camera-status");
    const connectButton = document.getElementById("btn-connect-camera");

    if (select.value === "") {
        alert("Please select a camera device first.");
        return;
    }

    status.textContent = "CONNECTING...";
    connectButton.disabled = true;

    try {
        const response = await fetch("/api/camera/select", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                index: Number(select.value)
            })
        });

        const result = await response.json();

        if (!response.ok) {
            throw new Error(result.error || "Connection failed");
        }

        status.textContent =
            `CAMERA ${result.camera_index} CONNECTED`;

        // Refresh the MJPEG feed.
        const video = document.getElementById("video-feed");
        video.src = "/video_feed?t=" + Date.now();

        console.log("[AEGIS-GAIT] Camera connected:", result);

    } catch (error) {
        console.error("[CAMERA CONNECTION]", error);
        status.textContent = "CONNECTION FAILED";
        alert(error.message);

    } finally {
        connectButton.disabled = false;
    }
}


// Automatically scan devices when the dashboard loads.
document.addEventListener("DOMContentLoaded", () => {
    scanCameras();
});
