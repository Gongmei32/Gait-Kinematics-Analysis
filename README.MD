# AEGIS-GAIT — Biomechanical Gait Kinematics & Clinical Telemetry Suite

![Version](https://img.shields.io/badge/Version-1.0.0-00e5ff?style=for-the-badge)
![Python](https://img.shields.io/badge/Python-3.10%2B-blue?style=for-the-badge&logo=python)
![Flask](https://img.shields.io/badge/Flask-3.0%2B-black?style=for-the-badge&logo=flask)
![MediaPipe](https://img.shields.io/badge/MediaPipe-Pose-orange?style=for-the-badge)
![Chart.js](https://img.shields.io/badge/Chart.js-4.0%2B-red?style=for-the-badge&logo=chartdotjs)

**AEGIS-GAIT** is a markerless computer-vision-based biomechanical gait analysis and telemetry platform designed to investigate lower-limb movement patterns.

Built using MediaPipe Pose, OpenCV, Flask, and Chart.js, the system processes live video, estimates sagittal-plane lower-limb kinematics, evaluates inter-limb asymmetry using Robinson's Symmetry Index (SI), and generates interactive post-session reports.

---

## 1. System Overview

AEGIS-GAIT integrates computer vision, biomechanical calculations, real-time telemetry, and web-based visualisation into a unified research platform.

### Core capabilities

- Markerless human pose estimation.
- Live camera streaming and camera selection.
- Bilateral knee-angle estimation.
- Dynamic knee Range of Motion (ROM) tracking.
- Robinson's Symmetry Index calculation.
- Gait cadence estimation.
- Interactive biomechanical charts.
- Session recording and historical CSV analysis.
- Rule-based gait-pattern assessment.

---

## 2. System Architecture

The following diagram illustrates the relationship between the camera input, computer-vision processing, biomechanical engine, Flask backend, and browser interface.

```mermaid
flowchart TB
    A["Camera Input<br/>Webcam / External Camera"] --> B["OpenCV<br/>Frame Acquisition"]

    B --> C["Image Processing<br/>Frame Resizing"]
    C --> D["MediaPipe Pose<br/>Landmark Detection"]

    D --> E["Landmark Extraction<br/>Hip / Knee / Ankle"]

    E --> F["Biomechanical Metrics Engine"]

    F --> G["Knee Joint Angles"]
    F --> H["Dynamic ROM"]
    F --> I["Gait Events & Cadence"]
    F --> J["Robinson Symmetry Index"]

    G --> K["Flask Backend"]
    H --> K
    I --> K
    J --> K

    K --> L["MJPEG Video Streaming"]
    K --> M["Telemetry API"]
    K --> N["Session & CSV Storage"]

    L --> O["Web Dashboard"]
    M --> O
    N --> P["Historical Analysis"]

    O --> Q["Chart.js Visualisation"]
    O --> R["Live Clinical Telemetry"]
    P --> S["Kinematic Dossier"]

    style A fill:#102a43,stroke:#00e5ff,color:#fff
    style D fill:#102a43,stroke:#ff9800,color:#fff
    style F fill:#102a43,stroke:#00e5ff,color:#fff
    style K fill:#102a43,stroke:#00e5ff,color:#fff
    style O fill:#102a43,stroke:#00e5ff,color:#fff
```

### Architecture Components

| Layer | Component | Responsibility |
|---|---|---|
| Input | Camera | Captures walking video |
| Vision | OpenCV | Frame acquisition and image processing |
| Pose Estimation | MediaPipe Pose | Extracts body landmarks |
| Biomechanics | Metrics Engine | Calculates joint angles and gait metrics |
| Backend | Flask | API, streaming, and session management |
| Storage | CSV | Stores recorded session data |
| Frontend | HTML, CSS, JavaScript | Interactive dashboard |
| Visualisation | Chart.js | Displays kinematic telemetry |

---

## 3. Real-Time Gait Analysis Pipeline

The processing pipeline converts camera frames into measurable gait-related parameters.

```mermaid
flowchart TD
    A(["Start Application"]) --> B["Select Camera"]
    B --> C["Capture Video Frame"]
    C --> D["Preprocess Frame"]
    D --> E["MediaPipe Pose Estimation"]

    E --> F{"Valid Landmarks?"}

    F -- No --> C
    F -- Yes --> G["Extract Bilateral Landmarks"]

    G --> H["Calculate Knee Joint Angles"]
    H --> I["Track Knee Flexion / Extension"]
    I --> J["Estimate Gait Events"]

    J --> K["Calculate ROM and Cadence"]
    K --> L["Calculate Symmetry Index"]

    L --> M["Update Telemetry"]
    M --> N["Render Skeletal Overlay"]
    N --> O["Update Dashboard"]

    O --> P{"Continue Analysis?"}
    P -- Yes --> C
    P -- No --> Q(["Stop Analysis"])

    style A fill:#102a43,stroke:#00e5ff,color:#fff
    style E fill:#102a43,stroke:#ff9800,color:#fff
    style H fill:#102a43,stroke:#00e5ff,color:#fff
    style L fill:#102a43,stroke:#00e5ff,color:#fff
    style Q fill:#102a43,stroke:#ff5252,color:#fff
```

##### Mathematical Formulation

### 1. Knee Joint Angle

The knee angle is calculated using three body landmarks: hip (A), knee (B), and ankle (C).

$$
\theta = \cos^{-1}\left(
\frac{(A-B)\cdot(C-B)}
{\|A-B\|\|C-B\|}
\right)
$$

### 2. Range of Motion (ROM)

ROM represents the difference between the maximum and minimum joint angles during the observation period.

$$
ROM = \theta_{\max} - \theta_{\min}
$$

### 3. Symmetry Index (SI)

The symmetry index measures the percentage difference between the left and right measurements.

$$
SI(\%) =
\frac{|X_L-X_R|}
{\frac{X_L+X_R}{2}}
\times 100
$$

Where:
- \(X_L\) = Left-side measurement
- \(X_R\) = Right-side measurement

### 4. Cadence

Cadence represents the number of steps taken per minute.

$$
Cadence =
\frac{N_{\text{steps}}}{T_{\text{seconds}}}
\times 60
$$

Where:
- \(N_{\text{steps}}\) = Number of detected steps
- \(T_{\text{seconds}}\) = Observation duration in seconds


## 4. Session Recording and Historical Analysis

AEGIS-GAIT supports session-based data collection and historical visualisation.

```mermaid
flowchart TD
    A["Live Gait Analysis"] --> B["Start Recording"]
    B --> C["Collect Biomechanical Telemetry"]
    C --> D["Append Session Measurements"]
    D --> E{"Recording Active?"}

    E -- Yes --> C
    E -- No --> F["Stop Recording"]

    F --> G["Save Session CSV"]
    G --> H["Historical Session Selector"]
    H --> I["Load Selected CSV"]
    I --> J["Parse Historical Measurements"]
    J --> K["Generate Kinematic Charts"]
    K --> L["Post-Session Dossier"]

    style A fill:#102a43,stroke:#00e5ff,color:#fff
    style G fill:#102a43,stroke:#00e5ff,color:#fff
    style L fill:#102a43,stroke:#00e5ff,color:#fff
```

### Dashboard Capabilities

- Live video and skeletal landmark visualisation.
- Bilateral knee-angle telemetry.
- Left and right ROM measurements.
- Symmetry Index monitoring.
- Cadence monitoring.
- Interactive kinematic charts.
- Session recording and reset controls.
- Historical CSV session selection.

---

## 5. Technology Stack

| Component | Technology |
|---|---|
| Programming Language | Python |
| Web Framework | Flask |
| Pose Estimation | MediaPipe Pose |
| Computer Vision | OpenCV |
| Numerical Processing | NumPy |
| Data Processing | pandas |
| Interactive Charts | Chart.js |
| Frontend | HTML, CSS, JavaScript |
| Video Streaming | MJPEG |
| Data Storage | CSV |

---

## 6. Project Structure

```text
Gait-Kinematics-Analysis/
│
├── static/
│   ├── css/
│   │   └── hud.css
│   │
│   └── js/
│       ├── telemetry.js
│       └── dossier.js
│
├── templates/
│   └── index.html
│
├── server.py
├── app.py
├── visualize.py
├── requirements.txt
├── README.MD
├── image.png
└── image-1.png
```

---

## 7. Installation and Setup

### Prerequisites

- Python 3.10 or later
- pip
- Webcam or compatible external camera
- Git

### Clone Repository

```bash
git clone https://github.com/Gongmei32/Gait-Kinematics-Analysis.git
```

### Navigate to Project

```bash
cd Gait-Kinematics-Analysis
```

### Create Virtual Environment

```bash
python -m venv venv
```

### Activate Environment (Windows PowerShell)

```powershell
.\venv\Scripts\Activate.ps1
```

### Install Dependencies

```bash
pip install -r requirements.txt
```

### Run Application

```bash
python server.py
```

Open:

```text
http://127.0.0.1:5000/
```

---

## 8. Research Scope and Limitations

AEGIS-GAIT is a research-oriented framework focused on markerless two-dimensional gait kinematics.

Current research scope:

- Lower-limb pose estimation.
- Sagittal-plane knee-angle measurements.
- Gait-related temporal metrics.
- Bilateral asymmetry analysis.
- Session-based telemetry and visualisation.

Monocular video measurements are affected by camera placement, perspective distortion, occlusion, landmark visibility, and movement outside the image plane.

The system's rule-based gait-pattern assessments are research indicators and must not be interpreted as validated medical diagnoses.

Further validation against reference measurement systems is necessary before making clinical accuracy claims.

---

## 9. Future Research Directions

- Improved biomechanical measurement reliability.
- Gait-cycle normalisation.
- Reference-based joint-angle validation.
- Improved gait-event detection.
- Three-dimensional kinematic modelling.
- Machine-learning-based gait-pattern classification.

---

## 10. Project Information

| Field | Details |
|---|---|
| Project | AEGIS-GAIT |
| Research Area | Artificial Intelligence and Computer Vision |
| Application Domain | Biomechanical Gait Analysis |
| Institution | NIELIT Imphal, Manipur, India |
| Programme | M.Tech in Artificial Intelligence |

**GitHub Repository:** [Gait-Kinematics-Analysis](https://github.com/Gongmei32/Gait-Kinematics-Analysis)

---

*AEGIS-GAIT — Markerless Biomechanical Intelligence Through Computer Vision.*
