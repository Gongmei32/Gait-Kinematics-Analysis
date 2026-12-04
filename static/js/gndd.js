
/**
 * AEGIS-GAIT // GNDD REFERENCE MODULE
 * Loads verified cohort statistics from Flask.
 * Does not modify live camera or telemetry operations.
 */

"use strict";

const GNDD_API = "/api/reference/gndd";

let gnddChart = null;
let gnddReference = null;

const GNDD_COHORTS = {
    control: "Control",
    hunt: "Huntington's",
    park: "Parkinson's",
    als: "ALS"
};

const GNDD_METRICS = {
    mean_gait_speed_m_s: {
        label: "Mean Gait Speed",
        unit: "m/s"
    },
    left_stride_s: {
        label: "Left Stride Duration",
        unit: "s"
    },
    right_stride_s: {
        label: "Right Stride Duration",
        unit: "s"
    },
    left_swing_s: {
        label: "Left Swing Duration",
        unit: "s"
    },
    right_swing_s: {
        label: "Right Swing Duration",
        unit: "s"
    },
    left_stance_s: {
        label: "Left Stance Duration",
        unit: "s"
    },
    right_stance_s: {
        label: "Right Stance Duration",
        unit: "s"
    }
};

function gnddExtractReference(response) {
    return response.reference ||
        response.data ||
        response.result ||
        response;
}

function gnddFormat(value, decimals = 2) {
    const number = Number(value);

    return Number.isFinite(number)
        ? number.toFixed(decimals)
        : "--";
}

function gnddGetStats(cohort, metric) {
    if (metric === "mean_gait_speed_m_s") {
        return cohort.mean_gait_speed_m_s;
    }

    return cohort.gait_measurements?.[metric];
}

function gnddRenderCohorts(reference) {
    const container = document.getElementById("gndd-cohort-grid");

    if (!container) return;

    container.innerHTML = "";

    Object.entries(reference.groups || {}).forEach(([key, cohort]) => {
        const name = GNDD_COHORTS[key] || key.toUpperCase();
        const speed = cohort.mean_gait_speed_m_s?.mean;

        const card = document.createElement("article");
        card.className = "gndd-cohort-card";

        card.innerHTML = `
            <div class="gndd-card-header">
                <span class="gndd-cohort-name">${name}</span>
                <span class="gndd-indicator"></span>
            </div>

            <div class="gndd-participant-count">
                ${Number(cohort.participant_count) || 0}
            </div>

            <div class="gndd-card-caption">PARTICIPANTS</div>

            <div class="gndd-card-divider"></div>

            <div class="gndd-card-stat">
                <span>Mean gait speed</span>
                <strong>${gnddFormat(speed)} m/s</strong>
            </div>

            <div class="gndd-card-stat">
                <span>Mean age</span>
                <strong>${gnddFormat(cohort.mean_age_years?.mean, 1)} years</strong>
            </div>
        `;

        container.appendChild(card);
    });
}

function gnddRenderChart(reference, metricKey) {
    const canvas = document.getElementById("gndd-comparison-chart");

    if (!canvas || typeof Chart === "undefined") return;

    const metric = GNDD_METRICS[metricKey];

    if (!metric) return;

    const labels = [];
    const means = [];
    const deviations = [];

    Object.entries(reference.groups || {}).forEach(([key, cohort]) => {
        const stats = gnddGetStats(cohort, metricKey);

        if (!stats || !Number.isFinite(Number(stats.mean))) return;

        labels.push(GNDD_COHORTS[key] || key);
        means.push(Number(stats.mean));
        deviations.push(Number(stats.std) || 0);
    });

    if (gnddChart) {
        gnddChart.destroy();
    }

    gnddChart = new Chart(canvas, {
        type: "bar",
        data: {
            labels,
            datasets: [{
                label: `${metric.label} (${metric.unit})`,
                data: means,
                backgroundColor: [
                    "rgba(0, 229, 255, 0.65)",
                    "rgba(255, 190, 80, 0.65)",
                    "rgba(160, 120, 255, 0.65)",
                    "rgba(255, 100, 120, 0.65)"
                ],
                borderColor: [
                    "#00e5ff",
                    "#ffbe50",
                    "#a078ff",
                    "#ff6478"
                ],
                borderWidth: 1,
                borderRadius: 5
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    labels: {
                        color: "#a9bac8"
                    }
                },
                tooltip: {
                    callbacks: {
                        afterLabel(context) {
                            const deviation = deviations[context.dataIndex];
                            return `Standard deviation: ${deviation.toFixed(4)}`;
                        }
                    }
                }
            },
            scales: {
                x: {
                    ticks: { color: "#a9bac8" },
                    grid: { display: false }
                },
                y: {
                    beginAtZero: true,
                    title: {
                        display: true,
                        text: metric.unit,
                        color: "#a9bac8"
                    },
                    ticks: { color: "#a9bac8" },
                    grid: {
                        color: "rgba(150, 180, 200, 0.10)"
                    }
                }
            }
        }
    });
}

function gnddUpdateStatus(message, state = "normal") {
    const status = document.getElementById("gndd-status");

    if (!status) return;

    status.textContent = message;
    status.dataset.state = state;
}

async function loadGNDDReference() {
    gnddUpdateStatus("CONNECTING TO REFERENCE DATABASE...", "loading");

    try {
        const response = await fetch(GNDD_API, {
            method: "GET",
            headers: {
                "Accept": "application/json"
            },
            cache: "no-store"
        });

        const payload = await response.json();

        if (!response.ok || payload.status === "error") {
            throw new Error(payload.message || `HTTP ${response.status}`);
        }

        const reference = gnddExtractReference(payload);

        if (!reference.groups || !Object.keys(reference.groups).length) {
            throw new Error("No cohort summaries were returned.");
        }

        gnddReference = reference;

        gnddRenderCohorts(reference);
        gnddRenderChart(reference, "mean_gait_speed_m_s");

        const count = reference.loaded_subjects ?? "Unknown";

        gnddUpdateStatus(
            `REFERENCE ONLINE // ${count} PARTICIPANTS LOADED`,
            "success"
        );

        console.info("[GNDD] Reference database connected.", reference);

    } catch (error) {
        console.error("[GNDD] Reference loading failed:", error);

        gnddUpdateStatus(
            `REFERENCE ERROR // ${error.message}`,
            "error"
        );
    }
}

function initialiseGNDD() {
    const selector = document.getElementById("gndd-metric-select");

    if (selector) {
        selector.addEventListener("change", () => {
            if (gnddReference) {
                gnddRenderChart(gnddReference, selector.value);
            }
        });
    }

    loadGNDDReference();
}

document.addEventListener("DOMContentLoaded", initialiseGNDD);
