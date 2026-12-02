# Rankyfy - Google Business Reviews Analyzer

A high-performance Chrome Extension (Manifest V3) and Python backend ecosystem designed to extract, analyze, and optimize Google Business reviews with AI-driven insights directly inside Rankyfy.

---

## 🚀 Key Features

1. **Google Maps Business Listing Detection**:
   - Content script observer automatically detects Google Maps listings.
   - Extracts Business Name, Place ID, Google Maps URL, rating, review count, and address.
   - Injects a branded floating badge into Google Maps with one-click analysis.

2. **Dual Operational Modes**:
   - **Mode A: Public Business Analysis**:
     - Analyzes any public business on Google Maps via Google Places API.
     - Retrieves up to 5 most relevant sample reviews permitted by Google Places API.
     - Transparently informs the user that Places API does not provide exhaustive review history.
   - **Mode B: Connected Business Analysis**:
     - Google Business Profile API with OAuth 2.0 authorization.
     - Accesses verified locations the user owns or manages.
     - Full paginated review history retrieval.
     - Direct in-dashboard review reply publishing.

3. **Asynchronous Analysis Pipeline**:
   - Multi-threaded background jobs with real-time progress tracking (`0% -> 100%`).
   - Sentiment classification (Positive, Neutral, Negative).
   - Aspect-based extraction (Customer Service, Wait Time, Pricing & Value, Quality & Taste, Cleanliness & Ambience, Location & Parking).
   - Critical keyword frequency analysis and actionable AI business recommendations.
   - Tailored response templates for 5-star praise, neutral reviews, and constructive critiques.

4. **Rankyfy Web Dashboard**:
   - Modern enterprise dark-mode UI.
   - Interactive KPI cards: Positive sentiment percentage, Star breakdown, Aspect performance tags.
   - Customer review stream with sentiment filters and owner response display.

---

## 📁 Project Architecture

```
google_reviews_ext/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   └── auth.py              # JWT and API Key authentication
│   │   ├── core/
│   │   │   ├── config.py            # System configuration & secrets
│   │   │   └── db.py                # SQLite schema & persistence
│   │   ├── services/
│   │   │   ├── analyzer.py          # NLP & sentiment intelligence engine
│   │   │   ├── google_api.py        # Mode A (Places) & Mode B (GMB OAuth) integrations
│   │   │   └── job_runner.py        # Asynchronous multi-threaded worker
│   │   └── main.py                  # Flask REST endpoints & static hosting
│   └── rankyfy.db                   # SQLite database
├── dashboard/
│   └── public/
│       ├── index.html               # Enterprise dashboard HTML
│       ├── dashboard.css            # Responsive dashboard styles
│       └── dashboard.js             # Real-time metrics renderer & API sync
├── extension/
│   ├── manifest.json                # Chrome Manifest V3 configuration
│   ├── icons/                       # 16px, 32px, 48px, 128px icons
│   ├── scripts/
│   │   ├── config.js                # Extension configuration & storage
│   │   ├── background.js            # MV3 Service Worker & runtime messaging
│   │   └── content.js               # Google Maps DOM observer & badge injection
│   ├── styles/
│   │   └── content.css              # Floating badge styling
│   └── popup/
│       ├── popup.html               # Popup interface with mode selector & progress
│       ├── popup.css                # Rankyfy branded popup stylesheet
│       └── popup.js                 # Mode toggles, polling, & summary cards
└── tests/
    └── test_rankyfy.py              # Automated test suite (100% pass)
```

---

## 🛠️ Setup & Running

### 1. Start Backend & Dashboard Server

```bash
cd /home/rs/projects/google_reviews_ext
export PYTHONPATH=backend
python3 backend/app/main.py
```

The service will start on `http://localhost:5000`:
- **Dashboard UI**: [http://localhost:5000/dashboard](http://localhost:5000/dashboard)
- **API Health**: [http://localhost:5000/api/health](http://localhost:5000/api/health)

### 2. Load the Chrome Extension

1. Open Google Chrome and navigate to `chrome://extensions/`.
2. Enable **Developer mode** (top-right toggle).
3. Click **Load unpacked**.
4. Select the `/home/rs/projects/google_reviews_ext/extension` folder.
5. Navigate to Google Maps (e.g. `https://www.google.com/maps`) and inspect any business. The Rankyfy badge will appear and clicking the extension popup will allow you to analyze reviews in Mode A or Mode B.

### 3. Run Automated Tests

```bash
cd /home/rs/projects/google_reviews_ext
PYTHONPATH=backend python3 tests/test_rankyfy.py
```
