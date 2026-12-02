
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

app = Flask(__name__)

# =========================================================
# PERFORMANCE CONFIGURATION
# =========================================================

CAMERA_INDEXES = [1, 2, 3, 0]
CAMERA_WIDTH = 1280
CAMERA_HEIGHT = 720

# MediaPipe receives a smaller frame to reduce CPU workload.
PROCESS_WIDTH = 640
PROCESS_HEIGHT = 360

# Pose inference is deliberately capped independently of
# camera capture and browser streaming.
TARGET_INFERENCE_FPS = 15.0
TARGET_STREAM_FPS = 25.0

JPEG_QUALITY = 75
VISIBILITY_THRESHOLD = 0.35

MIN_STEP_INTERVAL = 0.35
MAX_STEP_INTERVAL = 3.5

INFERENCE_INTERVAL = 1.0 / TARGET_INFERENCE_FPS
STREAM_INTERVAL = 1.0 / TARGET_STREAM_FPS

# =========================================================
# SHARED STATE AND THREAD SYNCHRONISATION
# =========================================================

camera = None

frame_lock = threading.Lock()
telemetry_lock = threading.Lock()
session_lock = threading.Lock()
jpeg_lock = threading.Lock()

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
    "is_recording": False
}

active_session_log = []

start_session_time = time.time()
last_step_time = 0.0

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
camera_lock = threading.Lock()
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

    data = request.get_json(silent=True) or {}
    index = data.get("index")

    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index <= 7:
        return jsonify({"error": "Invalid camera index"}), 400

    new_camera = open_camera(index)

    if new_camera is None:
        return jsonify({"error": "Camera could not be opened"}), 400

    with camera_lock:
        old_camera = camera
        camera = new_camera

    if old_camera is not None:
        old_camera.release()

    with frame_lock:
        global latest_raw_frame, latest_raw_sequence
        latest_raw_frame = None
        latest_raw_sequence += 1

    with jpeg_lock:
        global latest_jpeg, latest_jpeg_sequence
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

        if camera is None or not camera.isOpened():
            time.sleep(0.2)
            continue

        with camera_lock:
            current_camera = camera

        if current_camera is None:
            time.sleep(0.1)
            continue

        success, frame = current_camera.read()

        if not success or frame is None:
            time.sleep(0.01)
            continue

        # Resize once, immediately after capture.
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

        # MediaPipe expects RGB input.
        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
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

            # Check all six landmarks because the hip is also
            # required for knee-angle computation.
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

                # Convert normalised coordinates to pixels.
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

                    # Left leg state transition
                    if (
                        left_angle < 135.0
                        and telemetry_state["l_state"] == "STANCE"
                    ):
                        telemetry_state["l_state"] = "SWING"

                    elif (
                        left_angle >= 160.0
                        and telemetry_state["l_state"] == "SWING"
                    ):
                        telemetry_state["l_state"] = "STANCE"

                        if (
                            current_time - last_step_time
                            >= MIN_STEP_INTERVAL
                        ):
                            telemetry_state["step_count"] += 1
                            step_triggered = True

                    # Right leg state transition
                    if (
                        right_angle < 135.0
                        and telemetry_state["r_state"] == "STANCE"
                    ):
                        telemetry_state["r_state"] = "SWING"

                    elif (
                        right_angle >= 160.0
                        and telemetry_state["r_state"] == "SWING"
                    ):
                        telemetry_state["r_state"] = "STANCE"

                        if (
                            current_time - last_step_time
                            >= MIN_STEP_INTERVAL
                        ):
                            telemetry_state["step_count"] += 1
                            step_triggered = True

                    if step_triggered:

                        if last_step_time > 0.0:
                            interval = current_time - last_step_time

                            if (
                                MIN_STEP_INTERVAL
                                <= interval
                                <= MAX_STEP_INTERVAL
                            ):
                                spm = 60.0 / interval

                                old_cadence = telemetry_state[
                                    "cadence_spm"
                                ]

                                telemetry_state["cadence_spm"] = (
                                    0.6 * old_cadence + 0.4 * spm
                                    if old_cadence > 0
                                    else spm
                                )

                        last_step_time = current_time

                    left_state = telemetry_state["l_state"]
                    right_state = telemetry_state["r_state"]

                    recording = telemetry_state["is_recording"]

                    left_peak_rom = telemetry_state["l_peak_rom"]
                    right_peak_rom = telemetry_state["r_peak_rom"]

                    step_count = telemetry_state["step_count"]
                    cadence = telemetry_state["cadence_spm"]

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

                if recording:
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
                        "Cadence_SPM": round(cadence, 1)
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

        # Inference performance measurement.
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
                "legs_visible": legs_visible
            })

        # Encode only once per processed frame.
        encode_success, encoded = cv2.imencode(
            ".jpg",
            frame,
            [
                cv2.IMWRITE_JPEG_QUALITY,
                JPEG_QUALITY
            ]
        )

        if encode_success:
            global latest_jpeg
            global latest_jpeg_sequence

            with jpeg_lock:
                latest_jpeg = encoded.tobytes()
                latest_jpeg_sequence = sequence

        # Cap inference rate without delaying camera capture.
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


@app.route("/api/reset", methods=["POST"])
def reset_all_telemetry():
    global active_session_log
    global start_session_time
    global last_step_time

    # Stop any active recording.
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
            "is_recording": False
        })

    # Clear the current session data.
    with session_lock:
        active_session_log.clear()

    start_session_time = time.time()
    last_step_time = 0.0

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
            "is_recording": True
        })

    start_session_time = time.time()
    last_step_time = 0.0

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

    return jsonify({
        "patient_name": patient_name,
        "records": records
    })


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

    if not clean_name.startswith("gait_") or not clean_name.endswith(".csv"):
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
                "Time_Sec": float(row.get("Time_Sec", 0.0)),
                "L_Knee_Angle": float(row.get("L_Knee_Angle", 0.0)),
                "R_Knee_Angle": float(row.get("R_Knee_Angle", 0.0)),
                "Knee_SI_Pct": float(row.get("Knee_SI_Pct", 0.0)),
                "L_Peak_ROM": float(row.get("L_Peak_ROM", 0.0)),
                "R_Peak_ROM": float(row.get("R_Peak_ROM", 0.0)),
                "L_State": row.get("L_State", "STANCE"),
                "R_State": row.get("R_State", "STANCE"),
                "Steps": int(row.get("Steps", 0)),
                "Cadence_SPM": float(row.get("Cadence_SPM", 0.0))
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

        if camera is not None:
            camera.release()

        pose.close()

        print("[INFO] AEGIS-GAIT workers stopped.")
