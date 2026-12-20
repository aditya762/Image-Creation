# Love Letter Portrait — deployment-ready

A Streamlit application that keeps the original Love Letter Portrait experience: a 1080×1920 canvas, 52-language text portrait, background removal, zoom/pan, detail and motion-blur controls, PNG export, and browser-based video recording.

## What was hardened

- Image uploads are checked by actual file format, size (10 MB), and pixel count before being normalized to JPEG.
- Names are normalized and limited to 50 characters.
- Upload consent is explicit and records a consent timestamp/version.
- Stored photographs have a MongoDB TTL index for automatic expiry after 30 days. MongoDB performs TTL deletion asynchronously, so expiry is not necessarily to-the-second.
- Uploads are limited to five per Streamlit browser session per rolling hour. This is an abuse-speed bump, not a substitute for a dedicated edge/WAF rate limiter; a new browser session can obtain a new session token.
- Admin access requires a secret password of at least 16 characters, uses constant-time comparison, and applies a per-session temporary lock after five failed attempts.
- Admin deletion requires a confirmation checkbox.
- Database errors shown to visitors do not reveal connection strings or raw driver exceptions.
- Translation responses are parsed as inert text rather than inserted through `innerHTML`.
- Translation input is limited to 500 characters, requests are concurrency-limited and time-bounded, and failures fall back to the source text.
- Browser upload decoding and video recording have additional error handling and cleanup.
- Git ignores local secrets and virtual environments; telemetry collection is disabled in Streamlit config.

## Project files

```text
love-letter-portrait/
├── app.py
├── love_letter.html
├── requirements.txt
├── README.md
├── .gitignore
├── runtime.txt
├── secrets.toml.example
└── .streamlit/
    └── config.toml
```

## 1. Create a restricted MongoDB database user

In MongoDB Atlas, create a database user specifically for this application. Grant **Read and write to any database** only if your Atlas UI cannot scope the role; preferably grant the built-in `readWrite` role on the `love_letter` database only. Do not use an Atlas Admin user for the application.

The application creates two indexes in the `photos` collection, so the database user must be allowed to create indexes (the standard `readWrite` role includes this).

The screenshot shared during setup exposed the automatically generated database password. Treat it as compromised: rotate it, and do not reuse it.

## 2. Configure MongoDB Network Access

Add the Streamlit deployment's outbound access to the Atlas Network Access list. If your hosting provider does not offer a stable outbound IP, `0.0.0.0/0` may be required for connectivity. This opens the network allowlist broadly; compensate with a dedicated least-privilege database user, a strong password, and TLS (enabled by the `mongodb+srv://` connection).

## 3. Configure Streamlit secrets

For local development, create `.streamlit/secrets.toml` (this file is ignored by Git):

```toml
MONGO_URI = "mongodb+srv://APP_USER:URL_ENCODED_PASSWORD@YOUR_CLUSTER.mongodb.net/?retryWrites=true&w=majority"
MONGO_DB = "love_letter"
ADMIN_PASSWORD = "a-unique-random-password-at-least-16-characters"
```

For Streamlit Community Cloud, paste the same TOML values into **App → Settings → Secrets**. URL-encode special characters in the MongoDB password before placing it in the URI. Never commit real credentials to GitHub or put them in `app.py` / `love_letter.html`.

## 4. Deploy to Streamlit Community Cloud

1. Create a GitHub repository (public or private, subject to your Streamlit plan).
2. Upload all project files and folders, preserving `.streamlit/config.toml`.
3. In [Streamlit Community Cloud](https://share.streamlit.io/), choose **Create app**.
4. Select the repository, branch `main`, and main file `app.py`.
5. Add the secrets from the previous section in Advanced settings / Secrets.
6. Deploy and wait for dependency installation and startup.

The app will fail closed if the MongoDB URI, admin password, database connection, or retention-index setup is missing or invalid.

## 5. Run locally

Python 3.12 is selected in `runtime.txt`.

```bash
python -m venv .venv
# Windows PowerShell:
.venv\\Scripts\\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
streamlit run app.py
```

## Privacy and data handling

- The app stores the visitor's normalized name, an optimized JPEG copy of their photo, creation time, consent time/version, and a random session hash used for the upload limit.
- Photos are automatically scheduled for deletion after 30 days by MongoDB TTL. TTL cleanup is asynchronous.
- The admin can permanently delete stored photos from the app's administrator panel.
- The text typed into the portrait's **Translate** control is sent to the third-party MyMemory translation API. Do not submit sensitive text there. The visitor-facing privacy notice explains this.
- The portrait is generated in the visitor's browser using the supplied photo. The saved database copy is the normalized uploaded photo, not the rendered PNG/video.
- This project does not provide legal compliance by itself. Before public launch, publish a contact method and a full privacy notice appropriate to your jurisdiction and audience, and define a process for handling deletion requests.

## Operational limitations to understand before a public launch

- Session-level upload throttling and admin lockout can be bypassed by starting a new browser session. For a high-traffic public launch, add an edge rate limiter/WAF and stronger identity-based admin authentication (for example, an identity provider).
- Streamlit Community Cloud is suitable for a small project/demo. It is not a guaranteed high-availability or high-volume media-hosting platform.
- MongoDB Atlas free-tier storage and transfer limits apply. Monitor usage and set Atlas alerts.
- MyMemory is an external translation provider. Availability, quotas, and translation quality are not guaranteed; failed translations retain the English source text.
- Video recording support depends on browser MediaRecorder support. Chrome/Edge on desktop are recommended.

## Pre-launch checklist

- [ ] Rotate the exposed MongoDB password.
- [ ] Create a dedicated MongoDB user with `readWrite` on `love_letter`, not Atlas Admin.
- [ ] Configure Atlas Network Access.
- [ ] Add Streamlit secrets; do not commit them.
- [ ] Confirm the `photo_retention_30_days` TTL index exists in `love_letter.photos`.
- [ ] Test upload, portrait generation, translation, PNG export, video recording, admin login, and admin deletion.
- [ ] Test the site on a phone and desktop.
- [ ] Publish a full privacy policy and a contact/deletion-request method before sharing the public URL.
