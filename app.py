
import streamlit as st
import secrets
import hmac
import hashlib

from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from supabase import create_client


st.set_page_config(
    page_title="RYAN CHANNEL MANAGER AI",
    page_icon="🎯",
    layout="wide"
)

st.title("🎯 RYAN CHANNEL MANAGER AI")
st.caption("Two-Channel YouTube Management Studio")


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

SCOPES = [
    "https://www.googleapis.com/auth/youtube"
]

REDIRECT_URI = (
    "https://ryan-channel-manager-ai-q6sghqxsz8rphfendtngkz.streamlit.app/"
)

CHANNELS = {
    "finance": "RYAN FINANCE",
    "psychology": "RYAN PSYCHOLOGY"
}

CLIENT_ID = st.secrets["google"]["client_id"]
CLIENT_SECRET = st.secrets["google"]["client_secret"]

SUPABASE_URL = st.secrets["supabase"]["url"]
SUPABASE_KEY = st.secrets["supabase"]["service_role_key"]

CLIENT_CONFIG = {
    "web": {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [REDIRECT_URI]
    }
}

supabase = create_client(
    SUPABASE_URL,
    SUPABASE_KEY
)


# --------------------------------------------------
# SESSION STORAGE
# --------------------------------------------------

if "connected_channels" not in st.session_state:
    st.session_state.connected_channels = {}


# --------------------------------------------------
# SECURE OAUTH STATE AND PKCE
# --------------------------------------------------

def create_state(channel_key):

    nonce = secrets.token_urlsafe(24)

    payload = f"{channel_key}.{nonce}"

    signature = hmac.new(
        CLIENT_SECRET.encode(),
        payload.encode(),
        hashlib.sha256
    ).hexdigest()

    return f"{payload}.{signature}"


def derive_code_verifier(channel_key, nonce):

    payload = f"pkce:{channel_key}.{nonce}"

    return hmac.new(
        CLIENT_SECRET.encode(),
        payload.encode(),
        hashlib.sha256
    ).hexdigest()


def verify_state(state):

    try:

        channel_key, nonce, signature = state.split(".", 2)

        if channel_key not in CHANNELS:
            return None, None

        payload = f"{channel_key}.{nonce}"

        expected = hmac.new(
            CLIENT_SECRET.encode(),
            payload.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(signature, expected):
            return None, None

        code_verifier = derive_code_verifier(
            channel_key,
            nonce
        )

        return channel_key, code_verifier

    except (ValueError, AttributeError):

        return None, None


# --------------------------------------------------
# START GOOGLE CONNECTION
# --------------------------------------------------

def start_connection(channel_key):

    state = create_state(channel_key)

    _, nonce, _ = state.split(".", 2)

    code_verifier = derive_code_verifier(
        channel_key,
        nonce
    )

    flow = Flow.from_client_config(
        CLIENT_CONFIG,
        scopes=SCOPES,
        code_verifier=code_verifier
    )

    flow.redirect_uri = REDIRECT_URI

    auth_url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        include_granted_scopes="true",
        state=state
    )

    return auth_url


# --------------------------------------------------
# SAVE REFRESH TOKEN TO SUPABASE
# --------------------------------------------------

def save_refresh_token(channel_key, refresh_token):

    existing = supabase.table(
        "youtube_connections"
    ).select(
        "refresh_token"
    ).eq(
        "channel_key",
        channel_key
    ).execute()

    if not refresh_token:

        if existing.data:
            refresh_token = existing.data[0]["refresh_token"]

        else:
            raise Exception(
                "Google did not provide a refresh token. "
                "Please reconnect and approve access."
            )

    supabase.table(
        "youtube_connections"
    ).upsert(
        {
            "channel_key": channel_key,
            "channel_name": CHANNELS[channel_key],
            "refresh_token": refresh_token
        },
        on_conflict="channel_key"
    ).execute()

    return refresh_token


# --------------------------------------------------
# LOAD SAVED CHANNEL FROM SUPABASE
# --------------------------------------------------

def load_channel(channel_key):

    if channel_key in st.session_state.connected_channels:
        return st.session_state.connected_channels[channel_key]

    response = supabase.table(
        "youtube_connections"
    ).select(
        "refresh_token"
    ).eq(
        "channel_key",
        channel_key
    ).execute()

    if not response.data:
        return None

    refresh_token = response.data[0]["refresh_token"]

    credentials = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=SCOPES
    )

    credentials.refresh(Request())

    youtube = build(
        "youtube",
        "v3",
        credentials=credentials
    )

    result = youtube.channels().list(
        part="snippet,statistics",
        mine=True
    ).execute()

    if not result.get("items"):
        return None

    data = {
        "credentials": credentials,
        "info": result["items"][0]
    }

    st.session_state.connected_channels[channel_key] = data

    return data


# --------------------------------------------------
# GOOGLE OAUTH CALLBACK
# --------------------------------------------------

params = st.query_params

code = params.get("code")
returned_state = params.get("state")
oauth_error = params.get("error")
oauth_error_description = params.get("error_description")

if oauth_error:

    st.error(f"Google connection error: {oauth_error}")

    if oauth_error_description:
        st.warning(oauth_error_description)

elif code and returned_state:

    channel_key, code_verifier = verify_state(returned_state)

    if not channel_key:

        st.error(
            "Connection security check failed. "
            "Please start a new connection."
        )

    else:

        try:

            flow = Flow.from_client_config(
                CLIENT_CONFIG,
                scopes=SCOPES,
                code_verifier=code_verifier
            )

            flow.redirect_uri = REDIRECT_URI

            flow.fetch_token(code=code)

            credentials = flow.credentials

            youtube = build(
                "youtube",
                "v3",
                credentials=credentials
            )

            result = youtube.channels().list(
                part="snippet,statistics",
                mine=True
            ).execute()

            if result.get("items"):

                channel_info = result["items"][0]

                refresh_token = save_refresh_token(
                    channel_key,
                    credentials.refresh_token
                )

                st.session_state.connected_channels[channel_key] = {
                    "credentials": credentials,
                    "info": channel_info
                }

                st.query_params.clear()

                st.success(
                    f"{CHANNELS[channel_key]} connected and saved!"
                )

                st.rerun()

            else:

                st.error(
                    "No YouTube channel found in this Google account."
                )

        except HttpError as e:

            st.error(f"YouTube API error: {e}")

        except Exception as e:

            st.error(f"Connection failed: {e}")


# --------------------------------------------------
# SIDEBAR
# --------------------------------------------------

st.sidebar.title("MAIN MENU")

section = st.sidebar.radio(
    "Select Section",
    [
        "Dashboard",
        "RYAN FINANCE",
        "RYAN PSYCHOLOGY",
        "Daily Channel Audit",
        "Warnings & Approvals",
        "Thumbnail Analysis",
        "All Prompts Library",
        "Performance History",
        "Settings & Connections"
    ]
)


# --------------------------------------------------
# DISPLAY CHANNEL INFORMATION
# --------------------------------------------------

def show_channel(channel_key):

    try:

        data = load_channel(channel_key)

        if data:

            info = data["info"]["snippet"]
            stats = data["info"].get("statistics", {})

            st.success("Connected — Saved Permanently")

            st.write(
                "Channel:",
                info.get("title", "Unknown")
            )

            st.write(
                "Subscribers:",
                stats.get("subscriberCount", "Hidden")
            )

            st.write(
                "Total views:",
                stats.get("viewCount", "0")
            )

        else:

            st.warning("Not connected yet.")

    except Exception as e:

        st.error(f"Could not load channel: {e}")


# --------------------------------------------------
# CONNECTION BUTTON
# --------------------------------------------------

def connect_button(channel_key):

    try:

        existing = supabase.table(
            "youtube_connections"
        ).select(
            "channel_key"
        ).eq(
            "channel_key",
            channel_key
        ).execute()

        if existing.data:

            st.success("Saved Google connection found.")

        url = start_connection(channel_key)

        st.link_button(
            f"Continue with Google — {CHANNELS[channel_key]}",
            url,
            use_container_width=True
        )

    except Exception as e:

        st.error(f"Could not start connection: {e}")


# --------------------------------------------------
# DASHBOARD
# --------------------------------------------------

if section == "Dashboard":

    st.header("Main Dashboard")

    col1, col2 = st.columns(2)

    with col1:

        st.subheader("💰 RYAN FINANCE")
        show_channel("finance")

    with col2:

        st.subheader("🧠 RYAN PSYCHOLOGY")
        show_channel("psychology")


elif section == "RYAN FINANCE":

    st.header("💰 RYAN FINANCE")

    st.info(
        "Topic Finder, Scripts, Visuals, SEO and Thumbnails"
    )

    show_channel("finance")


elif section == "RYAN PSYCHOLOGY":

    st.header("🧠 RYAN PSYCHOLOGY")

    st.info(
        "Psychology Topics, Scripts, Visuals, SEO and Thumbnails"
    )

    show_channel("psychology")


elif section == "Daily Channel Audit":

    st.header("Daily Channel Audit")

    st.info(
        "Channel performance audit will be added next."
    )


elif section == "Warnings & Approvals":

    st.header("⚠️ Warnings & Approvals")

    st.warning(
        "No YouTube changes will be made without your "
        "explicit approval."
    )


elif section == "Thumbnail Analysis":

    st.header("Thumbnail Analysis")


elif section == "All Prompts Library":

    st.header("All Prompts Library")


elif section == "Performance History":

    st.header("Performance History")


elif section == "Settings & Connections":

    st.header("⚙️ Settings & Connections")

    st.subheader("RYAN FINANCE")

    connect_button("finance")
    show_channel("finance")

    st.divider()

    st.subheader("RYAN PSYCHOLOGY")

    connect_button("psychology")
    show_channel("psychology")
