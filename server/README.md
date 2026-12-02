# Independent Google Maps Review Collector — Backend & Sync Architecture

Completely standalone backend server (independent of RankyFy) with JWT authentication, refresh token rotation, user isolation, idempotent batch ingestion, SSE live streaming, and CSV/JSON exports.

## Local Setup

1. Configure environment variables:
   ```bash
   cd server
   cp .env.example .env
   ```
   Edit `.env` and set a strong `JWT_SECRET_KEY`.

2. Install dependencies (if using a fresh virtualenv):
   ```bash
   pip install -r requirements.txt
   ```

3. Run the server locally:
   ```bash
   PYTHONPATH=app python3 app/main.py
   ```
   - API Base URL: `http://localhost:8000`
   - Dashboard UI: `http://localhost:8000/dashboard`
   - Health Check: `GET http://localhost:8000/api/health`

4. Configure the Chrome Extension:
   - Load `extension/` as an unpacked extension in `chrome://extensions`.
   - Open the Extension **Options** page (right-click extension icon → **Options**, or click the header status pill in the popup).
   - Set **Backend API Base URL** to `http://localhost:8000` (or your production domain) and click **Save & Test Connection**.
   - Sign in or create an account to activate batch syncing and remote job execution.

5. Run automated server tests:
   ```bash
   python3 -m unittest server/tests/test_server.py -v
   ```

## Production Deployment

1. **Database**: Set `DATABASE_URL=postgresql://user:pass@db-host:5432/reviews_collector` in `.env`.
2. **Secrets & CORS**:
   - Generate `JWT_SECRET_KEY`: `python3 -c "import secrets; print(secrets.token_hex(48))"`
   - Set `ALLOWED_ORIGINS=https://your-server-domain.com,chrome-extension://<YOUR_PUBLISHED_EXTENSION_ID>`
   - Set `FLASK_DEBUG=false`
3. **WSGI Application Server (Gunicorn with worker threads for SSE)**:
   ```bash
   cd server
   PYTHONPATH=. gunicorn --workers 2 --threads 8 --bind 127.0.0.1:8000 "app.main:app"
   ```
4. **HTTPS Reverse Proxy (Nginx)**:
   Terminate TLS at Nginx with Let's Encrypt (`API_BASE_URL=https://your-server-domain.com`) and disable proxy buffering for SSE (`/api/reviews/stream/`):
   ```nginx
   server {
       listen 443 ssl http2;
       server_name your-server-domain.com;

       location / {
           proxy_pass http://127.0.0.1:8000;
           proxy_set_header Host $host;
           proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
           proxy_set_header X-Forwarded-Proto $scheme;
           proxy_buffering off;
           proxy_read_timeout 3600s;
       }
   }
   ```
