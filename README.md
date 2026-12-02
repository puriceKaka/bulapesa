# Bulapesa Medical Centre

The application stack is React + JavaScript + Vite, a Python API, and PostgreSQL.

## Start locally

1. Copy `.env.example` to `.env`, create the PostgreSQL database, and fill in `DATABASE_URL`.
2. Set a long random `JWT_SECRET` in `.env`. For Google sign-in, create a Google OAuth Web client ID, set it as both `GOOGLE_CLIENT_ID` and `VITE_GOOGLE_CLIENT_ID`, and add `http://localhost:5173` as an authorized JavaScript origin in Google Cloud.
3. Install backend dependencies with `python -m pip install -r requirements.txt`.
4. Start the Python API with `python server.py`.
5. In another terminal, run `npm install` and `npm run dev`, then open the Vite URL.

The sign-in page is served locally and remains available offline. Google sign-in and clinic data require network access. For offline app-shell support after installation, build and serve the production frontend with `npm run build` and `python server.py`; the service worker caches the sign-in shell and assets, while API data remains online-only.

The API creates its tables on startup. Users can create an account with their name, email, and password, sign in with those details or Google, and request a password reset. Configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, and `SMTP_FROM` to send reset links. Use the same Google OAuth client ID in both environment variables.

## Temporary Vercel preview without a database

For a read-only reviewer preview, set `DEMO_MODE=true`, `TEST_ADMIN_EMAIL`, `TEST_ADMIN_PASSWORD`, `TEST_ADMIN_NAME`, and a long random `JWT_SECRET` in the Vercel server environment. Set `VITE_DEMO_MODE=true` and `VITE_DEMO_ADMIN_EMAIL` for the frontend build. Keep the password and JWT secret in Vercel environment settings only; do not commit them. The preview login uses a single configured account and returns an empty sample workspace. Data changes, registration, Google sign-in, and password recovery are disabled until a database is connected. Remove demo mode and rotate the preview credentials before real clinic use.
