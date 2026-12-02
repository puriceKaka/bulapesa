from __future__ import annotations

import json
import base64
import hashlib
import hmac
import logging
import mimetypes
import os
import re
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from datetime import datetime, timedelta, timezone
import psycopg
import jwt
from argon2 import PasswordHasher
from psycopg.rows import dict_row
from dotenv import load_dotenv
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/bulapesa")
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
JWT_SECRET = os.environ.get("JWT_SECRET", "")
DEMO_MODE = os.environ.get("DEMO_MODE", "").lower() in ("1", "true", "yes")
TEST_ADMIN_EMAIL = os.environ.get("TEST_ADMIN_EMAIL", "").strip().lower()
TEST_ADMIN_PASSWORD = os.environ.get("TEST_ADMIN_PASSWORD", "")
TEST_ADMIN_NAME = os.environ.get("TEST_ADMIN_NAME", "Test Pharmacist")
password_hasher = PasswordHasher()


def demo_bootstrap():
    return {
        "products": [], "customers": [], "sales": [], "appointments": [],
        "settings": {"business_name": "BULAPESA MEDICAL CENTRE LTD.", "tagline": "YOUR HEALTH IS OUR INSPIRATION.", "phone": "", "address": "", "cashier_name": TEST_ADMIN_NAME, "demo_mode": "true"},
        "metrics": {"total_sales_count": 0, "total_revenue": 0, "sales_count": 0, "revenue": 0, "low_stock": 0, "products_count": 0},
        "account": {"id": "demo-admin", "email": TEST_ADMIN_EMAIL, "full_name": TEST_ADMIN_NAME, "profile_picture": "", "theme": "light"}
    }


def connect():
    return PostgresConnection(psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=2))


class PostgresCursor:
    def __init__(self, cursor):
        self.cursor = cursor
        self.lastrowid = None

    def execute(self, sql, params=()):
        sql = sql.replace("?", "%s")
        if sql.lstrip().upper().startswith("INSERT OR IGNORE"):
            sql = sql.replace("INSERT OR IGNORE", "INSERT", 1).rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        elif re.match(r"\s*INSERT\s+INTO\s+(customers|products|appointments|sales|users)\b", sql, re.I) and "RETURNING" not in sql.upper():
            sql = sql.rstrip().rstrip(";") + " RETURNING id"
        self.cursor.execute(sql, params)
        if "RETURNING id" in sql.upper():
            row = self.cursor.fetchone()
            self.lastrowid = row["id"] if row else None
        return self

    def fetchone(self): return self.cursor.fetchone()
    def fetchall(self): return self.cursor.fetchall()
    def __iter__(self): return iter(self.cursor)


class PostgresConnection:
    def __init__(self, conn): self.conn = conn
    def execute(self, sql, params=()): return PostgresCursor(self.conn.cursor()).execute(sql, params)
    def executescript(self, script):
        for statement in script.split(";"):
            if statement.strip(): self.execute(statement)
    def __enter__(self): self.conn.__enter__(); return self
    def __exit__(self, *exc): return self.conn.__exit__(*exc)


def initialize():
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS customers (
          id SERIAL PRIMARY KEY, name TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS products (
          id SERIAL PRIMARY KEY, name TEXT NOT NULL, brand TEXT NOT NULL DEFAULT '', sku TEXT NOT NULL DEFAULT '',
          category TEXT NOT NULL DEFAULT 'Medicine', unit_price INTEGER NOT NULL CHECK(unit_price >= 0),
          stock INTEGER NOT NULL DEFAULT 0 CHECK(stock >= 0), reorder_level INTEGER NOT NULL DEFAULT 10,
          active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS products_sku_unique ON products(sku) WHERE sku <> '';
        CREATE TABLE IF NOT EXISTS sales (
          id SERIAL PRIMARY KEY, receipt_no TEXT UNIQUE, customer_id INTEGER REFERENCES customers(id),
          idempotency_key TEXT UNIQUE,
          cashier TEXT NOT NULL, subtotal INTEGER NOT NULL, discount INTEGER NOT NULL DEFAULT 0,
          total INTEGER NOT NULL, amount_paid INTEGER NOT NULL DEFAULT 0, payment_method TEXT NOT NULL DEFAULT '',
          payment_reference TEXT NOT NULL DEFAULT '', payment_confirmed INTEGER NOT NULL DEFAULT 0,
          status TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sale_items (
          id SERIAL PRIMARY KEY, sale_id INTEGER NOT NULL REFERENCES sales(id), product_id INTEGER NOT NULL REFERENCES products(id),
          medicine_name TEXT NOT NULL, brand TEXT NOT NULL DEFAULT '', quantity INTEGER NOT NULL CHECK(quantity > 0),
          unit_price INTEGER NOT NULL, line_total INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stock_movements (
          id SERIAL PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id), sale_id INTEGER REFERENCES sales(id),
          delta INTEGER NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS payment_records (
          id SERIAL PRIMARY KEY, sale_id INTEGER NOT NULL REFERENCES sales(id), amount INTEGER NOT NULL,
          method TEXT NOT NULL DEFAULT '', reference TEXT NOT NULL DEFAULT '', confirmed INTEGER NOT NULL DEFAULT 0,
          recorded_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS appointments (
          id SERIAL PRIMARY KEY, patient_name TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '',
          appointment_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Scheduled', created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS users (
          id SERIAL PRIMARY KEY, email TEXT NOT NULL UNIQUE, full_name TEXT NOT NULL,
          password_hash TEXT NOT NULL, profile_picture TEXT NOT NULL DEFAULT '', theme TEXT NOT NULL DEFAULT 'light', created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS password_reset_tokens (
          token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          expires_at TIMESTAMPTZ NOT NULL, used_at TIMESTAMPTZ
        );
        CREATE TABLE IF NOT EXISTS email_change_tokens (
          token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          new_email TEXT NOT NULL, expires_at TIMESTAMPTZ NOT NULL, used_at TIMESTAMPTZ
        );
        CREATE TABLE IF NOT EXISTS auth_login_attempts (
          email TEXT PRIMARY KEY, failed_attempts INTEGER NOT NULL DEFAULT 0,
          locked_until TIMESTAMPTZ, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        INSERT OR IGNORE INTO settings(key,value) VALUES
          ('business_name','BULAPESA MEDICAL CENTRE LTD.'),('tagline','YOUR HEALTH IS OUR INSPIRATION.'),
          ('phone',''),('address',''),('cashier_name','Pharmacist');
        """)
        db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_picture TEXT NOT NULL DEFAULT ''")
        db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS theme TEXT NOT NULL DEFAULT 'light'")


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def normalize_email(value):
    email = str(value or "")
    if any(character.isspace() for character in email):
        raise ValueError("Email addresses cannot contain spaces.")
    email = email.lower()
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise ValueError("Enter a valid email address.")
    return email


def money(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError("Amounts must be whole Kenyan shillings.")
    if n < 0:
        raise ValueError("Amounts cannot be negative.")
    return n


def validate_password(password):
    if len(password) < 10:
        raise ValueError("Use at least 10 characters in your password.")
    if len(password) > 128:
        raise ValueError("Passwords must be 128 characters or fewer.")
    if re.search(r"\s", password):
        raise ValueError("Do not use spaces in your password.")
    if not re.search(r"[A-Z]", password) or not re.search(r"[a-z]", password):
        raise ValueError("Include both uppercase and lowercase letters in your password.")
    if not re.search(r"\d", password):
        raise ValueError("Include at least one number in your password.")
    if not re.search(r"[^A-Za-z0-9\s]", password):
        raise ValueError("Include at least one special character in your password.")


def validate_profile_picture(value):
    if not value:
        return ""
    match = re.fullmatch(r"data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=]+)", str(value))
    if not match:
        raise ValueError("Choose a PNG, JPEG, or WebP profile picture.")
    try:
        content = base64.b64decode(match.group(2), validate=True)
    except Exception:
        raise ValueError("The profile picture could not be read.")
    if not content or len(content) > 1024 * 1024:
        raise ValueError("Profile pictures must be smaller than 1 MB.")
    mime = match.group(1)
    valid_signature = (mime == "image/png" and content.startswith(b"\x89PNG\r\n\x1a\n")) or (mime == "image/jpeg" and content.startswith(b"\xff\xd8\xff")) or (mime == "image/webp" and content.startswith(b"RIFF") and content[8:12] == b"WEBP")
    if not valid_signature:
        raise ValueError("The selected file is not a valid supported image.")
    return value


def make_session(user):
    if not JWT_SECRET:
        raise ValueError("Sign-in is temporarily unavailable. Please try again later.")
    now_utc = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(user["id"]), "email": user["email"], "iat": now_utc, "exp": now_utc + timedelta(hours=8)}, JWT_SECRET, algorithm="HS256")


def send_reset_email(email, token):
    host = os.environ.get("SMTP_HOST", "")
    if not host:
        return False
    port = int(os.environ.get("SMTP_PORT", "587"))
    sender = os.environ.get("SMTP_FROM", os.environ.get("SMTP_USER", ""))
    message = EmailMessage()
    message["Subject"] = "Reset your Bulapesa workspace password"
    message["From"] = sender
    message["To"] = email
    reset_url = f"{os.environ.get('PUBLIC_APP_URL', 'http://localhost:5173').rstrip('/')}?reset={token}"
    message.set_content(f"Use this one-time link to reset your Bulapesa password. It expires in one hour.\n\n{reset_url}\n\nIf you did not request this, ignore this email.")
    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=context, timeout=15) as smtp:
            if os.environ.get("SMTP_USER"): smtp.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.starttls(context=context)
            if os.environ.get("SMTP_USER"): smtp.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            smtp.send_message(message)
    return True


def send_email_change_email(email, token):
    host = os.environ.get("SMTP_HOST", "")
    if not host:
        return False
    port = int(os.environ.get("SMTP_PORT", "587"))
    sender = os.environ.get("SMTP_FROM", os.environ.get("SMTP_USER", ""))
    message = EmailMessage()
    message["Subject"] = "Confirm your Bulapesa email change"
    message["From"] = sender
    message["To"] = email
    confirm_url = f"{os.environ.get('PUBLIC_APP_URL', 'http://localhost:5173').rstrip('/')}?confirm_email_change={token}"
    message.set_content(f"Confirm this email address for your Bulapesa workspace. This one-time link expires in one hour.\n\n{confirm_url}\n\nIf you did not request this change, ignore this email.")
    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=context, timeout=15) as smtp:
            if os.environ.get("SMTP_USER"): smtp.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.starttls(context=context)
            if os.environ.get("SMTP_USER"): smtp.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            smtp.send_message(message)
    return True


def sale_details(db, sale_id):
    sale = db.execute("""SELECT s.*, c.name customer_name, c.phone customer_phone
      FROM sales s LEFT JOIN customers c ON c.id=s.customer_id WHERE s.id=?""", (sale_id,)).fetchone()
    if not sale:
        return None
    result = dict(sale)
    result["items"] = [dict(row) for row in db.execute("SELECT * FROM sale_items WHERE sale_id=? ORDER BY id", (sale_id,))]
    result["balance"] = max(0, result["total"] - result["amount_paid"])
    result["customer_name"] = result["customer_name"] or "Walk-in Customer"
    return result


class Handler(BaseHTTPRequestHandler):
    server_version = "BulapesaPOS/1.0"

    def log_message(self, *_):
        pass

    def send_json(self, value, status=200):
        body = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        length = min(int(self.headers.get("Content-Length", 0)), 2_000_000)
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("Invalid request. Check the submitted information and try again.")

    def google_identity(self, credential):
        if not GOOGLE_CLIENT_ID:
            raise ValueError("Google sign-in is currently unavailable. Please use email and password.")
        claims = id_token.verify_oauth2_token(credential, google_requests.Request(), GOOGLE_CLIENT_ID)
        if not claims.get("email_verified") or not claims.get("sub"):
            raise ValueError("Use a verified Google account to sign in.")
        return claims

    def session_claims(self):
        authorization = self.headers.get("Authorization", "")
        if not JWT_SECRET or not authorization.startswith("Bearer "):
            return None
        try:
            claims = jwt.decode(authorization[7:].strip(), JWT_SECRET, algorithms=["HS256"])
            return claims if claims.get("sub") and claims.get("email") else None
        except Exception:
            return None

    def is_authenticated(self):
        return self.session_claims() is not None

    def do_GET(self):
        path = urlparse(self.path).path.removesuffix(".py")
        if path.startswith("/api/") and not self.is_authenticated():
            self.send_json({"error": "Sign in to access the clinic workspace."}, 401)
            return
        if DEMO_MODE and path.startswith("/api/"):
            if path == "/api/bootstrap":
                self.send_json(demo_bootstrap()); return
            if path == "/api/appointments":
                self.send_json([]); return
            self.send_json({"error": "This testing preview is read-only and has no database connected."}, 403)
            return
        if not path.startswith("/api/"):
            if path in ("/", "/index.html"):
                index = ROOT / "dist" / "index.html"
                if not index.exists():
                    self.send_error(503, "Build the Vite frontend with npm run build first."); return
                body = index.read_bytes()
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
            static_root = (ROOT / "dist").resolve()
            static_path = (static_root / path.lstrip("/")).resolve()
            if static_path.is_relative_to(static_root) and static_path.is_file():
                body = static_path.read_bytes()
                self.send_response(200); self.send_header("Content-Type", mimetypes.guess_type(static_path.name)[0] or "application/octet-stream"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
            self.send_error(404)
            return
        try:
            with connect() as db:
                if path == "/api/bootstrap":
                    products = [dict(row) for row in db.execute("SELECT * FROM products WHERE active=1 ORDER BY name")]
                    customers = [dict(row) for row in db.execute("SELECT * FROM customers ORDER BY name")]
                    sales = [dict(row) for row in db.execute("""SELECT s.*, COALESCE(c.name,'Walk-in Customer') customer_name FROM sales s
                      LEFT JOIN customers c ON c.id=s.customer_id ORDER BY s.id DESC LIMIT 100""")]
                    settings = dict(db.execute("SELECT key,value FROM settings"))
                    today = datetime.now().astimezone().date().isoformat()
                    metrics = dict(db.execute("SELECT COUNT(*) total_sales_count, COALESCE(SUM(total),0) total_revenue, COALESCE(SUM(CASE WHEN date(created_at)=date(?) THEN 1 ELSE 0 END),0) sales_count, COALESCE(SUM(CASE WHEN date(created_at)=date(?) THEN total ELSE 0 END),0) revenue FROM sales", (today, today)).fetchone())
                    metrics["low_stock"] = db.execute("SELECT COUNT(*) FROM products WHERE active=1 AND stock<=reorder_level").fetchone()["count"]
                    metrics["products_count"] = len(products)
                    claims = self.session_claims()
                    account = db.execute("SELECT id,email,full_name,profile_picture,theme FROM users WHERE id=?", (int(claims["sub"]),)).fetchone()
                    if not account:
                        self.send_json({"error": "Sign in to access the clinic workspace."}, 401); return
                    self.send_json({"products": products, "customers": customers, "sales": sales, "settings": settings, "metrics": metrics, "account": dict(account)})
                    return
                if path == "/api/appointments":
                    self.send_json([dict(r) for r in db.execute("SELECT * FROM appointments ORDER BY appointment_at DESC LIMIT 100")]); return
                match = re.fullmatch(r"/api/sales/(\d+)", path)
                if match:
                    data = sale_details(db, int(match.group(1)))
                    self.send_json(data, 200 if data else 404); return
                match = re.fullmatch(r"/api/sales/(\d+)/receipt\.pdf", path)
                if match:
                    data = sale_details(db, int(match.group(1)))
                    if not data:
                        self.send_error(404); return
                    self.send_pdf(make_receipt_pdf(data, dict(db.execute("SELECT key,value FROM settings"))))
                    return
            self.send_error(404)
        except psycopg.OperationalError:
            logging.exception("Database unavailable during GET request")
            self.send_json({"error": "The clinic service is temporarily unavailable. Please try again shortly."}, 503)
        except Exception:
            logging.exception("Unhandled GET request error")
            self.send_json({"error": "The request could not be completed. Please try again."}, 500)

    def send_pdf(self, pdf):
        self.send_response(200); self.send_header("Content-Type", "application/pdf"); self.send_header("Content-Disposition", "attachment; filename=bulapesa-receipt.pdf"); self.send_header("Content-Length", str(len(pdf))); self.end_headers(); self.wfile.write(pdf)

    def do_POST(self):
        path = urlparse(self.path).path.removesuffix(".py")
        try:
            data = self.body()
            if DEMO_MODE:
                if path == "/api/auth/register":
                    self.send_json({"error": "Account registration is disabled for this testing preview."}, 403); return
                if path == "/api/auth/login":
                    if not TEST_ADMIN_EMAIL or not TEST_ADMIN_PASSWORD:
                        self.send_json({"error": "The test login has not been configured."}, 503); return
                    email = str(data.get("email", "")).strip().lower()
                    password = str(data.get("password", ""))
                    valid = hmac.compare_digest(email, TEST_ADMIN_EMAIL) and hmac.compare_digest(password, TEST_ADMIN_PASSWORD)
                    if not valid:
                        self.send_json({"error": "Email or password is incorrect."}, 401); return
                    user = {"id": "demo-admin", "email": TEST_ADMIN_EMAIL}
                    self.send_json({"ok": True, "token": make_session(user), "user": {"email": TEST_ADMIN_EMAIL, "full_name": TEST_ADMIN_NAME}}); return
                if path.startswith("/api/"):
                    if not self.is_authenticated():
                        self.send_json({"error": "Sign in to access the clinic workspace."}, 401); return
                    self.send_json({"error": "This testing preview is read-only and has no database connected."}, 403); return
            if path == "/api/auth/register":
                name = str(data.get("full_name", "")).strip()
                email = normalize_email(data.get("email", ""))
                password = str(data.get("password", ""))
                if len(name) < 2 or len(name) > 120: raise ValueError("Enter your full name.")
                validate_password(password)
                with connect() as db:
                    cur = db.execute("INSERT INTO users(email,full_name,password_hash,created_at) VALUES(?,?,?,?)", (email,name,password_hasher.hash(password),now()))
                    user = {"id": cur.lastrowid, "email": email}
                self.send_json({"ok": True, "token": make_session(user), "user": {"email": email, "full_name": name}}, 201)
                return
            if path == "/api/auth/login":
                email = normalize_email(data.get("email", ""))
                password = str(data.get("password", ""))
                with connect() as db:
                    attempt = db.execute("SELECT failed_attempts,locked_until FROM auth_login_attempts WHERE email=?", (email,)).fetchone()
                    current = datetime.now(timezone.utc)
                    if attempt and attempt["locked_until"] and attempt["locked_until"] > current:
                        minutes = max(1, int((attempt["locked_until"] - current).total_seconds() // 60) + 1)
                        self.send_json({"error": f"This account is locked. Try again in {minutes} minute(s)."}, 423)
                        return
                    if attempt and attempt["locked_until"] and attempt["locked_until"] <= current:
                        db.execute("DELETE FROM auth_login_attempts WHERE email=?", (email,))
                    user = db.execute("SELECT id,email,full_name,password_hash FROM users WHERE email=?", (email,)).fetchone()
                try:
                    if not user: raise RuntimeError("Invalid credentials")
                    password_hasher.verify(user["password_hash"], password)
                except Exception:
                    with connect() as db:
                        attempt = db.execute("""INSERT INTO auth_login_attempts(email,failed_attempts,updated_at) VALUES(?,1,NOW())
                          ON CONFLICT(email) DO UPDATE SET failed_attempts=auth_login_attempts.failed_attempts+1,
                          locked_until=CASE WHEN auth_login_attempts.failed_attempts+1>=3 THEN NOW()+INTERVAL '15 minutes' ELSE NULL END,
                          updated_at=NOW() RETURNING failed_attempts,locked_until""", (email,)).fetchone()
                    remaining = max(0, 3 - attempt["failed_attempts"])
                    if remaining == 0:
                        self.send_json({"error": "This account is locked for 15 minutes after 3 failed sign-in attempts."}, 423)
                    else:
                        word = "attempt" if remaining == 1 else "attempts"
                        self.send_json({"error": f"Email or password is incorrect. You have {remaining} {word} left before the account is locked."}, 401)
                    return
                with connect() as db:
                    db.execute("DELETE FROM auth_login_attempts WHERE email=?", (email,))
                self.send_json({"ok": True, "token": make_session(user), "user": {"email": user["email"], "full_name": user["full_name"]}})
                return
            if path == "/api/auth/forgot-password":
                email = normalize_email(data.get("email", ""))
                if email:
                    try:
                        with connect() as db:
                            user = db.execute("SELECT id,email FROM users WHERE email=?", (email,)).fetchone()
                            if user and os.environ.get("SMTP_HOST"):
                                raw_token = secrets.token_urlsafe(32)
                                digest = hashlib.sha256(raw_token.encode()).hexdigest()
                                db.execute("INSERT INTO password_reset_tokens(token_hash,user_id,expires_at) VALUES(?,?,?)", (digest,user["id"],datetime.now(timezone.utc)+timedelta(hours=1)))
                        if user and os.environ.get("SMTP_HOST"):
                            send_reset_email(email, raw_token)
                    except Exception:
                        pass
                self.send_json({"ok": True, "message": "If an account exists and password recovery is configured, a reset link will be sent shortly."})
                return
            if path == "/api/auth/reset-password":
                raw_token = str(data.get("token", ""))
                password = str(data.get("password", ""))
                validate_password(password)
                digest = hashlib.sha256(raw_token.encode()).hexdigest()
                with connect() as db:
                    reset = db.execute("SELECT user_id FROM password_reset_tokens WHERE token_hash=? AND expires_at>NOW() AND used_at IS NULL", (digest,)).fetchone()
                    if not reset: raise ValueError("This reset link is invalid or expired. Request a new one.")
                    db.execute("UPDATE users SET password_hash=? WHERE id=?", (password_hasher.hash(password),reset["user_id"]))
                    db.execute("UPDATE password_reset_tokens SET used_at=NOW() WHERE token_hash=?", (digest,))
                self.send_json({"ok": True, "message": "Your password has been updated. Sign in with your new password."})
                return
            if path == "/api/auth/confirm-email-change":
                raw_token = str(data.get("token", ""))
                digest = hashlib.sha256(raw_token.encode()).hexdigest()
                with connect() as db:
                    request = db.execute("SELECT user_id,new_email FROM email_change_tokens WHERE token_hash=? AND expires_at>NOW() AND used_at IS NULL", (digest,)).fetchone()
                    if not request: raise ValueError("This email change link is invalid or expired. Request a new one.")
                    if db.execute("SELECT id FROM users WHERE email=? AND id<>?", (request["new_email"],request["user_id"])).fetchone(): raise ValueError("That email address is already in use. Request a different one.")
                    db.execute("UPDATE users SET email=? WHERE id=?", (request["new_email"],request["user_id"]))
                    db.execute("UPDATE email_change_tokens SET used_at=NOW() WHERE token_hash=?", (digest,))
                self.send_json({"ok": True, "message": "Your email address is confirmed. Sign in with your new email."})
                return
            if path == "/api/auth/google":
                claims = self.google_identity(str(data.get("credential", "")))
                email = claims["email"].lower()
                with connect() as db:
                    cur = db.execute("INSERT INTO users(email,full_name,password_hash,created_at) VALUES(?,?,?,?) ON CONFLICT(email) DO UPDATE SET full_name=excluded.full_name RETURNING id", (email,claims.get("name",email),"",now()))
                    user = {"id": cur.lastrowid, "email": email}
                self.send_json({"ok": True, "token": make_session(user), "email": email, "name": claims.get("name", "")})
                return
            if path.startswith("/api/") and not self.is_authenticated():
                self.send_json({"error": "Sign in to access the clinic workspace."}, 401)
                return
            with connect() as db:
                if path == "/api/account/profile":
                    claims = self.session_claims(); user_id = int(claims["sub"])
                    name = str(data.get("full_name", "")).strip()
                    if len(name) < 2 or len(name) > 120: raise ValueError("Enter a name between 2 and 120 characters.")
                    picture = validate_profile_picture(data.get("profile_picture", ""))
                    theme = str(data.get("theme", "light"))
                    if theme not in ("light", "dark"): raise ValueError("Choose a valid appearance setting.")
                    db.execute("UPDATE users SET full_name=?,profile_picture=?,theme=? WHERE id=?", (name,picture,theme,user_id))
                    account = db.execute("SELECT id,email,full_name,profile_picture,theme FROM users WHERE id=?", (user_id,)).fetchone()
                    self.send_json({"ok": True, "account": dict(account)}); return
                if path == "/api/account/password":
                    claims = self.session_claims(); user_id = int(claims["sub"])
                    user = db.execute("SELECT password_hash FROM users WHERE id=?", (user_id,)).fetchone()
                    current_password = str(data.get("current_password", "")); new_password = str(data.get("new_password", ""))
                    if not user or not user["password_hash"]: raise ValueError("Set a password through Forgot password before changing it here.")
                    try: password_hasher.verify(user["password_hash"], current_password)
                    except Exception: raise ValueError("Your current password is incorrect.")
                    validate_password(new_password)
                    db.execute("UPDATE users SET password_hash=? WHERE id=?", (password_hasher.hash(new_password),user_id))
                    self.send_json({"ok": True, "message": "Your password has been changed."}); return
                if path == "/api/account/email":
                    claims = self.session_claims(); user_id = int(claims["sub"])
                    new_email = normalize_email(data.get("email", "")); current_password = str(data.get("current_password", ""))
                    user = db.execute("SELECT email,password_hash FROM users WHERE id=?", (user_id,)).fetchone()
                    if not user or not user["password_hash"]: raise ValueError("Set a password through Forgot password before changing your email.")
                    try: password_hasher.verify(user["password_hash"], current_password)
                    except Exception: raise ValueError("Your current password is incorrect.")
                    if db.execute("SELECT id FROM users WHERE email=? AND id<>?", (new_email,user_id)).fetchone(): raise ValueError("That email address is already in use.")
                    if new_email == user["email"].lower(): raise ValueError("Enter a different email address.")
                    if not os.environ.get("SMTP_HOST"): raise ValueError("Email change requests need email delivery configured. Configure SMTP, then try again.")
                    raw_token = secrets.token_urlsafe(32); digest = hashlib.sha256(raw_token.encode()).hexdigest()
                    db.execute("UPDATE email_change_tokens SET used_at=NOW() WHERE user_id=? AND used_at IS NULL", (user_id,))
                    db.execute("INSERT INTO email_change_tokens(token_hash,user_id,new_email,expires_at) VALUES(?,?,?,?)", (digest,user_id,new_email,datetime.now(timezone.utc)+timedelta(hours=1)))
                    send_email_change_email(new_email, raw_token)
                    self.send_json({"ok": True, "message": "Check your new email address for a confirmation link. It expires in one hour."}); return
                if path == "/api/products":
                    name = str(data.get("name", "")).strip()
                    if not name: raise ValueError("Medicine name is required.")
                    cur = db.execute("INSERT INTO products(name,brand,sku,category,unit_price,stock,reorder_level,created_at) VALUES(?,?,?,?,?,?,?,?)",
                      (name,str(data.get("brand", "")).strip(),str(data.get("sku", "")).strip(),str(data.get("category", "Medicine")),money(data.get("unit_price",0)),money(data.get("stock",0)),money(data.get("reorder_level",10)),now()))
                    self.send_json({"id": cur.lastrowid}, 201); return
                if path == "/api/customers":
                    name = str(data.get("name", "")).strip()
                    if not name: raise ValueError("Customer name is required.")
                    cur = db.execute("INSERT INTO customers(name,phone,email,created_at) VALUES(?,?,?,?)", (name,str(data.get("phone", "")).strip(),str(data.get("email", "")).strip(),now()))
                    self.send_json({"id": cur.lastrowid}, 201); return
                if path == "/api/appointments":
                    patient = str(data.get("patient_name", "")).strip()
                    when = str(data.get("appointment_at", "")).strip()
                    if not patient or not when: raise ValueError("Patient name and appointment time are required.")
                    cur = db.execute("INSERT INTO appointments(patient_name,phone,reason,appointment_at,created_at) VALUES(?,?,?,?,?)", (patient,str(data.get("phone", "")),str(data.get("reason", "")),when,now()))
                    self.send_json({"id": cur.lastrowid}, 201); return
                if path == "/api/settings":
                    allowed = {"business_name", "tagline", "phone", "address", "cashier_name"}
                    for key, value in data.items():
                        if key in allowed: db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key,str(value).strip()))
                    self.send_json({"ok": True}); return
                if path == "/api/sales":
                    idempotency_key = str(data.get("idempotency_key", "")).strip()
                    if idempotency_key:
                        previous = db.execute("SELECT id FROM sales WHERE idempotency_key=?", (idempotency_key,)).fetchone()
                        if previous:
                            self.send_json(sale_details(db, previous["id"])); return
                    items = data.get("items") or []
                    if not items: raise ValueError("Add at least one medicine to the sale.")
                    customer_id = data.get("customer_id") or None
                    if customer_id and not db.execute("SELECT id FROM customers WHERE id=?", (customer_id,)).fetchone(): raise ValueError("Selected customer was not found.")
                    cooked, subtotal = [], 0
                    for item in items:
                        qty = int(item.get("quantity", 0)); product = db.execute("SELECT * FROM products WHERE id=? AND active=1", (int(item.get("product_id",0)),)).fetchone()
                        if not product: raise ValueError("A selected medicine is unavailable.")
                        if qty <= 0: raise ValueError("Medicine quantity must be at least one.")
                        if product["stock"] < qty: raise ValueError(f"Not enough stock for {product['name']} (available: {product['stock']}).")
                        line = product["unit_price"] * qty; subtotal += line
                        cooked.append((product,qty,line))
                    discount = money(data.get("discount",0))
                    if discount > subtotal: raise ValueError("Discount cannot exceed the subtotal.")
                    total = subtotal - discount; paid = money(data.get("amount_paid",0))
                    if paid > total: raise ValueError("Amount received cannot exceed the total payable.")
                    status = "PAID" if paid == total else ("PARTIALLY PAID" if paid > 0 else "UNPAID")
                    if status == "PAID" and not data.get("payment_confirmed", False):
                        raise ValueError("Confirm the received payment before completing a fully paid sale.")
                    stamp = now()
                    cur = db.execute("INSERT INTO sales(customer_id,idempotency_key,cashier,subtotal,discount,total,amount_paid,payment_method,payment_reference,payment_confirmed,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (customer_id,idempotency_key or None,str(data.get("cashier", "Pharmacist")).strip() or "Pharmacist",subtotal,discount,total,paid,str(data.get("payment_method", "")).strip(),str(data.get("payment_reference", "")).strip(),int(bool(data.get("payment_confirmed"))),status,stamp))
                    sale_id = cur.lastrowid
                    receipt_no = f"BMC-{datetime.fromisoformat(stamp).year}-{sale_id:06d}"
                    db.execute("UPDATE sales SET receipt_no=? WHERE id=?", (receipt_no,sale_id))
                    if paid:
                        db.execute("INSERT INTO payment_records(sale_id,amount,method,reference,confirmed,recorded_at) VALUES(?,?,?,?,?,?)", (sale_id,paid,str(data.get("payment_method", "")).strip(),str(data.get("payment_reference", "")).strip(),int(bool(data.get("payment_confirmed"))),stamp))
                    for product,qty,line in cooked:
                        db.execute("INSERT INTO sale_items(sale_id,product_id,medicine_name,brand,quantity,unit_price,line_total) VALUES(?,?,?,?,?,?,?)", (sale_id,product["id"],product["name"],product["brand"],qty,product["unit_price"],line))
                        db.execute("UPDATE products SET stock=stock-? WHERE id=?", (qty,product["id"]))
                        db.execute("INSERT INTO stock_movements(product_id,sale_id,delta,reason,created_at) VALUES(?,?,?,?,?)", (product["id"],sale_id,-qty,"Pharmacy sale",stamp))
                    detail = sale_details(db,sale_id)
                    self.send_json(detail,201); return
            self.send_json({"error":"Not found"},404)
        except ValueError as exc:
            self.send_json({"error":str(exc)},400)
        except psycopg.IntegrityError as exc:
            self.send_json({"error":"Unable to create a record with those details."},409)
        except psycopg.OperationalError:
            logging.exception("Database unavailable during POST request")
            self.send_json({"error": "The clinic service is temporarily unavailable. Please try again shortly."}, 503)
        except Exception:
            logging.exception("Unhandled POST request error")
            self.send_json({"error": "The request could not be completed. Please try again."}, 500)

    def do_PATCH(self):
        path = urlparse(self.path).path.removesuffix(".py")
        if path.startswith("/api/") and not self.is_authenticated():
            self.send_json({"error": "Sign in to access the clinic workspace."}, 401)
            return
        if DEMO_MODE:
            self.send_json({"error": "This testing preview is read-only and has no database connected."}, 403); return
        match = re.fullmatch(r"/api/sales/(\d+)/confirm-payment", path)
        if not match:
            self.send_json({"error":"Not found"},404); return
        try:
            data = self.body(); sale_id = int(match.group(1))
            with connect() as db:
                sale = db.execute("SELECT * FROM sales WHERE id=?", (sale_id,)).fetchone()
                if not sale: self.send_json({"error":"Sale not found"},404); return
                amount = money(data.get("amount_paid", sale["amount_paid"]))
                if amount > sale["total"]: raise ValueError("Amount received cannot exceed the total payable.")
                method = str(data.get("payment_method", sale["payment_method"])).strip()
                reference = str(data.get("payment_reference", sale["payment_reference"])).strip()
                confirmed = bool(data.get("payment_confirmed", False))
                if amount == sale["total"] and not confirmed: raise ValueError("Confirm the received payment before marking this sale PAID.")
                status = "PAID" if amount == sale["total"] and confirmed else ("PARTIALLY PAID" if amount else "UNPAID")
                db.execute("UPDATE sales SET amount_paid=?,payment_method=?,payment_reference=?,payment_confirmed=?,status=? WHERE id=?", (amount,method,reference,int(confirmed),status,sale_id))
                additional = max(0, amount - sale["amount_paid"])
                if additional:
                    db.execute("INSERT INTO payment_records(sale_id,amount,method,reference,confirmed,recorded_at) VALUES(?,?,?,?,?,?)", (sale_id,additional,method,reference,int(confirmed),now()))
                self.send_json(sale_details(db,sale_id))
        except ValueError as exc:
            self.send_json({"error":str(exc)},400)
        except psycopg.OperationalError:
            logging.exception("Database unavailable during PATCH request")
            self.send_json({"error": "The clinic service is temporarily unavailable. Please try again shortly."}, 503)
        except Exception:
            logging.exception("Unhandled PATCH request error")
            self.send_json({"error": "The request could not be completed. Please try again."}, 500)


def pdf_escape(text):
    return str(text).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("latin-1", "replace").decode("latin-1")


def make_receipt_pdf(sale, settings):
    lines = [settings.get("business_name", "BULAPESA MEDICAL CENTRE LTD."), settings.get("tagline", "YOUR HEALTH IS OUR INSPIRATION."), "PHARMACY SALES RECEIPT", "",
      f"Receipt: {sale['receipt_no']}     Sale: {sale['id']}", f"Date/time: {sale['created_at']}", f"Cashier: {sale['cashier']}", f"Customer: {sale['customer_name']}", "", "Medicine                         Qty       Unit       Total"]
    for item in sale["items"]:
        label = item["medicine_name"] + (f" ({item['brand']})" if item["brand"] else "")
        lines.append(f"{label[:31]:31} {item['quantity']:>3} {item['unit_price']:>9,} {item['line_total']:>10,}")
    lines += ["", f"Subtotal: KSh {sale['subtotal']:,}", f"Discount: KSh {sale['discount']:,}", f"TOTAL PAYABLE: KSh {sale['total']:,}", f"Amount paid: KSh {sale['amount_paid']:,}", f"Outstanding: KSh {sale['balance']:,}", "", f"Payment: {sale['payment_method'] or 'Not recorded'}", f"Reference: {sale['payment_reference'] or '—'}", f"Status: {sale['status']}", "", "Thank you for choosing Bulapesa Medical Centre Ltd.", "Your health is our inspiration.", settings.get("phone", ""), settings.get("address", ""), "Computer-generated receipt"]
    content = ["BT", "/F1 10 Tf", "48 790 Td"]
    for index, line in enumerate(lines):
        if index: content.append("0 -16 Td")
        if line.startswith("TOTAL PAYABLE"):
            content.append("/F1 13 Tf")
        content.append(f"({pdf_escape(line)}) Tj")
        if line.startswith("TOTAL PAYABLE"):
            content.append("/F1 10 Tf")
    content.append("ET")
    stream = "\n".join(content).encode("latin-1", "replace")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>", b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"); offsets=[0]
    for i,obj in enumerate(objects,1): offsets.append(len(out)); out.extend(f"{i} 0 obj\n".encode()+obj+b"\nendobj\n")
    start=len(out); out.extend(f"xref\n0 {len(objects)+1}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]: out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF".encode())
    return bytes(out)


if __name__ == "__main__":
    try:
        initialize()
    except psycopg.OperationalError:
        logging.exception("PostgreSQL is unavailable; starting API in limited mode")
    port = int(os.environ.get("PORT", 8000))
    print(f"Bulapesa Medical Centre API running at http://127.0.0.1:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
