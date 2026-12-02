import hashlib
import hmac
import re
import secrets
from datetime import date
from io import BytesIO

import requests
import streamlit as st
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageStat
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseUpload
from supabase import create_client


# --------------------------------------------------
# PAGE AND CONFIGURATION
# --------------------------------------------------
st.set_page_config(
    page_title="RYAN CHANNEL MANAGER AI",
    page_icon="🎯",
    layout="wide",
)
st.title("🎯 RYAN CHANNEL MANAGER AI")
st.caption("Two-Channel YouTube Management Studio")

SCOPES = ["https://www.googleapis.com/auth/youtube"]
REDIRECT_URI = "https://ryan-channel-manager-ai-q6sghqxsz8rphfendtngkz.streamlit.app/"
CHANNELS = {
    "finance": "RYAN FINANCE",
    "psychology": "RYAN PSYCHOLOGY",
}

# Read app credentials from Streamlit Secrets.
try:
    CLIENT_ID = st.secrets["google"]["client_id"]
    CLIENT_SECRET = st.secrets["google"]["client_secret"]
    SUPABASE_URL = st.secrets["supabase"]["url"]
    SUPABASE_KEY = st.secrets["supabase"]["service_role_key"]
    supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
except Exception as exc:
    st.error(
        "App configuration is incomplete. Check the Google and Supabase "
        "sections in Streamlit Secrets."
    )
    st.caption(f"Configuration detail: {exc}")
    st.stop()

CLIENT_CONFIG = {
    "web": {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [REDIRECT_URI],
    }
}

# Session state defaults. These are initialized once per browser session.
for key, default in {
    "connected_channels": {},
    "audit_results": {},
    "video_analysis_results": {},
    "thumbnail_videos": {},
    "thumbnail_drafts": {},
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


# --------------------------------------------------
# GOOGLE OAUTH AND SAVED CONNECTIONS
# --------------------------------------------------
def create_state(channel_key):
    nonce = secrets.token_urlsafe(24)
    payload = f"{channel_key}.{nonce}"
    signature = hmac.new(
        CLIENT_SECRET.encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    return f"{payload}.{signature}"


def derive_code_verifier(channel_key, nonce):
    payload = f"pkce:{channel_key}.{nonce}"
    return hmac.new(
        CLIENT_SECRET.encode(), payload.encode(), hashlib.sha256
    ).hexdigest()


def verify_state(state):
    try:
        channel_key, nonce, signature = state.split(".", 2)
