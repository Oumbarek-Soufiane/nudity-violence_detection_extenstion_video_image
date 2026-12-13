# Real Time Nudity & Violence Detection_image_video

[![Tests](https://github.com/Oumbarek-Soufiane/nudity-violence_detection_extenstion_video_image/actions/workflows/tests.yml/badge.svg)](https://github.com/Oumbarek-Soufiane/nudity-violence_detection_extenstion_video_image/actions/workflows/tests.yml) [![Moderation service](https://github.com/Oumbarek-Soufiane/nudity-violence_detection_extenstion_video_image/actions/workflows/moderation-service.yml/badge.svg)](https://github.com/Oumbarek-Soufiane/nudity-violence_detection_extenstion_video_image/actions/workflows/moderation-service.yml)

This project is a Chrome Extension designed to protect teenagers by detecting and filtering nudity and violence in real-time while browsing the web. It utilizes the **Gemini 3 Flash Preview API** for high-speed, accurate image analysis.

## 📂 Project Structure

* **frontend/**: The React application for the extension UI (popup) and the content scripts.
* **backend/**: The Node.js server that acts as a secure bridge to handle API requests to Gemini.

---

## 🧠 AI moderation service

The [`moderation-service/`](moderation-service) folder rebuilds the back end as a production-style inference service:
open-source models (NudeNet + CLIP) on CPU, a shared Redis cache, request coalescing, dynamic micro-batching
with back-pressure, Gemini only for uncertain images, Prometheus metrics, a live dashboard, Docker and Kubernetes.
Measured in CI on 200 everyday photos: **2× throughput from batching, 33 ms median latency for repeat images,
and 84% of images decided without a paid API call.** Details and limits in its [README](moderation-service/README.md).

---

## ✅ Testing

Every push and pull request runs the automated test suite on GitHub Actions (see the badge above). Gemini, the network and the file system are mocked, so the tests are fast, free and need no API key.

| Suite | Tests | What it checks |
|---|---|---|
| Backend API — `backend/__tests__/server.test.js` | 13 | Health check, image verdicts, text moderation (severity levels, whole-word matching), full-video upload → processing → verdict, missing file and failed processing |
| Rate limiting — `backend/__tests__/rateLimit.test.js` | 2 | 30 requests/minute per client, reset after one minute |
| Extension popup — `frontend/src/App.test.js` | 9 | Parental PIN setup and validation, PIN-protected pause, cancel, resume, counters from `chrome.storage` |

**24 tests in total.** Run them locally:

```bash
cd backend && npm install && npm test
cd ../frontend && npm install && npm test -- --watchAll=false
```

---

## 🚀 Getting Started

Follow these steps to set up the project locally.

### 1. Backend Setup (API Server)

The backend handles communication with the Gemini API. You must install **Express** and **CORS**.

1.  Open your terminal and navigate to the backend folder:
    ```bash
    cd backend
    ```

2.  Install the required dependencies:
    ```bash
    npm install express cors dotenv
    ```

3.  Start the server:
    ```bash
    npm run start
    # OR if you haven't defined a script:
    node server.js
    ```

### 2. Frontend Setup (React Extension)

Open a **new** terminal window for the frontend.

1.  Navigate to the frontend folder:
    ```bash
    cd frontend
    ```

2.  Install the core React dependencies & tailwinhd css:
    ```bash
    npm install
    npm install -D tailwindcss@3.4.17 postcss@8.4.33 autoprefixer@10.4.17
    ```

3.  Install the required icon library:
    ```bash
    npm install lucide-react
    ```

---

## 🛠️ Running and Building

### Development Mode (Browser View)
Runs the app in the development mode.
```bash
cd frontend
npm start

Open [http://localhost:3000](http://localhost:3000) to view the popup UI in your browser.

### Build for Chrome (Required for Extension)
To compile the React code into static files that Chrome can understand as an extension:

```bash
cd frontend
npm run build

This command creates a build folder inside frontend/. This folder contains the final extension files.

📦 How to Load in Chrome
Open Google Chrome and navigate to chrome://extensions/.

Toggle Developer mode (top right corner) to ON.

Click the Load unpacked button.

Select the frontend/build folder you just created (do not select the public or src folder).

The extension (with your custom Shield Icon) should now appear in your toolbar!

🔑 Environment Variables
To make the detection work, you need a valid Gemini API key.

Create a file named .env inside the backend/ directory.

Add your API Key:

Extrait de code
GEMINI_API_KEY=your_actual_api_key_here
PORT=3001

## 3. Test the extension
**Open the test.html in order to  test the extension**
