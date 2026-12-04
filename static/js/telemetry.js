
"use strict";

// =========================================================
// AEGIS-GAIT | LIVE TELEMETRY
// =========================================================

let isRecording = false;

const maxPoints = 40;
let telemetryRequestActive = false;

// =========================================================
// 1. LIVE KNEE FLEXION CHART
// =========================================================

const liveCanvas = document.getElementById("liveChart");

let liveChart = null;

if (liveCanvas && typeof Chart !== "undefined") {
    liveChart = new Chart(liveCanvas.getContext("2d"), {
        type: "line",

        data: {
            labels: Array(maxPoints).fill(""),

            datasets: [
                {
                    label: "Left Knee (°)",
                    data: Array(maxPoints).fill(null),
                    borderColor: "#00d9f5",
                    borderWidth: 2,
                    tension: 0.3,
                    pointRadius: 0
                },
                {
                    label: "Right Knee (°)",
                    data: Array(maxPoints).fill(null),
                    borderColor: "#ffbf5e",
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

            interaction: {
                intersect: false,
                mode: "index"
            },

            scales: {
                y: {
                    min: 80,
                    max: 185,
                    grid: {
                        color: "rgba(255,255,255,0.06)"
                    },
                    ticks: {
                        color: "#91a2b8"
                    }
                },

                x: {
                    grid: {
                        display: false
                    },
                    ticks: {
                        display: false
                    }
                }
            },

            plugins: {
                legend: {
                    labels: {
                        color: "#91a2b8",
                        font: {
                            family: "JetBrains Mono"
                        }
                    }
                }
            }
        }
    });
}

// =========================================================
// 2. SESSION RECORDING
// =========================================================

async function toggleSession() {

    const patientInput = document.getElementById("patient-input");
    const recBtn = document.getElementById("btn-record");
    const recBadge = document.getElementById("rec-status");

    if (!recBtn || !recBadge) {
        console.error("[AEGIS-GAIT] Recording controls not found.");
        return;
    }

    const patient = patientInput?.value.trim() || "Subject_01";

    recBtn.disabled = true;

    try {

        if (!isRecording) {

            const response = await fetch("/api/session/start", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    patient_name: patient
                })
            });

            if (!response.ok) {
                throw new Error("Unable to start recording.");
            }

            isRecording = true;

            recBtn.innerText = "STOP RECORDING & LOG";
            recBtn.classList.add("btn-stop");

            recBadge.innerText = "LOGGING TELEMETRY";
            recBadge.style.color = "#ff5577";

        } else {

            const response = await fetch("/api/session/stop", {
                method: "POST"
            });

            if (!response.ok) {
                throw new Error("Unable to stop recording.");
            }

            const data = await response.json();

            isRecording = false;

            recBtn.innerText = "START RECORDING";
            recBtn.classList.remove("btn-stop");

            recBadge.innerText = data.csv_file
                ? `LOGGED: ${data.csv_file}`
                : "SESSION COMPLETE";

            recBadge.style.color = "#00d9f5";
            // Refresh the dossier using the newly saved session.
if (typeof loadLatestSession === "function") {
    await loadLatestSession();
}
        }

    } catch (error) {

        console.error("[AEGIS-GAIT] Recording error:", error);
        alert(error.message);

    } finally {

        recBtn.disabled = false;
    }
}

// =========================================================
// 3. RESET LIVE TELEMETRY
// =========================================================

async function resetAllTelemetry() {

    const confirmed = confirm(
        "Reset all live gait measurements and current session data?"
    );

    if (!confirmed) return;

    const resetBtn = document.getElementById("btn-reset");

    try {

        if (resetBtn) {
            resetBtn.disabled = true;
            resetBtn.innerText = "RESETTING...";
        }

        const response = await fetch("/api/reset", {
            method: "POST"
        });

        if (!response.ok) {
            throw new Error("Reset request failed.");
        }

        isRecording = false;

        // Recording controls
        const recBtn = document.getElementById("btn-record");
        const recBadge = document.getElementById("rec-status");

        if (recBtn) {
            recBtn.innerText = "START RECORDING";
            recBtn.classList.remove("btn-stop");
            recBtn.disabled = false;
        }

        if (recBadge) {
            recBadge.innerText = "STANDBY";
            recBadge.style.color = "#00d9f5";
        }

        // Metric displays
        const setText = (id, value) => {
            const element = document.getElementById(id);
            if (element) element.innerText = value;
        };

        setText("si-val", "0.0%");
        setText("steps-val", "0");
        setText("l-rom", "0.0°");
        setText("r-rom", "0.0°");
        setText("l-phase", "L: STANCE");
        setText("r-phase", "R: STANCE");

        const cadence = document.getElementById("cadence-val");

        if (cadence) {
            cadence.innerHTML = '0.0 <span class="unit">SPM</span>';
        }

        const siStatus = document.getElementById("si-status");

        if (siStatus) {
            siStatus.innerText = "NOMINAL";
            siStatus.style.color = "#00d9f5";
        }

        // Chart reset
        if (liveChart) {

            liveChart.data.datasets.forEach(dataset => {
                dataset.data = Array(maxPoints).fill(null);
            });

            liveChart.update("none");
        }

        // Subject reset
        const patientInput = document.getElementById("patient-input");

        if (patientInput) {
            patientInput.value = "Subject_01";
        }

        console.log("[AEGIS-GAIT] Live telemetry reset.");

    } catch (error) {

        console.error("[AEGIS-GAIT] Reset error:", error);
        alert("Unable to reset telemetry. Check the Flask server.");

    } finally {

        if (resetBtn) {
            resetBtn.disabled = false;
            resetBtn.innerText = "RESET ALL";
        }
    }
}

// =========================================================
// 4. TELEMETRY SYNC
// Polling interval: 100 ms (10 Hz)
// =========================================================

async function syncTelemetry() {

    if (telemetryRequestActive) return;

    telemetryRequestActive = true;

    try {

        const response = await fetch("/api/telemetry", {
            cache: "no-store"
        });

        if (!response.ok) {
            throw new Error(`Telemetry HTTP ${response.status}`);
        }

        const data = await response.json();

        const setText = (id, value) => {
            const element = document.getElementById(id);
            if (element) element.innerText = value;
        };

        setText("si-val", `${data.knee_si}%`);

        const cadence = document.getElementById("cadence-val");

        if (cadence) {
            cadence.innerHTML =
                `${data.cadence_spm} <span class="unit">SPM</span>`;
        }

        setText("steps-val", data.step_count);
        setText("l-rom", `${data.l_peak_rom}°`);
        setText("r-rom", `${data.r_peak_rom}°`);

        setText("l-phase", `L: ${data.l_state}`);
        setText("r-phase", `R: ${data.r_state}`);

        // Symmetry status
        const siElement = document.getElementById("si-status");

        if (siElement) {

            if (data.knee_si <= 8.0) {

                siElement.innerText = "NOMINAL";
                siElement.style.color = "#39d99a";

            } else if (data.knee_si <= 15.0) {

                siElement.innerText = "DRIFT DETECTED";
                siElement.style.color = "#ffbf5e";

            } else {

                siElement.innerText = "ASYMMETRIC BIAS";
                siElement.style.color = "#ff5577";
            }
        }

        // Knee waveform
        if (data.legs_visible && liveChart) {

            const left = liveChart.data.datasets[0].data;
            const right = liveChart.data.datasets[1].data;

            left.push(data.l_knee_angle);
            left.shift();

            right.push(data.r_knee_angle);
            right.shift();

            liveChart.update("none");
        }

    } catch (error) {

        console.error("[AEGIS-GAIT] Telemetry sync error:", error);

    } finally {

        telemetryRequestActive = false;
    }
}

// =========================================================
// 5. CAMERA SCANNING
// =========================================================

async function scanCameras() {

    const select = document.getElementById("camera-select");
    const status = document.getElementById("camera-status");
    const scanButton = document.getElementById("btn-scan-camera");

    if (!select || !status) {
        console.warn("[AEGIS-GAIT] Camera selection controls missing.");
        return;
    }

    status.innerText = "SCANNING DEVICES...";

    if (scanButton) scanButton.disabled = true;

    try {

        const response = await fetch("/api/cameras", {
            cache: "no-store"
        });

        if (!response.ok) {
            throw new Error("Camera scan failed.");
        }

        const data = await response.json();

        select.innerHTML =
            '<option value="">Select camera...</option>';

        (data.cameras || []).forEach(device => {

            const option = document.createElement("option");

            option.value = device.index;
            option.textContent = device.name;

            select.appendChild(option);
        });

        status.innerText = data.cameras?.length
            ? `${data.cameras.length} CAMERA(S) FOUND`
            : "NO CAMERAS FOUND";

    } catch (error) {

        console.error("[AEGIS-GAIT] Camera scan:", error);
        status.innerText = "SCAN FAILED";

    } finally {

        if (scanButton) scanButton.disabled = false;
    }
}

// =========================================================
// 6. CONNECT SELECTED CAMERA
// =========================================================

async function connectCamera() {

    const select = document.getElementById("camera-select");
    const status = document.getElementById("camera-status");
    const connectButton = document.getElementById("btn-connect-camera");

    if (!select || !status) return;

    const index = select.value;

    if (index === "") {
        alert("Please select a camera first.");
        return;
    }

    status.innerText = "CONNECTING...";

    if (connectButton) connectButton.disabled = true;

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
            throw new Error(result.error || "Camera connection failed.");
        }

        status.innerText =
            `CAMERA ${result.camera_index ?? index} CONNECTED`;

        // Refresh MJPEG feed
        const video = document.getElementById("video-feed");

        if (video) {
            video.src = `/video_feed?t=${Date.now()}`;
        } else {
            console.warn("[AEGIS-GAIT] video-feed element not found.");
        }

        console.log("[AEGIS-GAIT] Camera connected:", result);

    } catch (error) {

        console.error("[AEGIS-GAIT] Camera connection:", error);

        status.innerText = "CONNECTION FAILED";

        alert(error.message);

    } finally {

        if (connectButton) connectButton.disabled = false;
    }
}

// =========================================================
// 7. INITIALISE DASHBOARD
// =========================================================

document.addEventListener("DOMContentLoaded", () => {

    console.log("[AEGIS-GAIT] Dashboard initialising...");

    // Scan cameras once
    scanCameras();

    // Start telemetry polling
    syncTelemetry();

    window.setInterval(syncTelemetry, 100);

});
