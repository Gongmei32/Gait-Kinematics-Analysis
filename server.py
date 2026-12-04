from io import BytesIO
from flask import send_file

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    PageBreak
)
import os
import csv
import glob
import time
import threading
from datetime import datetime

import cv2
import numpy as np
import mediapipe.python.solutions.pose as mp_pose

from flask import Flask, render_template, Response, request, jsonify

from src.analysis.gait_events import GaitEventTracker
from src.utils.gndd_reference import load_gndd_reference


app = Flask(__name__)


# =========================================================
# PERFORMANCE CONFIGURATION
# =========================================================

CAMERA_INDEXES = [1, 2, 3, 0]

CAMERA_WIDTH = 1280
CAMERA_HEIGHT = 720

PROCESS_WIDTH = 640
PROCESS_HEIGHT = 360

TARGET_INFERENCE_FPS = 15.0
TARGET_STREAM_FPS = 25.0

JPEG_QUALITY = 75
VISIBILITY_THRESHOLD = 0.35

MIN_STEP_INTERVAL = 0.35
MAX_STEP_INTERVAL = 3.5

# Experimental normalized knee-lift hysteresis thresholds.
# These are engineering starting values, not clinical cut-offs.
KNEE_LIFT_ONSET_RATIO = 0.06
KNEE_LIFT_RELEASE_RATIO = 0.03

INFERENCE_INTERVAL = 1.0 / TARGET_INFERENCE_FPS
STREAM_INTERVAL = 1.0 / TARGET_STREAM_FPS


# =========================================================
# SHARED STATE AND THREAD SYNCHRONISATION
# =========================================================

camera = None

camera_lock = threading.Lock()
frame_lock = threading.Lock()
telemetry_lock = threading.Lock()
session_lock = threading.Lock()
jpeg_lock = threading.Lock()
gait_event_lock = threading.Lock()

latest_raw_frame = None
latest_raw_sequence = 0

latest_jpeg = None
latest_jpeg_sequence = 0

workers_started = False
shutdown_event = threading.Event()

telemetry_state = {
    "patient_name": "Subject_01",
    "fps": 0.0,
    "capture_fps": 0.0,
    "inference_fps": 0.0,
    "l_knee_angle": 0.0,
    "r_knee_angle": 0.0,
    "knee_si": 0.0,
    "l_peak_rom": 0.0,
    "r_peak_rom": 0.0,
    "l_state": "STANCE",
    "r_state": "STANCE",
    "step_count": 0,
    "cadence_spm": 0.0,
    "legs_visible": False,
    "pose_visibility": 0.0,
    "l_knee_lift_ratio": 0.0,
    "r_knee_lift_ratio": 0.0,
    "is_recording": False
}

active_session_log = []

start_session_time = time.time()
last_step_time = 0.0

# Per-leg stance baselines for normalized vertical knee displacement.
# Owned by the inference worker; reset at session/reset boundaries.
left_knee_baseline = None
right_knee_baseline = None

gait_event_tracker = GaitEventTracker()


# =========================================================
# MEDIA PIPE INITIALISATION
# =========================================================

pose = mp_pose.Pose(
    static_image_mode=False,
    model_complexity=0,
    smooth_landmarks=True,
    enable_segmentation=False,
    min_detection_confidence=0.5,
    min_tracking_confidence=0.5
)


# =========================================================
# VISUAL PALETTE
# =========================================================

NEON_CYAN = (255, 230, 0)
ALERT_AMBER = (0, 179, 255)
CYAN_MUTED = (180, 150, 40)
TEXT_WHITE = (245, 245, 245)


# =========================================================
# BIOMECHANICAL FUNCTIONS
# =========================================================

def compute_joint_angle(a, b, c):
    """Calculate the planar interior angle at point b."""

    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    c = np.asarray(c, dtype=np.float32)

    vec_ba = a - b
    vec_bc = c - b

    denominator = (
        np.linalg.norm(vec_ba) *
        np.linalg.norm(vec_bc)
    )

    if denominator < 1e-6:
        return 0.0

    cosine_angle = np.dot(vec_ba, vec_bc) / denominator

    return float(
        np.degrees(
            np.arccos(np.clip(cosine_angle, -1.0, 1.0))
        )
    )


def compute_symmetry_index(left_val, right_val):
    """Calculate Robinson's Symmetry Index."""

    mean_val = 0.5 * (left_val + right_val)

    if mean_val < 1e-4:
        return 0.0

    return float(
        abs(left_val - right_val) / mean_val * 100.0
    )


def normalized_knee_vertical_ratio(hip, knee, ankle):
    """
    Return normalized vertical hip-to-knee displacement.

    Image y increases downwards. A lifted knee therefore produces a
    smaller ratio. Normalising by hip-to-ankle length reduces sensitivity
    to subject scale and camera distance, but does not remove perspective
    or out-of-plane motion error.
    """
    leg_length = float(np.linalg.norm(
        np.asarray(hip, dtype=np.float32) -
        np.asarray(ankle, dtype=np.float32)
    ))

    if leg_length < 1e-6:
        return 0.0

    return float((knee[1] - hip[1]) / leg_length)


def optional_float(value):
    """Convert optional CSV values without converting blanks to zero."""

    if value is None or value == "":
        return None

    try:
        return float(value)
    except (ValueError, TypeError):
        return None

# =========================================================
# AEGIS-GAIT PDF REPORT ENGINE
# =========================================================

def calculate_report_metrics(records):

    if not records:
        raise ValueError("No session records available.")

    def values(field):
        return [
            float(row[field])
            for row in records
            if row.get(field) is not None
            and np.isfinite(float(row[field]))
        ]

    def average(items):
        return float(np.mean(items)) if items else None

    def maximum(items):
        return float(max(items)) if items else None

    times = values("Time_Sec")
    left_angles = values("L_Knee_Angle")
    right_angles = values("R_Knee_Angle")
    symmetry = values("Knee_SI_Pct")
    cadence = [
        value for value in values("Cadence_SPM")
        if value > 0
    ]

    left_rom = values("L_Peak_ROM")
    right_rom = values("R_Peak_ROM")
    visibility = values("Pose_Visibility")

    bilateral_samples = sum(
        row.get("L_Knee_Angle") is not None
        and row.get("R_Knee_Angle") is not None
        for row in records
    )

    bilateral = (
        bilateral_samples / len(records)
    ) * 100

    required_fields = [
        "Time_Sec",
        "Steps",
        "Cadence_SPM",
        "Knee_SI_Pct"
    ]

    available = sum(
        row.get(field) is not None
        for row in records
        for field in required_fields
    )

    completeness = (
        available / (len(records) * len(required_fields))
    ) * 100

    mean_visibility = average(visibility)

    if mean_visibility is not None:
        visibility_score = max(
            0.0,
            min(100.0, mean_visibility * 100)
        )

        quality_score = (
            visibility_score * 0.50
            + bilateral * 0.30
            + completeness * 0.20
        )

        quality_status = (
            "HIGH" if quality_score >= 85
            else "MODERATE" if quality_score >= 70
            else "LIMITED"
        )
    else:
        visibility_score = None
        quality_score = None
        quality_status = "NOT ASSESSABLE"

    duration = (
        max(times) - min(times)
        if times else None
    )

    return {
        "samples": len(records),
        "duration": duration,
        "steps": maximum(values("Steps")),
        "cadence": average(cadence),
        "mean_si": average(symmetry),
        "left_mean_angle": average(left_angles),
        "right_mean_angle": average(right_angles),
        "left_max_rom": maximum(left_rom),
        "right_max_rom": maximum(right_rom),
        "mean_visibility": mean_visibility,
        "visibility_score": visibility_score,
        "bilateral": bilateral,
        "completeness": completeness,
        "quality_score": quality_score,
        "quality_status": quality_status
    }


def generate_gait_pdf(filename, patient_name, records):

    metrics = calculate_report_metrics(records)

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
        title="AEGIS-GAIT Biomechanical Analysis Report",
        author="AEGIS-GAIT Research System"
    )

    styles = getSampleStyleSheet()

    styles.add(ParagraphStyle(
        name="ReportTitle",
        parent=styles["Title"],
        fontSize=21,
        leading=27,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#087E9B"),
        spaceAfter=8
    ))

    styles.add(ParagraphStyle(
        name="ReportSubtitle",
        parent=styles["Normal"],
        fontSize=9,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#52616B"),
        spaceAfter=18
    ))

    styles.add(ParagraphStyle(
        name="SectionHeading",
        parent=styles["Heading2"],
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#087E9B"),
        spaceBefore=14,
        spaceAfter=7
    ))

    styles.add(ParagraphStyle(
        name="ReportBody",
        parent=styles["BodyText"],
        fontSize=9,
        leading=14,
        spaceAfter=7
    ))

    styles.add(ParagraphStyle(
        name="Disclaimer",
        parent=styles["BodyText"],
        fontSize=9,
        leading=15,
        borderColor=colors.HexColor("#D18B35"),
        borderWidth=0.7,
        borderPadding=9,
        backColor=colors.HexColor("#FFF8EC"),
        spaceBefore=8,
        spaceAfter=10
    ))

    story = []

    def section(title):
        story.append(
            Paragraph(title, styles["SectionHeading"])
        )

    def paragraph(text):
        story.append(
            Paragraph(str(text), styles["ReportBody"])
        )

    def make_table(rows, widths=None):

        table = Table(
            rows,
            colWidths=widths,
            repeatRows=1
        )

        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0),
             colors.HexColor("#087E9B")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.4,
             colors.HexColor("#D5DEE3")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
             [colors.white, colors.HexColor("#F1F6F8")]),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 7),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7)
        ]))

        story.append(table)
        story.append(Spacer(1, 8))

    def display(value, suffix="", digits=1):

        if value is None:
            return "Not available"

        return f"{value:.{digits}f}{suffix}"

    # -----------------------------------------------------
    # COVER / REPORT IDENTITY
    # -----------------------------------------------------

    story.append(Spacer(1, 15 * mm))

    story.append(Paragraph(
        "AEGIS-GAIT",
        styles["ReportTitle"]
    ))

    story.append(Paragraph(
        "COMPUTER-ASSISTED GAIT KINEMATICS ANALYSIS REPORT",
        styles["ReportSubtitle"]
    ))

    paragraph(
        "<b>Report classification:</b> Automated research "
        "and biomechanical measurement report"
    )

    paragraph(
        "<b>Subject:</b> " + patient_name
    )

    paragraph(
        "<b>Source session:</b> " + filename
    )

    paragraph(
        "<b>Report generated:</b> "
        + datetime.now().strftime("%d %B %Y, %H:%M:%S")
    )

    paragraph(
        "<b>Analysis platform:</b> AEGIS-GAIT "
        "markerless computer-vision framework"
    )

    # -----------------------------------------------------
    # EXECUTIVE SUMMARY
    # -----------------------------------------------------

    section("1. Executive Summary")

    paragraph(
        f"This report presents a computer-assisted analysis "
        f"of a recorded gait session containing "
        f"{metrics['samples']} valid pose samples. "
        f"The analysis summarises available temporal and "
        f"bilateral knee kinematic measurements, alongside "
        f"recording-quality indicators."
    )

    paragraph(
        "The results are descriptive measurements of the "
        "captured movement and are not a clinical diagnosis."
    )

    # -----------------------------------------------------
    # ACQUISITION INFORMATION
    # -----------------------------------------------------

    section("2. Data Acquisition and Recording Quality")

    acquisition_rows = [
        ["Parameter", "Result"],
        ["Recorded pose samples", str(metrics["samples"])],
        ["Recording duration",
         display(metrics["duration"], " seconds")],
        ["Mean landmark visibility",
         display(metrics["visibility_score"], "%")],
        ["Bilateral knee-angle coverage",
         display(metrics["bilateral"], "%")],
        ["Recorded-field completeness",
         display(metrics["completeness"], "%")]
    ]

    make_table(acquisition_rows, [85 * mm, 75 * mm])

    paragraph(
        "Pose visibility represents the average MediaPipe "
        "visibility value across the six tracked hip, knee "
        "and ankle landmarks in recorded samples."
    )

    # -----------------------------------------------------
    # SPATIOTEMPORAL ANALYSIS
    # -----------------------------------------------------

    section("3. Spatiotemporal Analysis")

    temporal_rows = [
        ["Measurement", "Recorded result"],
        ["Total detected steps",
         display(metrics["steps"], "", 0)],
        ["Mean recorded cadence",
         display(metrics["cadence"], " steps/min")],
        ["Recording duration",
         display(metrics["duration"], " seconds")]
    ]

    make_table(temporal_rows, [85 * mm, 75 * mm])

    paragraph(
        "Cadence is summarised using the mean of positive "
        "cadence values stored in the session. It represents "
        "the recorded system output rather than an independently "
        "validated measurement."
    )

    # -----------------------------------------------------
    # KINEMATIC ANALYSIS
    # -----------------------------------------------------

    section("4. Bilateral Knee Kinematic Analysis")

    kinematic_rows = [
        ["Measurement", "Left", "Right"],
        [
            "Mean knee angle",
            display(metrics["left_mean_angle"], "°"),
            display(metrics["right_mean_angle"], "°")
        ],
        [
            "Maximum recorded peak ROM",
            display(metrics["left_max_rom"], "°"),
            display(metrics["right_max_rom"], "°")
        ]
    ]

    make_table(
        kinematic_rows,
        [65 * mm, 47.5 * mm, 47.5 * mm]
    )

    paragraph(
        "Knee angles are calculated from two-dimensional "
        "image landmark coordinates. These values are "
        "projection-dependent estimates and should not be "
        "treated as equivalent to three-dimensional "
        "laboratory motion-capture measurements."
    )

    # -----------------------------------------------------
    # SYMMETRY ANALYSIS
    # -----------------------------------------------------

    section("5. Bilateral Symmetry Analysis")

    paragraph(
        "<b>Mean recorded knee symmetry index:</b> "
        + display(metrics["mean_si"], "%")
    )

    paragraph(
        "The symmetry index describes the relative difference "
        "between the left and right knee-angle measurements "
        "using the implemented symmetry calculation. "
        "It is not a diagnostic threshold and does not "
        "independently establish abnormal gait."
    )

    # -----------------------------------------------------
    # MEASUREMENT QUALITY
    # -----------------------------------------------------

    section("6. Measurement Quality Assessment")

    quality_rows = [
        ["Quality component", "Result"],
        ["Landmark visibility",
         display(metrics["visibility_score"], "%")],
        ["Bilateral measurement coverage",
         display(metrics["bilateral"], "%")],
        ["Recorded-field completeness",
         display(metrics["completeness"], "%")],
        ["Overall quality index",
         display(metrics["quality_score"], "/100")],
        ["Quality classification",
         metrics["quality_status"]]
    ]

    make_table(quality_rows, [85 * mm, 75 * mm])

    paragraph(
        "The provisional engineering quality index is calculated "
        "using the following weighted combination: "
        "<b>50% landmark visibility, 30% bilateral coverage "
        "and 20% recorded-field completeness.</b>"
    )

    paragraph(
        "The classification describes the completeness and "
        "tracking characteristics of the recorded data. "
        "It does not represent measurement accuracy, "
        "diagnostic confidence or clinical performance."
    )

    # -----------------------------------------------------
    # AUTOMATED FINDINGS
    # -----------------------------------------------------

    section("7. Automated Findings")

    findings = [
        f"The session contains {metrics['samples']} valid "
        "pose records.",

        "Bilateral knee-angle measurements were available "
        f"in {metrics['bilateral']:.1f}% of recorded samples."
    ]

    if metrics["mean_visibility"] is not None:
        findings.append(
            "Mean tracked-landmark visibility was "
            f"{metrics['visibility_score']:.1f}%."
        )
    else:
        findings.append(
            "Landmark visibility measurements were unavailable."
        )

    if metrics["mean_si"] is not None:
        findings.append(
            "The recorded mean knee symmetry index was "
            f"{metrics['mean_si']:.1f}%."
        )

    for index, finding in enumerate(findings, 1):
        paragraph(f"{index}. {finding}")

    # -----------------------------------------------------
    # METHODOLOGY
    # -----------------------------------------------------

    section("8. Methodology")

    paragraph(
        "AEGIS-GAIT uses markerless computer vision and "
        "MediaPipe Pose landmark estimation to obtain "
        "hip, knee and ankle coordinates from camera frames."
    )

    paragraph(
        "OpenCV is used for image acquisition and processing. "
        "Planar joint angles are calculated from the estimated "
        "landmark coordinates. Temporal and bilateral "
        "measurements are summarised from the stored CSV session."
    )

    paragraph(
        "The current implementation uses monocular two-dimensional "
        "image measurements. Camera placement, perspective, "
        "occlusion, lighting, clothing and out-of-plane motion "
        "can influence the estimates."
    )

    # -----------------------------------------------------
    # CLINICAL LIMITATIONS
    # -----------------------------------------------------

    section("9. Clinical Limitations and Validation Status")

    disclaimer = (
        "These measurements describe the recorded movement only. "
        "They do not establish a gait disorder, pathology, or "
        "clinical diagnosis. Measurement quality is assessed "
        "separately using landmark visibility, bilateral "
        "measurement coverage and recorded-field completeness. "
        "This quality index is provisional and is not clinical "
        "accuracy. No diagnostic accuracy estimate is reported "
        "because the system has not been validated against a "
        "reference-standard gait analysis method."
    )

    story.append(Paragraph(
        disclaimer,
        styles["Disclaimer"]
    ))

    paragraph(
        "<b>Clinical validation status:</b> "
        "NOT CLINICALLY VALIDATED"
    )

    # -----------------------------------------------------
    # CONCLUSION
    # -----------------------------------------------------

    section("10. Conclusion and Recommendations")

    paragraph(
        "This report provides a structured summary of the "
        "available measurements in the selected AEGIS-GAIT "
        "recording. The results should be interpreted within "
        "the limitations of monocular two-dimensional pose "
        "estimation."
    )

    paragraph(
        "Further evaluation should include comparison with "
        "a reference-standard gait analysis system, "
        "assessment of measurement error, repeatability "
        "testing, and independent validation on suitable "
        "participant recordings before clinical performance "
        "claims are made."
    )

    paragraph(
        "<b>Report status:</b> Automated research report. "
        "Not intended for standalone clinical decision-making."
    )

    # -----------------------------------------------------
    # FOOTER
    # -----------------------------------------------------

    def footer(canvas, doc):

        canvas.saveState()

        canvas.setFont("Helvetica", 7)

        canvas.setFillColor(
            colors.HexColor("#718096")
        )

        canvas.drawString(
            18 * mm,
            11 * mm,
            "AEGIS-GAIT | Automated Research Report"
        )

        canvas.drawRightString(
            A4[0] - 18 * mm,
            11 * mm,
            f"Page {doc.page}"
        )

        canvas.restoreState()

    document.build(
        story,
        onFirstPage=footer,
        onLaterPages=footer
    )

    buffer.seek(0)

    return buffer


# =========================================================
# DRAWING ENGINE
# =========================================================

def render_holographic_limbs(
    frame,
    l_hip_px,
    l_knee_px,
    l_ankle_px,
    r_hip_px,
    r_knee_px,
    r_ankle_px,
    l_state,
    r_state
):
    l_col = ALERT_AMBER if l_state == "SWING" else NEON_CYAN
    r_col = ALERT_AMBER if r_state == "SWING" else NEON_CYAN

    cv2.line(
        frame, l_hip_px, r_hip_px,
        CYAN_MUTED, 2, cv2.LINE_AA
    )

    # Left leg
    cv2.line(
        frame, l_hip_px, l_knee_px,
        tuple(c // 2 for c in l_col), 5, cv2.LINE_AA
    )
    cv2.line(
        frame, l_knee_px, l_ankle_px,
        tuple(c // 2 for c in l_col), 5, cv2.LINE_AA
    )
    cv2.line(
        frame, l_hip_px, l_knee_px,
        l_col, 2, cv2.LINE_AA
    )
    cv2.line(
        frame, l_knee_px, l_ankle_px,
        l_col, 2, cv2.LINE_AA
    )

    # Right leg
    cv2.line(
        frame, r_hip_px, r_knee_px,
        tuple(c // 2 for c in r_col), 5, cv2.LINE_AA
    )
    cv2.line(
        frame, r_knee_px, r_ankle_px,
        tuple(c // 2 for c in r_col), 5, cv2.LINE_AA
    )
    cv2.line(
        frame, r_hip_px, r_knee_px,
        r_col, 2, cv2.LINE_AA
    )
    cv2.line(
        frame, r_knee_px, r_ankle_px,
        r_col, 2, cv2.LINE_AA
    )

    # Ankle contact indicators
    for ankle_pt, state, colour in (
        (l_ankle_px, l_state, l_col),
        (r_ankle_px, r_state, r_col)
    ):
        ax, ay = ankle_pt

        if state == "STANCE":
            cv2.ellipse(
                frame, (ax, ay + 6),
                (14, 4), 0, 0, 360,
                colour, 1, cv2.LINE_AA
            )
            cv2.circle(
                frame, (ax, ay), 4,
                TEXT_WHITE, -1, cv2.LINE_AA
            )
        else:
            cv2.circle(
                frame, (ax, ay), 5,
                colour, 1, cv2.LINE_AA
            )


# =========================================================
# CAMERA INITIALISATION
# =========================================================

def open_camera(index):
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)

    if not cap.isOpened():
        cap.release()
        return None

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAMERA_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAMERA_HEIGHT)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    success, frame = cap.read()

    if not success or frame is None:
        cap.release()
        return None

    print(f"[INFO] Camera {index} connected.")
    return cap


@app.route("/api/cameras")
def scan_cameras():
    available = []

    for index in range(8):
        test_camera = open_camera(index)

        if test_camera is not None:
            available.append({
                "index": index,
                "name": f"Camera Device {index}"
            })
            test_camera.release()

    return jsonify({"cameras": available})


@app.route("/api/camera/select", methods=["POST"])
def select_camera():
    global camera
    global latest_raw_frame
    global latest_raw_sequence
    global latest_jpeg
    global latest_jpeg_sequence

    data = request.get_json(silent=True) or {}
    index = data.get("index")

    if (
        not isinstance(index, int)
        or isinstance(index, bool)
        or not 0 <= index <= 7
    ):
        return jsonify({"error": "Invalid camera index"}), 400

    new_camera = open_camera(index)

    if new_camera is None:
        return jsonify({
            "error": "Camera could not be opened"
        }), 400

    with camera_lock:
        old_camera = camera
        camera = new_camera

        if old_camera is not None:
            old_camera.release()

    with frame_lock:
        latest_raw_frame = None
        latest_raw_sequence += 1

    with jpeg_lock:
        latest_jpeg = None
        latest_jpeg_sequence += 1

    return jsonify({
        "status": "connected",
        "camera_index": index
    })


# =========================================================
# THREAD 1: CAMERA CAPTURE
# =========================================================

def camera_capture_worker():
    """
    Continuously capture frames.

    Only the newest frame is retained. Old frames are discarded,
    preventing latency from accumulating in a processing queue.
    """

    global latest_raw_frame
    global latest_raw_sequence

    capture_counter = 0
    fps_start = time.perf_counter()

    while not shutdown_event.is_set():

        with camera_lock:
            current_camera = camera

        if current_camera is None or not current_camera.isOpened():
            time.sleep(0.2)
            continue

        success, frame = current_camera.read()

        if not success or frame is None:
            time.sleep(0.01)
            continue

        frame = cv2.resize(
            frame,
            (PROCESS_WIDTH, PROCESS_HEIGHT),
            interpolation=cv2.INTER_AREA
        )

        with frame_lock:
            latest_raw_frame = frame
            latest_raw_sequence += 1

        capture_counter += 1
        elapsed = time.perf_counter() - fps_start

        if elapsed >= 1.0:
            capture_fps = capture_counter / elapsed

            with telemetry_lock:
                telemetry_state["capture_fps"] = round(
                    capture_fps, 1
                )

            capture_counter = 0
            fps_start = time.perf_counter()


# =========================================================
# THREAD 2: POSE INFERENCE AND BIOMECHANICS
# =========================================================

def pose_inference_worker():
    """
    Processes the latest available camera frame.

    Inference runs independently from camera capture and
    browser streaming.
    """

    global last_step_time
    global latest_jpeg
    global latest_jpeg_sequence
    global left_knee_baseline
    global right_knee_baseline

    last_processed_sequence = -1
    inference_counter = 0
    fps_start = time.perf_counter()

    while not shutdown_event.is_set():

        loop_start = time.perf_counter()

        with frame_lock:
            if latest_raw_frame is None:
                frame = None
                sequence = -1
            else:
                frame = latest_raw_frame.copy()
                sequence = latest_raw_sequence

        if frame is None or sequence == last_processed_sequence:
            time.sleep(0.005)
            continue

        last_processed_sequence = sequence

        height, width = frame.shape[:2]
        current_time = time.time()

        rgb_frame = cv2.cvtColor(
            frame, cv2.COLOR_BGR2RGB
        )
        rgb_frame.flags.writeable = False

        results = pose.process(rgb_frame)

        rgb_frame.flags.writeable = True

        legs_visible = False
        left_angle = 0.0
        right_angle = 0.0
        knee_si = 0.0

        if results.pose_landmarks:

            landmarks = results.pose_landmarks.landmark

            left_hip_lm = landmarks[23]
            left_knee_lm = landmarks[25]
            left_ankle_lm = landmarks[27]

            right_hip_lm = landmarks[24]
            right_knee_lm = landmarks[26]
            right_ankle_lm = landmarks[28]

            required_landmarks = (
                left_hip_lm,
                left_knee_lm,
                left_ankle_lm,
                right_hip_lm,
                right_knee_lm,
                right_ankle_lm
            )

            visible = all(
                landmark.visibility > VISIBILITY_THRESHOLD
                for landmark in required_landmarks
            )

            if visible:

                legs_visible = True

                left_hip = [
                    left_hip_lm.x,
                    left_hip_lm.y
                ]
                left_knee = [
                    left_knee_lm.x,
                    left_knee_lm.y
                ]
                left_ankle = [
                    left_ankle_lm.x,
                    left_ankle_lm.y
                ]

                right_hip = [
                    right_hip_lm.x,
                    right_hip_lm.y
                ]
                right_knee = [
                    right_knee_lm.x,
                    right_knee_lm.y
                ]
                right_ankle = [
                    right_ankle_lm.x,
                    right_ankle_lm.y
                ]

                left_hip_px = (
                    int(left_hip[0] * width),
                    int(left_hip[1] * height)
                )
                left_knee_px = (
                    int(left_knee[0] * width),
                    int(left_knee[1] * height)
                )
                left_ankle_px = (
                    int(left_ankle[0] * width),
                    int(left_ankle[1] * height)
                )

                right_hip_px = (
                    int(right_hip[0] * width),
                    int(right_hip[1] * height)
                )
                right_knee_px = (
                    int(right_knee[0] * width),
                    int(right_knee[1] * height)
                )
                right_ankle_px = (
                    int(right_ankle[0] * width),
                    int(right_ankle[1] * height)
                )

                left_angle = compute_joint_angle(
                    left_hip, left_knee, left_ankle
                )

                right_angle = compute_joint_angle(
                    right_hip, right_knee, right_ankle
                )

                knee_si = compute_symmetry_index(
                    left_angle, right_angle
                )

                left_vertical_ratio = normalized_knee_vertical_ratio(
                    left_hip, left_knee, left_ankle
                )
                right_vertical_ratio = normalized_knee_vertical_ratio(
                    right_hip, right_knee, right_ankle
                )

                pose_visibility = float(np.mean([
                    landmark.visibility for landmark in required_landmarks
                ]))

                step_triggered = False

                with telemetry_lock:

                    telemetry_state["l_peak_rom"] = max(
                        telemetry_state["l_peak_rom"],
                        180.0 - left_angle
                    )

                    telemetry_state["r_peak_rom"] = max(
                        telemetry_state["r_peak_rom"],
                        180.0 - right_angle
                    )

                    # Establish/update a stance baseline. Since image y
                    # increases downwards, the largest ratio represents
                    # the lowest observed knee position during stance.
                    if telemetry_state["l_state"] == "STANCE":
                        if left_knee_baseline is None:
                            left_knee_baseline = left_vertical_ratio
                        else:
                            left_knee_baseline = max(
                                left_knee_baseline, left_vertical_ratio
                            )

                    if telemetry_state["r_state"] == "STANCE":
                        if right_knee_baseline is None:
                            right_knee_baseline = right_vertical_ratio
                        else:
                            right_knee_baseline = max(
                                right_knee_baseline, right_vertical_ratio
                            )

                    left_knee_lift = max(
                        0.0,
                        (
                            left_vertical_ratio
                            if left_knee_baseline is None
                            else left_knee_baseline
                        ) - left_vertical_ratio
                    )
                    right_knee_lift = max(
                        0.0,
                        (
                            right_vertical_ratio
                            if right_knee_baseline is None
                            else right_knee_baseline
                        ) - right_vertical_ratio
                    )

                    # LEFT LEG: stance -> swing on a lower knee-lift
                    # threshold; swing -> stance uses hysteresis release.
                    if (
                        telemetry_state["l_state"] == "STANCE"
                        and left_knee_lift >= KNEE_LIFT_ONSET_RATIO
                    ):
                        telemetry_state["l_state"] = "SWING"

                    elif (
                        telemetry_state["l_state"] == "SWING"
                        and left_knee_lift <= KNEE_LIFT_RELEASE_RATIO
                    ):
                        telemetry_state["l_state"] = "STANCE"

                        if (
                            current_time - last_step_time
                            >= MIN_STEP_INTERVAL
                            and not step_triggered
                        ):
                            telemetry_state["step_count"] += 1
                            step_triggered = True

                    # RIGHT LEG
                    if (
                        telemetry_state["r_state"] == "STANCE"
                        and right_knee_lift >= KNEE_LIFT_ONSET_RATIO
                    ):
                        telemetry_state["r_state"] = "SWING"

                    elif (
                        telemetry_state["r_state"] == "SWING"
                        and right_knee_lift <= KNEE_LIFT_RELEASE_RATIO
                    ):
                        telemetry_state["r_state"] = "STANCE"

                        if (
                            current_time - last_step_time
                            >= MIN_STEP_INTERVAL
                            and not step_triggered
                        ):
                            telemetry_state["step_count"] += 1
                            step_triggered = True

                    # CADENCE: one accepted landing event updates cadence.
                    if step_triggered:
                        if last_step_time > 0.0:
                            interval = current_time - last_step_time

                            if (
                                MIN_STEP_INTERVAL
                                <= interval
                                <= MAX_STEP_INTERVAL
                            ):
                                spm = 60.0 / interval
                                old_cadence = telemetry_state["cadence_spm"]

                                telemetry_state["cadence_spm"] = (
                                    0.6 * old_cadence + 0.4 * spm
                                    if old_cadence > 0
                                    else spm
                                )

                        last_step_time = current_time

                    telemetry_state["pose_visibility"] = round(
                        pose_visibility, 3
                    )
                    telemetry_state["l_knee_lift_ratio"] = round(
                        left_knee_lift, 3
                    )
                    telemetry_state["r_knee_lift_ratio"] = round(
                        right_knee_lift, 3
                    )

                    left_state = telemetry_state["l_state"]
                    right_state = telemetry_state["r_state"]

                    recording = telemetry_state["is_recording"]

                    left_peak_rom = telemetry_state["l_peak_rom"]
                    right_peak_rom = telemetry_state["r_peak_rom"]

                    step_count = telemetry_state["step_count"]
                    cadence = telemetry_state["cadence_spm"]

                # DRAW BIOMECHANICAL OVERLAY
                render_holographic_limbs(
                    frame,
                    left_hip_px,
                    left_knee_px,
                    left_ankle_px,
                    right_hip_px,
                    right_knee_px,
                    right_ankle_px,
                    left_state,
                    right_state
                )

                # TEMPORAL GAIT EVENT TRACKING
                if recording:

                    with gait_event_lock:
                        gait_metrics = gait_event_tracker.update(
                            current_time,
                            left_state,
                            right_state
                        )

                    record = {
                        "Time_Sec": round(
                            current_time - start_session_time, 2
                        ),
                        "L_Knee_Angle": round(left_angle, 1),
                        "R_Knee_Angle": round(right_angle, 1),
                        "Knee_SI_Pct": round(knee_si, 1),
                        "L_Peak_ROM": round(left_peak_rom, 1),
                        "R_Peak_ROM": round(right_peak_rom, 1),
                        "L_State": left_state,
                        "R_State": right_state,
                        "Steps": step_count,
                        "Cadence_SPM": round(cadence, 1),
                        "Pose_Visibility": round(pose_visibility, 3),
                        "L_Knee_Lift_Ratio": round(left_knee_lift, 3),
                        "R_Knee_Lift_Ratio": round(right_knee_lift, 3),
                        **gait_metrics
                    }

                    with session_lock:
                        active_session_log.append(record)

            else:
                cv2.putText(
                    frame,
                    "LOW LANDMARK VISIBILITY",
                    (20, 30),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.6,
                    (0, 165, 255),
                    2,
                    cv2.LINE_AA
                )

        else:
            cv2.putText(
                frame,
                "STEP INTO CAMERA FRAME",
                (20, 30),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 0, 255),
                2,
                cv2.LINE_AA
            )

        # INFERENCE PERFORMANCE
        inference_counter += 1
        elapsed = time.perf_counter() - fps_start

        if elapsed >= 1.0:
            inference_fps = inference_counter / elapsed

            with telemetry_lock:
                telemetry_state["fps"] = round(inference_fps, 1)
                telemetry_state["inference_fps"] = round(
                    inference_fps, 1
                )

            inference_counter = 0
            fps_start = time.perf_counter()

        with telemetry_lock:
            telemetry_state.update({
                "l_knee_angle": round(left_angle, 1),
                "r_knee_angle": round(right_angle, 1),
                "knee_si": round(knee_si, 1),
                "legs_visible": legs_visible,
                "pose_visibility": round(pose_visibility, 3)
                if legs_visible else 0.0
            })

        # JPEG ENCODING
        encode_success, encoded = cv2.imencode(
            ".jpg",
            frame,
            [
                cv2.IMWRITE_JPEG_QUALITY,
                JPEG_QUALITY
            ]
        )

        if encode_success:
            with jpeg_lock:
                latest_jpeg = encoded.tobytes()
                latest_jpeg_sequence = sequence

        processing_time = time.perf_counter() - loop_start
        remaining = INFERENCE_INTERVAL - processing_time

        if remaining > 0:
            time.sleep(remaining)


# =========================================================
# WORKER STARTUP
# =========================================================

def start_workers():
    """Start background workers and wait for manual camera selection."""

    global workers_started

    if workers_started:
        return

    shutdown_event.clear()

    threading.Thread(
        target=camera_capture_worker,
        daemon=True,
        name="AEGIS-Camera"
    ).start()

    threading.Thread(
        target=pose_inference_worker,
        daemon=True,
        name="AEGIS-Pose"
    ).start()

    workers_started = True

    print("[INFO] AEGIS-GAIT workers started.")
    print("[INFO] Waiting for manual camera selection...")


# =========================================================
# MJPEG STREAMING
# =========================================================

def generate_frames():
    """
    Lightweight browser stream.

    This generator does not run MediaPipe. It only sends the
    newest JPEG produced by the inference worker.
    """

    last_sent_sequence = -1

    while not shutdown_event.is_set():

        with jpeg_lock:
            current_jpeg = latest_jpeg
            current_sequence = latest_jpeg_sequence

        if current_jpeg is not None:

            if current_sequence != last_sent_sequence:

                last_sent_sequence = current_sequence

                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n"
                    + current_jpeg
                    + b"\r\n"
                )

        else:
            blank = np.zeros(
                (PROCESS_HEIGHT, PROCESS_WIDTH, 3),
                dtype=np.uint8
            )

            cv2.putText(
                blank,
                "WAITING FOR CAMERA...",
                (100, 180),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (0, 0, 255),
                2,
                cv2.LINE_AA
            )

            success, buffer = cv2.imencode(".jpg", blank)

            if success:
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n"
                    + buffer.tobytes()
                    + b"\r\n"
                )

        time.sleep(STREAM_INTERVAL)


# =========================================================
# WEB ROUTES
# =========================================================

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/video_feed")
def video_feed():
    return Response(
        generate_frames(),
        mimetype="multipart/x-mixed-replace; boundary=frame"
    )


@app.route("/api/telemetry")
def get_telemetry():
    with telemetry_lock:
        snapshot = telemetry_state.copy()

    return jsonify(snapshot)


# =========================================================
# RESET TELEMETRY
# =========================================================

@app.route("/api/reset", methods=["POST"])
def reset_all_telemetry():
    global active_session_log
    global start_session_time
    global last_step_time
    global left_knee_baseline
    global right_knee_baseline

    with telemetry_lock:
        telemetry_state.update({
            "fps": 0.0,
            "l_knee_angle": 0.0,
            "r_knee_angle": 0.0,
            "knee_si": 0.0,
            "l_peak_rom": 0.0,
            "r_peak_rom": 0.0,
            "l_state": "STANCE",
            "r_state": "STANCE",
            "step_count": 0,
            "cadence_spm": 0.0,
            "legs_visible": False,
            "pose_visibility": 0.0,
            "l_knee_lift_ratio": 0.0,
            "r_knee_lift_ratio": 0.0,
            "is_recording": False
        })

    with session_lock:
        active_session_log.clear()

    start_session_time = time.time()
    last_step_time = 0.0
    left_knee_baseline = None
    right_knee_baseline = None

    with gait_event_lock:
        gait_event_tracker.reset(
            timestamp=start_session_time,
            left_state="STANCE",
            right_state="STANCE"
        )

    return jsonify({
        "status": "success",
        "message": "All live telemetry values have been reset."
    })


# =========================================================
# SESSION MANAGEMENT
# =========================================================

@app.route("/api/session/start", methods=["POST"])
def start_session():
    global active_session_log
    global start_session_time
    global last_step_time
    global left_knee_baseline
    global right_knee_baseline

    data = request.get_json(silent=True) or {}

    patient_name = str(
        data.get("patient_name", "Subject_01")
    ).strip() or "Subject_01"

    with session_lock:
        active_session_log = []

    with telemetry_lock:
        telemetry_state.update({
            "patient_name": patient_name,
            "step_count": 0,
            "l_peak_rom": 0.0,
            "r_peak_rom": 0.0,
            "cadence_spm": 0.0,
            "l_state": "STANCE",
            "r_state": "STANCE",
            "pose_visibility": 0.0,
            "l_knee_lift_ratio": 0.0,
            "r_knee_lift_ratio": 0.0,
            "is_recording": True
        })

    start_session_time = time.time()
    last_step_time = 0.0
    left_knee_baseline = None
    right_knee_baseline = None

    with gait_event_lock:
        gait_event_tracker.reset(
            timestamp=start_session_time,
            left_state="STANCE",
            right_state="STANCE"
        )

    return jsonify({
        "status": "recording_started",
        "patient": patient_name
    })


@app.route("/api/session/stop", methods=["POST"])
def stop_session():
    with telemetry_lock:
        telemetry_state["is_recording"] = False
        patient_name = telemetry_state["patient_name"]

    with session_lock:
        records = list(active_session_log)

    csv_filename = None

    if records:

        safe_name = "".join(
            char if char.isalnum() or char in ("-", "_") else "_"
            for char in patient_name
        )

        date_string = datetime.now().strftime(
            "%Y%m%d_%H%M%S"
        )

        csv_filename = f"gait_{safe_name}_{date_string}.csv"

        with open(
            csv_filename,
            "w",
            newline="",
            encoding="utf-8"
        ) as file:

            writer = csv.DictWriter(
                file,
                fieldnames=records[0].keys()
            )

            writer.writeheader()
            writer.writerows(records)

        print(f"[SUCCESS] Session saved: {csv_filename}")

    return jsonify({
        "status": "recording_stopped",
        "csv_file": csv_filename,
        "total_records": len(records),
        "data": records
    })


@app.route("/api/session/latest")
def get_latest_session():

    with telemetry_lock:
        patient_name = telemetry_state["patient_name"]

    with session_lock:
        records = list(active_session_log)

    # Return active session data when available.
    if records:
        return jsonify({
            "patient_name": patient_name,
            "records": records
        })

    # Otherwise retrieve the newest saved CSV.
    saved_files = glob.glob("gait_*.csv")

    if not saved_files:
        return jsonify({
            "patient_name": patient_name,
            "filename": None,
            "records": []
        })

    latest_file = max(
        saved_files,
        key=os.path.getmtime
    )

    return load_specific_session(
        os.path.basename(latest_file)
    )
# =========================================================
# HISTORICAL SESSION MANAGEMENT
# =========================================================

@app.route("/api/sessions/list")
def list_saved_sessions():
    files = glob.glob("gait_*.csv")
    files.sort(key=os.path.getctime, reverse=True)

    return jsonify({
        "sessions": [
            os.path.basename(filename)
            for filename in files
        ]
    })


@app.route("/api/sessions/load/<filename>")
def load_specific_session(filename):
    clean_name = os.path.basename(filename)

    if (
        not clean_name.startswith("gait_")
        or not clean_name.endswith(".csv")
    ):
        return jsonify({"error": "Invalid filename"}), 400

    if not os.path.exists(clean_name):
        return jsonify({"error": "File not found"}), 404

    records = []

    with open(
        clean_name,
        mode="r",
        newline="",
        encoding="utf-8"
    ) as file:

        reader = csv.DictReader(file)

        for row in reader:
            records.append({
                "Time_Sec": optional_float(
                    row.get("Time_Sec")
                ),
                "L_Knee_Angle": optional_float(
                    row.get("L_Knee_Angle")
                ),
                "R_Knee_Angle": optional_float(
                    row.get("R_Knee_Angle")
                ),
                "Knee_SI_Pct": optional_float(
                    row.get("Knee_SI_Pct")
                ),
                "L_Peak_ROM": optional_float(
                    row.get("L_Peak_ROM")
                ),
                "R_Peak_ROM": optional_float(
                    row.get("R_Peak_ROM")
                ),
                "L_State": row.get("L_State", "STANCE"),
                "R_State": row.get("R_State", "STANCE"),
                "Steps": int(
                    optional_float(row.get("Steps")) or 0
                ),
                "Cadence_SPM": optional_float(
                    row.get("Cadence_SPM")
                ),
                "Pose_Visibility": optional_float(
                    row.get("Pose_Visibility")
                ),
                "L_Knee_Lift_Ratio": optional_float(
                    row.get("L_Knee_Lift_Ratio")
                ),
                "R_Knee_Lift_Ratio": optional_float(
                    row.get("R_Knee_Lift_Ratio")
                ),

                # New temporal fields.
                # Older CSV files remain compatible.
                "L_Stance_Duration_Sec": optional_float(
                    row.get("L_Stance_Duration_Sec")
                ),
                "L_Swing_Duration_Sec": optional_float(
                    row.get("L_Swing_Duration_Sec")
                ),
                "L_Stride_Duration_Sec": optional_float(
                    row.get("L_Stride_Duration_Sec")
                ),
                "R_Stance_Duration_Sec": optional_float(
                    row.get("R_Stance_Duration_Sec")
                ),
                "R_Swing_Duration_Sec": optional_float(
                    row.get("R_Swing_Duration_Sec")
                ),
                "R_Stride_Duration_Sec": optional_float(
                    row.get("R_Stride_Duration_Sec")
                ),
                "Double_Support_Duration_Sec": optional_float(
                    row.get("Double_Support_Duration_Sec")
                )
            })

    parts = os.path.splitext(clean_name)[0].split("_")
    name_parts = parts[1:]

    while name_parts and name_parts[-1].isdigit():
        name_parts.pop()

    patient_name = (
        " ".join(name_parts)
        if name_parts
        else "Anonymous"
    )

    return jsonify({
        "patient_name": patient_name,
        "filename": clean_name,
        "records": records
    })


# =========================================================
# FINAL PDF REPORT ENDPOINT
# =========================================================

@app.route("/api/reports/pdf/<filename>")
def download_gait_report(filename):

    clean_name = os.path.basename(filename)

    if (
        clean_name != filename
        or not clean_name.startswith("gait_")
        or not clean_name.endswith(".csv")
    ):
        return jsonify({
            "error": "Invalid session filename"
        }), 400

    if not os.path.isfile(clean_name):
        return jsonify({
            "error": "Session CSV not found"
        }), 404

    try:

        records = []

        with open(
            clean_name,
            mode="r",
            newline="",
            encoding="utf-8"
        ) as file:

            reader = csv.DictReader(file)

            for row in reader:

                records.append({
                    "Time_Sec": optional_float(
                        row.get("Time_Sec")
                    ),
                    "L_Knee_Angle": optional_float(
                        row.get("L_Knee_Angle")
                    ),
                    "R_Knee_Angle": optional_float(
                        row.get("R_Knee_Angle")
                    ),
                    "Knee_SI_Pct": optional_float(
                        row.get("Knee_SI_Pct")
                    ),
                    "L_Peak_ROM": optional_float(
                        row.get("L_Peak_ROM")
                    ),
                    "R_Peak_ROM": optional_float(
                        row.get("R_Peak_ROM")
                    ),
                    "Steps": optional_float(
                        row.get("Steps")
                    ),
                    "Cadence_SPM": optional_float(
                        row.get("Cadence_SPM")
                    ),
                    "Pose_Visibility": optional_float(
                        row.get("Pose_Visibility")
                    )
                })

        if not records:
            return jsonify({
                "error": "Session contains no records"
            }), 400

        parts = os.path.splitext(clean_name)[0].split("_")
        name_parts = parts[1:]

        while name_parts and name_parts[-1].isdigit():
            name_parts.pop()

        patient_name = (
            " ".join(name_parts)
            if name_parts
            else "Anonymous"
        )

        pdf_buffer = generate_gait_pdf(
            clean_name,
            patient_name,
            records
        )

        pdf_filename = (
            os.path.splitext(clean_name)[0]
            + "_Final_Report.pdf"
        )

        return send_file(
            pdf_buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=pdf_filename
        )

    except (ValueError, OSError, TypeError) as error:

        app.logger.exception(
            "AEGIS-GAIT PDF report generation failed"
        )

        return jsonify({
            "error": str(error)
        }), 500

# =========================================================
# GNDD REFERENCE DATASET
# =========================================================

@app.route("/api/reference/gndd")
def get_gndd_reference():
    """
    Return GNDD participant statistics and research-cohort summaries.

    This endpoint does not modify live camera or telemetry state.
    """

    try:
        reference = load_gndd_reference()

        return jsonify({
            "status": "success",
            "dataset": reference["dataset"],
            "version": reference["version"],
            "source": reference["source"],
            "total_metadata_subjects": reference[
                "total_metadata_subjects"
            ],
            "loaded_subjects": reference["loaded_subjects"],
            "missing_subjects": reference["missing_subjects"],
            "groups": reference["groups"],
            "subjects": reference["subjects"]
        })

    except (FileNotFoundError, ValueError, OSError) as error:
        return jsonify({
            "status": "error",
            "message": str(error)
        }), 500


# =========================================================
# APPLICATION ENTRY POINT
# =========================================================

if __name__ == "__main__":

    start_workers()

    try:
        app.run(
            host="127.0.0.1",
            port=5000,
            debug=False,
            threaded=True,
            use_reloader=False
        )

    finally:
        shutdown_event.set()

        with camera_lock:
            if camera is not None:
                camera.release()

        pose.close()

        print("[INFO] AEGIS-GAIT workers stopped.")
