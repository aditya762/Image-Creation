from __future__ import annotations

import base64
import hashlib
import hmac
import io
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components
from bson import Binary
from PIL import Image, ImageOps, UnidentifiedImageError
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import PyMongoError

# ---------------------------------------------------------------------------
# App configuration and limits
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Love Letter Portrait",
    page_icon="💗",
    layout="centered",
    initial_sidebar_state="collapsed",
)

APP_DIR = Path(__file__).resolve().parent
HTML_PATH = APP_DIR / "love_letter.html"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 24_000_000
MAX_NAME_LENGTH = 50
RETENTION_DAYS = 30
SESSION_UPLOAD_LIMIT = 5
SESSION_UPLOAD_WINDOW = timedelta(hours=1)
ADMIN_MAX_ATTEMPTS = 5
ADMIN_LOCK_SECONDS = 15 * 60

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

st.markdown(
    """
    <style>
      .stApp { background: #0b080d; }
      [data-testid="stHeader"] { background: rgba(11,8,13,.85); }
      .block-container { max-width: 900px; padding-top: 2rem; }
      .privacy-note { padding: 12px 14px; border: 1px solid rgba(255,143,196,.25);
        border-radius: 10px; background: rgba(255,79,154,.06); font-size: .9rem; }
      footer { visibility: hidden; }
    </style>
    """,
    unsafe_allow_html=True,
)

if not HTML_PATH.is_file():
    st.error("The portrait interface file (love_letter.html) is missing from this deployment.")
    st.stop()
PAGE = HTML_PATH.read_text(encoding="utf-8")


def get_secret(name: str, default: str = "") -> str:
    try:
        value = st.secrets.get(name, default)
    except Exception:
        value = default
    return str(value).strip() if value is not None else default


MONGO_URI = get_secret("MONGO_URI")
MONGO_DB = get_secret("MONGO_DB", "love_letter")
ADMIN_PASSWORD = get_secret("ADMIN_PASSWORD")

if not MONGO_URI:
    st.error("Database configuration is missing. Add MONGO_URI to Streamlit → App settings → Secrets.")
    st.code('MONGO_URI = "mongodb+srv://..."\nMONGO_DB = "love_letter"\nADMIN_PASSWORD = "use-a-long-unique-password"', language="toml")
    st.stop()
if not ADMIN_PASSWORD or len(ADMIN_PASSWORD) < 16:
    st.error("Set ADMIN_PASSWORD in Streamlit Secrets to a unique password of at least 16 characters.")
    st.stop()
if not re.match(r"^[A-Za-z0-9_-]{1,63}$", MONGO_DB):
    st.error("MONGO_DB must contain only letters, numbers, underscores or hyphens (maximum 63 characters).")
    st.stop()


@st.cache_resource(show_spinner=False)
def get_photos_collection(uri: str, database_name: str):
    client = MongoClient(
        uri,
        serverSelectionTimeoutMS=8000,
        connectTimeoutMS=8000,
        socketTimeoutMS=15000,
        retryWrites=True,
        appname="LoveLetterPortrait",
    )
    client.admin.command("ping")
    collection = client[database_name]["photos"]
    # TTL deletion is performed by MongoDB shortly after the 30-day expiry.
    collection.create_index(
        [("created_at", ASCENDING)],
        expireAfterSeconds=RETENTION_DAYS * 24 * 60 * 60,
        name="photo_retention_30_days",
    )
    collection.create_index(
        [("session_hash", ASCENDING), ("created_at", DESCENDING)],
        name="session_upload_rate_limit",
    )
    return collection


try:
    photos = get_photos_collection(MONGO_URI, MONGO_DB)
except Exception as exc:
    # Do not expose connection strings, credentials or raw driver errors to visitors.
    st.error("The database could not be reached or its retention index could not be configured.")
    st.info("Check your MongoDB URI, database-user permissions and Network Access settings. The database user needs readWrite access to the configured database so the app can create its indexes.")
    st.stop()


def normalize_name(raw: str) -> str:
    value = unicodedata.normalize("NFKC", raw or "")
    value = " ".join(value.split())
    value = "".join(ch for ch in value if unicodedata.category(ch)[0] != "C")
    return value[:MAX_NAME_LENGTH].strip()


def prepare_image(uploaded_file) -> bytes:
    raw = uploaded_file.getvalue()
    if not raw or len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError("The image must be smaller than 10 MB.")

    try:
        with Image.open(io.BytesIO(raw)) as probe:
            if probe.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValueError("Please upload a JPG, PNG or WebP image.")
            if probe.width * probe.height > MAX_IMAGE_PIXELS:
                raise ValueError("This image has too many pixels. Please choose a smaller image.")
            probe.verify()
        with Image.open(io.BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=86, optimize=True)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("That file is not a valid or safe image. Please try another photo.") from exc


def get_session_hash() -> str:
    if "upload_session_token" not in st.session_state:
        import secrets as py_secrets
        st.session_state["upload_session_token"] = py_secrets.token_urlsafe(32)
    return hashlib.sha256(st.session_state["upload_session_token"].encode("utf-8")).hexdigest()


def within_upload_limit(collection, session_hash: str) -> bool:
    since = datetime.now(timezone.utc) - SESSION_UPLOAD_WINDOW
    count = collection.count_documents({"session_hash": session_hash, "created_at": {"$gte": since}})
    return count < SESSION_UPLOAD_LIMIT


def render_admin(collection) -> None:
    st.sidebar.divider()
    st.sidebar.subheader("Administrator")
    now = time.time()
    lock_until = st.session_state.get("admin_lock_until", 0.0)
    if now < lock_until:
        st.sidebar.error(f"Login temporarily locked. Try again in {max(1, int(lock_until - now))} seconds.")
        return

    if not st.session_state.get("admin_authenticated", False):
        with st.sidebar.form("admin_login", clear_on_submit=True):
            password = st.text_input("Admin password", type="password")
            submitted = st.form_submit_button("Sign in", use_container_width=True)
        if submitted:
            if hmac.compare_digest(password.encode("utf-8"), ADMIN_PASSWORD.encode("utf-8")):
                st.session_state["admin_authenticated"] = True
                st.session_state["admin_failed_attempts"] = 0
                st.rerun()
            else:
                attempts = st.session_state.get("admin_failed_attempts", 0) + 1
                st.session_state["admin_failed_attempts"] = attempts
                if attempts >= ADMIN_MAX_ATTEMPTS:
                    st.session_state["admin_lock_until"] = time.time() + ADMIN_LOCK_SECONDS
                    st.session_state["admin_failed_attempts"] = 0
                    st.sidebar.error("Too many failed attempts. Login is locked for 15 minutes.")
                else:
                    st.sidebar.error(f"Incorrect password. {ADMIN_MAX_ATTEMPTS - attempts} attempts remaining.")
        return

    if st.sidebar.button("Sign out", use_container_width=True):
        st.session_state["admin_authenticated"] = False
        st.rerun()

    st.divider()
    st.subheader("Saved photographs — administrator")
    st.caption(f"Photos are automatically scheduled for deletion after {RETENTION_DAYS} days.")
    try:
        total = collection.count_documents({})
        st.write(f"**Stored photos:** {total}")
        records = list(collection.find({}, {"name": 1, "photo": 1, "created_at": 1}).sort("created_at", -1).limit(20))
    except PyMongoError:
        st.error("Could not load saved photographs.")
        return

    if not records:
        st.info("No photographs are currently stored.")
        return

    st.caption("Showing the 20 most recent records.")
    for record in records:
        created = record.get("created_at")
        if isinstance(created, datetime):
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            created_label = created.strftime("%d %b %Y, %H:%M UTC")
        else:
            created_label = "Date unavailable"
        with st.expander(f"{record.get('name', 'Unnamed')} · {created_label}"):
            if record.get("photo"):
                st.image(bytes(record["photo"]), width=220)
            confirm = st.checkbox("Confirm deletion", key=f"confirm_{record['_id']}")
            if st.button("Delete permanently", key=f"delete_{record['_id']}", disabled=not confirm):
                try:
                    collection.delete_one({"_id": record["_id"]})
                    st.success("Photograph deleted.")
                    st.rerun()
                except PyMongoError:
                    st.error("Could not delete this photograph. Please try again.")


st.title("💗 Love Letter Portrait")
st.write("Add your name and a close-up photo. Your photo turns into a portrait written in 52 languages.")
st.markdown(
    f'<div class="privacy-note"><strong>Your privacy:</strong> Your name and an optimized copy of your photo are stored in the project database only after you consent. Stored photos are automatically deleted after {RETENTION_DAYS} days. The text you submit to the Translate feature is sent to the external MyMemory translation service; do not enter sensitive information.</div>',
    unsafe_allow_html=True,
)

with st.form("upload_portrait", clear_on_submit=False):
    name_input = st.text_input("Your name", max_chars=MAX_NAME_LENGTH, help="Maximum 50 characters.")
    uploaded = st.file_uploader("Your photo", type=["jpg", "jpeg", "png", "webp"], help="JPG, PNG or WebP; maximum 10 MB.")
    consent = st.checkbox("I am authorized to share this photo, and I agree that my name and photo will be stored for up to 30 days.")
    submitted = st.form_submit_button("Create my portrait", type="primary", use_container_width=True)

if submitted:
    safe_name = normalize_name(name_input)
    if len(safe_name) < 2:
        st.error("Please enter a name containing at least two characters.")
    elif uploaded is None:
        st.error("Please choose a photo.")
    elif uploaded.size > MAX_UPLOAD_BYTES:
        st.error("The photo must be smaller than 10 MB.")
    elif not consent:
        st.error("Please provide consent before continuing.")
    else:
        session_hash = get_session_hash()
        try:
            if not within_upload_limit(photos, session_hash):
                st.error("This browser session has reached its upload limit. Please try again later.")
            else:
                image_data = prepare_image(uploaded)
                document = {
                    "name": safe_name,
                    "photo": Binary(image_data),
                    "created_at": datetime.now(timezone.utc),
                    "session_hash": session_hash,
                    "image_format": "JPEG",
                    "retention_days": RETENTION_DAYS,
                    "consent_at": datetime.now(timezone.utc),
                    "consent_version": "1.0",
                }
                photos.insert_one(document)
                st.session_state["portrait_photo"] = image_data
                st.session_state["portrait_name"] = safe_name
                st.success(f"Saved, {safe_name}. Your portrait is ready below.")
        except ValueError as exc:
            st.error(str(exc))
        except PyMongoError:
            st.error("Could not save your photo. Please check your connection and try again.")
        except Exception:
            st.error("Something went wrong while preparing your photo. Please try another image.")

if "portrait_photo" in st.session_state:
    encoded = base64.b64encode(st.session_state["portrait_photo"]).decode("ascii")
    preload = f"data:image/jpeg;base64,{encoded}"
    # The value is base64-encoded image data generated by this app, not user HTML.
    page = PAGE.replace("window.PRELOAD = null;", f"window.PRELOAD = {preload!r};")
    components.html(page, height=1000, scrolling=False)

render_admin(photos)

st.caption("Love Letter Portrait · Photos are retained for up to 30 days. For deletion requests, contact the site administrator.")
