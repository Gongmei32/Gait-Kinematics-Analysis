
"use strict";

// =============================================================
// AEGIS-GAIT — KINEMATIC DOSSIER
// =============================================================

let flexionChart = null;
let siChart = null;
let cadenceChart = null;

const REPORT_COLOURS = {
    cyan: "#00e5ff",
    amber: "#ffbf5e",
    red: "#ff5577",
    muted: "#94a3b8"
};

// =============================================================
// GENERAL UTILITIES
// =============================================================

function finiteValues(values) {
    return values
        .filter(value =>
            value !== null &&
            value !== undefined &&
            value !== ""
        )
        .map(Number)
        .filter(Number.isFinite);
}

function mean(values) {
    const valid = finiteValues(values);

    if (!valid.length) return null;

    return valid.reduce((sum, value) => sum + value, 0)
        / valid.length;
}

function maxOrNull(values) {
    const valid = finiteValues(values);

    return valid.length ? Math.max(...valid) : null;
}

function formatMetric(value, digits = 1, suffix = "") {
    return value === null || !Number.isFinite(value)
        ? "NOT RECORDED"
        : `${value.toFixed(digits)}${suffix}`;
}

function setText(id, value) {
    const element = document.getElementById(id);

    if (element) {
        element.textContent = value;
    }
}

function numericOrNull(value) {
    if (
        value === null ||
        value === undefined ||
        value === ""
    ) {
        return null;
    }

    const number = Number(value);

    return Number.isFinite(number) ? number : null;
}

// =============================================================
// MEASUREMENT QUALITY ASSESSMENT
// =============================================================

function calculateMeasurementQuality(records, meanVisibility) {

    if (
        !records.length ||
        meanVisibility === null ||
        !Number.isFinite(meanVisibility)
    ) {
        return {
            score: null,
            visibility: null,
            bilateral: null,
            completeness: null,
            status: "NOT ASSESSABLE"
        };
    }

    const validNumber = value =>
        value !== null &&
        value !== undefined &&
        value !== "" &&
        Number.isFinite(Number(value));

    // ---------------------------------------------------------
    // 1. MediaPipe landmark visibility
    // ---------------------------------------------------------

    const visibility = Math.max(
        0,
        Math.min(100, meanVisibility * 100)
    );

    // ---------------------------------------------------------
    // 2. Bilateral knee-angle coverage
    // ---------------------------------------------------------

    const bilateralSamples = records.filter(record =>
        validNumber(record.L_Knee_Angle) &&
        validNumber(record.R_Knee_Angle)
    ).length;

    const bilateral =
        (bilateralSamples / records.length) * 100;

    // ---------------------------------------------------------
    // 3. Essential measurement completeness
    // ---------------------------------------------------------

    const requiredFields = [
        "Time_Sec",
        "Steps",
        "Cadence_SPM",
        "Knee_SI_Pct"
    ];

    let availableFields = 0;

    const expectedFields =
        records.length * requiredFields.length;

    records.forEach(record => {
        requiredFields.forEach(field => {
            if (validNumber(record[field])) {
                availableFields++;
            }
        });
    });

    const completeness = expectedFields
        ? (availableFields / expectedFields) * 100
        : 0;

    // ---------------------------------------------------------
    // 4. Provisional engineering data-quality index
    // ---------------------------------------------------------

    const score =
        (visibility * 0.50) +
        (bilateral * 0.30) +
        (completeness * 0.20);

    let status = "LIMITED";

    if (score >= 85) {
        status = "HIGH";
    } else if (score >= 70) {
        status = "MODERATE";
    }

    return {
        score: Number(score.toFixed(1)),
        visibility: Number(visibility.toFixed(1)),
        bilateral: Number(bilateral.toFixed(1)),
        completeness: Number(completeness.toFixed(1)),
        status
    };
}

// =============================================================
// RENDER MEASUREMENT QUALITY PANEL
// =============================================================

function renderMeasurementQuality(quality) {

    const set = (id, value) => {
        const element = document.getElementById(id);

        if (element) {
            element.textContent = value;
        }
    };

    if (!quality || quality.score === null) {

        set("quality-score", "--");
        set("quality-status", "NOT ASSESSABLE");
        set("quality-visibility", "--");
        set("quality-bilateral", "--");
        set("quality-completeness", "--");

        set(
            "quality-interpretation",
            "Measurement quality cannot be assessed because valid pose visibility data is unavailable."
        );

        return;
    }

    set("quality-score", quality.score.toFixed(1));
    set("quality-status", quality.status);

    set(
        "quality-visibility",
        quality.visibility.toFixed(1) + "%"
    );

    set(
        "quality-bilateral",
        quality.bilateral.toFixed(1) + "%"
    );

    set(
        "quality-completeness",
        quality.completeness.toFixed(1) + "%"
    );

    let interpretation;

    if (quality.status === "HIGH") {

        interpretation =
            "The recorded session demonstrates comparatively strong data completeness, pose visibility and bilateral knee-angle coverage. This does not establish clinical accuracy.";

    } else if (quality.status === "MODERATE") {

        interpretation =
            "The session contains usable measurements, but some data-quality limitations may affect interpretation. Review the component scores before using the measurements.";

    } else {

        interpretation =
            "The session has substantial data-quality limitations. Interpret its measurements cautiously and consider repeating the recording.";
    }

    set("quality-interpretation", interpretation);
}

// =============================================================
// HISTORICAL SESSION MANAGEMENT
// =============================================================

async function populateSessionDropdown() {

    try {

        const response = await fetch("/api/sessions/list", {
            cache: "no-store"
        });

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }

        const data = await response.json();

        const select =
            document.getElementById("session-select");

        if (!select) return;

        select.replaceChildren();

        const placeholder =
            document.createElement("option");

        placeholder.value = "";
        placeholder.textContent = "-- SELECT PREVIOUS LOG --";

        select.appendChild(placeholder);

        (data.sessions || []).forEach(filename => {

            const option =
                document.createElement("option");

            option.value = filename;
            option.textContent = filename;

            select.appendChild(option);
        });

    } catch (error) {

        console.error(
            "[AEGIS-GAIT] Failed to fetch session list:",
            error
        );
    }
}

// =============================================================
// LOAD SELECTED SESSION
// =============================================================

async function loadSelectedSession(filename) {

    if (!filename) return;

    try {

        const response = await fetch(
            `/api/sessions/load/${encodeURIComponent(filename)}`,
            { cache: "no-store" }
        );

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }

        const result = await response.json();

        processAndDisplaySession(result);

    } catch (error) {

        console.error(
            `[AEGIS-GAIT] Failed to load ${filename}:`,
            error
        );
    }
}

window.loadSelectedSession = loadSelectedSession;

// =============================================================
// LOAD LATEST SESSION
// =============================================================

async function loadLatestSession() {

    await populateSessionDropdown();

    try {

        const response = await fetch(
            "/api/session/latest",
            { cache: "no-store" }
        );

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }

        const result = await response.json();

        if (!result.records || result.records.length === 0) {

            const select =
                document.getElementById("session-select");

            if (select && select.options.length > 1) {

                select.selectedIndex = 1;

                await loadSelectedSession(select.value);

                return;
            }
        }

        processAndDisplaySession(result);

        // Synchronise dropdown with displayed session.
        if (result.filename) {

            const select =
                document.getElementById("session-select");

            if (select) {
                select.value = result.filename;
            }
        }

    } catch (error) {

        console.error(
            "[AEGIS-GAIT] Dossier render failure:",
            error
        );
    }
}

// =============================================================
// PROCESS AND DISPLAY SESSION
// =============================================================

function processAndDisplaySession(result) {

    const records = Array.isArray(result.records)
        ? result.records
        : [];

    const patient = String(
        result.patient_name || "Subject_01"
    );

    setText(
        "dossier-patient-tag",
        `SUBJECT DOSSIER: ${patient.toUpperCase()}`
    );

    // ---------------------------------------------------------
    // EMPTY SESSION HANDLING
    // ---------------------------------------------------------

    if (!records.length) {

        setText(
            "dossier-meta-tag",
            "STATUS: NO SESSION RECORDS AVAILABLE"
        );

        setText("diag-badge", "INSUFFICIENT DATA");

        setText(
            "diag-impression",
            "No session measurements are available for interpretation."
        );

        const list =
            document.getElementById("findings-list");

        if (list) {

            list.replaceChildren();

            const item =
                document.createElement("li");

            item.textContent =
                "No valid pose telemetry records were found in this session.";

            list.appendChild(item);
        }

        [
            "sum-dur",
            "sum-steps",
            "sum-cad",
            "sum-si",
            "sum-lrom",
            "sum-rrom",
            "sum-visibility",
            "sum-samples",
            "sum-accuracy",
            "sum-validation"
        ].forEach(id => {

            setText(
                id,
                id === "sum-validation"
                    ? "NOT CLINICALLY VALIDATED"
                    : "NOT RECORDED"
            );
        });

        renderMeasurementQuality(null);

        // Clear charts when no session data exists.
        renderDossierCharts([], [], [], [], []);

        return;
    }

    // ---------------------------------------------------------
    // PRIMARY SESSION METRICS
    // ---------------------------------------------------------

    const times = finiteValues(
        records.map(record => record.Time_Sec)
    );

    const duration = times.length
        ? Math.max(...times)
        : null;

    const totalSteps = maxOrNull(
        records.map(record => record.Steps)
    );

    const meanCadence = mean(
        records
            .map(record => record.Cadence_SPM)
            .filter(value => {
                const number = numericOrNull(value);
                return number !== null && number > 0;
            })
    );

    const meanSi = mean(
        records.map(record => record.Knee_SI_Pct)
    );

    const maxLeftRom = maxOrNull(
        records.map(record => record.L_Peak_ROM)
    );

    const maxRightRom = maxOrNull(
        records.map(record => record.R_Peak_ROM)
    );

    // ---------------------------------------------------------
    // POSE VISIBILITY
    // ---------------------------------------------------------

    const visibilityValues = finiteValues(
        records.map(record => record.Pose_Visibility)
    );

    const meanVisibility = mean(visibilityValues);

    // ---------------------------------------------------------
    // MEASUREMENT QUALITY CALCULATION
    // ---------------------------------------------------------

    const quality = calculateMeasurementQuality(
        records,
        meanVisibility
    );

    // ---------------------------------------------------------
    // DOSSIER METADATA
    // ---------------------------------------------------------

    const filenameText = result.filename
        ? ` (${result.filename})`
        : "";

    setText(
        "dossier-meta-tag",
        `STATUS: ${records.length} RECORDED POSE SAMPLES${filenameText}`
    );

    // ---------------------------------------------------------
    // CLINICAL ASSESSMENT SUMMARY
    // ---------------------------------------------------------

    setText(
        "sum-dur",
        formatMetric(duration, 1, " s")
    );

    setText(
        "sum-steps",
        totalSteps === null
            ? "NOT RECORDED"
            : String(Math.round(totalSteps))
    );

    setText(
        "sum-cad",
        formatMetric(meanCadence, 1, " SPM")
    );

    setText(
        "sum-si",
        formatMetric(meanSi, 1, "%")
    );

    setText(
        "sum-lrom",
        formatMetric(maxLeftRom, 1, "°")
    );

    setText(
        "sum-rrom",
        formatMetric(maxRightRom, 1, "°")
    );

    setText(
        "sum-visibility",
        meanVisibility === null
            ? "NOT RECORDED"
            : `${(meanVisibility * 100).toFixed(1)}%`
    );

    setText("sum-samples", String(records.length));

    // Accuracy is not established by landmark visibility.
    setText("sum-accuracy", "NOT ESTABLISHED");

    setText(
        "sum-validation",
        "NOT CLINICALLY VALIDATED"
    );

    // ---------------------------------------------------------
    // RENDER MEASUREMENT QUALITY
    // ---------------------------------------------------------

    renderMeasurementQuality(quality);

    // ---------------------------------------------------------
    // STRUCTURED GAIT REPORT
    // ---------------------------------------------------------

    evaluateGaitReport({
        records,
        duration,
        totalSteps,
        meanCadence,
        meanSi,
        maxLeftRom,
        maxRightRom,
        meanVisibility,
        visibilitySamples: visibilityValues.length
    });

    // ---------------------------------------------------------
    // CHART DATA
    // ---------------------------------------------------------

    const labels = records.map(record => {

        const value = numericOrNull(record.Time_Sec);

        return value === null
            ? ""
            : `${value.toFixed(1)}s`;
    });

    const leftKnee = records.map(record =>
        numericOrNull(record.L_Knee_Angle)
    );

    const rightKnee = records.map(record =>
        numericOrNull(record.R_Knee_Angle)
    );

    const symmetry = records.map(record =>
        numericOrNull(record.Knee_SI_Pct)
    );

    const cadence = records.map(record => {

        const value = numericOrNull(record.Cadence_SPM);

        return value !== null && value > 0
            ? value
            : null;
    });

    renderDossierCharts(
        labels,
        leftKnee,
        rightKnee,
        symmetry,
        cadence
    );
}

// =============================================================
// NON-DIAGNOSTIC GAIT REPORT
// =============================================================

function evaluateGaitReport(metrics) {

    const {
        records,
        duration,
        totalSteps,
        meanCadence,
        meanSi,
        maxLeftRom,
        maxRightRom,
        meanVisibility,
        visibilitySamples
    } = metrics;

    const badge =
        document.getElementById("diag-badge");

    const list =
        document.getElementById("findings-list");

    const impression =
        document.getElementById("diag-impression");

    if (!badge || !list || !impression) return;

    list.replaceChildren();

    const findings = [];

    // Acquisition
    findings.push(
        `Acquisition: ${records.length} valid pose samples were stored` +
        (
            duration === null
                ? "."
                : ` over ${duration.toFixed(1)} seconds.`
        )
    );

    // Steps
    findings.push(
        totalSteps === null
            ? "Step count was not available in the stored session."
            : `Detected step count: ${Math.round(totalSteps)} steps.`
    );

    // Cadence
    findings.push(
        meanCadence === null
            ? "Mean cadence could not be calculated because no positive cadence samples were recorded."
            : `Mean recorded cadence: ${meanCadence.toFixed(1)} steps per minute, calculated from positive cadence samples only.`
    );

    // Symmetry
    findings.push(
        meanSi === null
            ? "Knee symmetry index was not available."
            : `Mean knee-angle symmetry index: ${meanSi.toFixed(1)}%. This is a descriptive bilateral difference measure, not a diagnostic threshold.`
    );

    // Range of motion
    if (
        maxLeftRom !== null &&
        maxRightRom !== null
    ) {

        findings.push(
            `Maximum recorded knee flexion estimates: left ${maxLeftRom.toFixed(1)}°, right ${maxRightRom.toFixed(1)}°; absolute side-to-side difference ${Math.abs(maxLeftRom - maxRightRom).toFixed(1)}°.`
        );

    } else {

        findings.push(
            "Bilateral peak knee range-of-motion values were incomplete."
        );
    }

    // Pose visibility
    if (meanVisibility !== null) {

        findings.push(
            `Mean MediaPipe visibility across the six tracked hip, knee and ankle landmarks: ${(meanVisibility * 100).toFixed(1)}% (${visibilitySamples} samples). Visibility reflects model-reported landmark tracking quality; it is not clinical confidence.`
        );

    } else {

        findings.push(
            "Pose landmark visibility was not stored in this session. This field is unavailable for older CSV logs."
        );
    }

    // Method limitations
    findings.push(
        "Measurement method: 2D monocular pose estimation. Results may be affected by camera angle, occlusion, clothing, lighting, perspective and out-of-plane movement."
    );

    findings.forEach(text => {

        const item =
            document.createElement("li");

        item.textContent = text;

        list.appendChild(item);
    });

    badge.textContent =
        "DESCRIPTIVE BIOMECHANICAL SUMMARY";

    badge.style.color = REPORT_COLOURS.cyan;

    badge.style.borderColor =
        REPORT_COLOURS.cyan;

    const cadenceText = meanCadence === null
        ? "cadence unavailable"
        : `mean cadence ${meanCadence.toFixed(1)} steps/min`;

    const symmetryText = meanSi === null
        ? "symmetry index unavailable"
        : `mean knee symmetry index ${meanSi.toFixed(1)}%`;

    impression.textContent =
        `The recorded session contains ${records.length} valid pose samples, ` +
        `${
            totalSteps === null
                ? "with no reportable cumulative step count"
                : `and ${Math.round(totalSteps)} detected steps`
        }. ` +
        `The available temporal and bilateral kinematic measurements indicate ${cadenceText} and ${symmetryText}. ` +
        `These findings describe the captured movement only. They do not establish a gait disorder, pathology, or clinical diagnosis. ` +
        `Measurement quality is assessed separately using landmark visibility, bilateral measurement coverage and recorded-field completeness. ` +
        `This quality index is provisional and is not clinical accuracy. ` +
        `No diagnostic accuracy estimate is reported because the system has not been validated against a reference-standard gait analysis method.`;
}

// =============================================================
// CHART RENDERING
// =============================================================

function renderDossierCharts(
    labels,
    leftKnee,
    rightKnee,
    symmetry,
    cadence
) {

    if (typeof Chart === "undefined") return;

    const commonOptions = {

        responsive: true,
        maintainAspectRatio: false,
        animation: false,

        interaction: {
            intersect: false,
            mode: "index"
        },

        scales: {

            x: {
                grid: {
                    color: "rgba(255,255,255,0.03)"
                },

                ticks: {
                    color: REPORT_COLOURS.muted,
                    maxTicksLimit: 12
                }
            },

            y: {
                grid: {
                    color: "rgba(255,255,255,0.06)"
                },

                ticks: {
                    color: REPORT_COLOURS.muted
                }
            }
        },

        plugins: {

            legend: {
                labels: {
                    color: REPORT_COLOURS.muted
                }
            }
        }
    };

    // ---------------------------------------------------------
    // KNEE FLEXION CHART
    // ---------------------------------------------------------

    if (flexionChart) {
        flexionChart.destroy();
        flexionChart = null;
    }

    const flexionCanvas =
        document.getElementById("dossierFlexionChart");

    if (flexionCanvas) {

        flexionChart = new Chart(
            flexionCanvas.getContext("2d"),
            {
                type: "line",

                data: {
                    labels,

                    datasets: [

                        {
                            label: "Left Knee Angle (°)",
                            data: leftKnee,
                            borderColor: REPORT_COLOURS.cyan,
                            borderWidth: 2,
                            tension: 0.2,
                            pointRadius: 0
                        },

                        {
                            label: "Right Knee Angle (°)",
                            data: rightKnee,
                            borderColor: REPORT_COLOURS.amber,
                            borderWidth: 2,
                            tension: 0.2,
                            pointRadius: 0
                        }
                    ]
                },

                options: {
                    ...commonOptions,

                    scales: {
                        ...commonOptions.scales,

                        y: {
                            ...commonOptions.scales.y,
                            min: 80,
                            max: 185
                        }
                    }
                }
            }
        );
    }

    // ---------------------------------------------------------
    // SYMMETRY INDEX CHART
    // ---------------------------------------------------------

    if (siChart) {
        siChart.destroy();
        siChart = null;
    }

    const siCanvas =
        document.getElementById("dossierSiChart");

    if (siCanvas) {

        siChart = new Chart(
            siCanvas.getContext("2d"),
            {
                type: "line",

                data: {
                    labels,

                    datasets: [
                        {
                            label: "Knee Symmetry Index (%)",
                            data: symmetry,
                            borderColor: "#39d99a",
                            borderWidth: 2,
                            tension: 0.2,
                            pointRadius: 0
                        }
                    ]
                },

                options: {
                    ...commonOptions,

                    scales: {
                        ...commonOptions.scales,

                        y: {
                            ...commonOptions.scales.y,
                            min: 0,
                            suggestedMax: 30
                        }
                    }
                }
            }
        );
    }

    // ---------------------------------------------------------
    // CADENCE CHART
    // ---------------------------------------------------------

    if (cadenceChart) {
        cadenceChart.destroy();
        cadenceChart = null;
    }

    const cadenceCanvas =
        document.getElementById("dossierCadenceChart");

    if (cadenceCanvas) {

        cadenceChart = new Chart(
            cadenceCanvas.getContext("2d"),
            {
                type: "line",

                data: {
                    labels,

                    datasets: [
                        {
                            label: "Cadence (steps/min)",
                            data: cadence,
                            borderColor: "#9d4edd",
                            borderWidth: 2,
                            tension: 0.2,
                            pointRadius: 0,
                            spanGaps: false
                        }
                    ]
                },

                options: {
                    ...commonOptions,

                    scales: {
                        ...commonOptions.scales,

                        y: {
                            ...commonOptions.scales.y,
                            min: 0,
                            suggestedMax: 140
                        }
                    }
                }
            }
        );
    }
}

// =============================================================
// DOSSIER INITIALISATION
// =============================================================

document.addEventListener("DOMContentLoaded", () => {

    console.log(
        "[AEGIS-GAIT] Initialising clinical dossier..."
    );

    loadLatestSession().catch(error => {

        console.error(
            "[AEGIS-GAIT] Initialisation failed:",
            error
        );
    });
});
