
import streamlit as st
import secrets
import hmac
import hashlib

from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

st.set_page_config(
    page_title="RYAN CHANNEL MANAGER AI",
    page_icon="🎯",
    layout="wide"
)

st.title("🎯 RYAN CHANNEL MANAGER AI")
st.caption("Two-Channel YouTube Management Studio")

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

# Google credentials
CLIENT_ID = st.secrets["google"]["client_id"]
CLIENT_SECRET = st.secrets["google"]["client_secret"]

CLIENT_CONFIG = {
    "web": {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [REDIRECT_URI]
    }
}

# Session storage
if "connected_channels" not in st.session_state:
    st.session_state.connected_channels = {}

if "oauth_states" not in st.session_state:
    st.session_state.oauth_states = {}


# Secure OAuth state
def create_state(channel_key):
    nonce = secrets.token_urlsafe(24)
    payload = f"{channel_key}.{nonce}"

    signature = hmac.new(
        CLIENT_SECRET.encode(),
        payload.encode(),
        hashlib.sha256
    ).hexdigest()

    return f"{payload}.{signature}"


def verify_state(state):
    try:
        channel_key, nonce, signature = state.split(".", 2)

        if channel_key not in CHANNELS:
            return None

        payload = f"{channel_key}.{nonce}"

        expected = hmac.new(
            CLIENT_SECRET.encode(),
            payload.encode(),
            hashlib.sha256
        ).hexdigest()

        if hmac.compare_digest(signature, expected):
            return channel_key

    except Exception:
        return None

    return None


# Start Google connection
def start_connection(channel_key):
    state = create_state(channel_key)

    flow = Flow.from_client_config(
        CLIENT_CONFIG,
        scopes=SCOPES,
        state=state
    )

    flow.redirect_uri = REDIRECT_URI

    auth_url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        include_granted_scopes="true"
    )

    st.session_state.oauth_states[state] = channel_key

    return auth_url


# Google callback
params = st.query_params

code = params.get("code")
returned_state = params.get("state")
oauth_error = params.get("error")
oauth_error_description = params.get("error_description")

if oauth_error:
    st.error(f"Google connection error: {oauth_error}")

    if oauth_error_description:
        st.warning(
            f"Google error details: {oauth_error_description}"
        )

    st.info(
        "Google ne authorization complete nahi ki. "
        "Upar di gayi exact error details check karein."
    )

elif code and returned_state:

    channel_key = verify_state(returned_state)

    saved_channel = st.session_state.oauth_states.get(
        returned_state
    )

    if not channel_key or saved_channel != channel_key:
        st.error(
            "Connection security check failed. "
            "Please start a new connection."
        )

    else:
        try:
            flow = Flow.from_client_config(
                CLIENT_CONFIG,
                scopes=SCOPES,
                state=returned_state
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

                st.session_state.connected_channels[channel_key] = {
                    "credentials": credentials,
                    "info": channel_info
                }

                st.session_state.oauth_states.pop(
                    returned_state,
                    None
                )

                st.query_params.clear()

                st.success(
                    f"{CHANNELS[channel_key]} connected successfully!"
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


# Sidebar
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


# Display channel information
def show_channel(channel_key):

    data = st.session_state.connected_channels.get(
        channel_key
    )

    if data:
        info = data["info"]["snippet"]
        stats = data["info"].get("statistics", {})

        st.success("Connected")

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


# Connection button
def connect_button(channel_key):

    if channel_key not in st.session_state.connected_channels:

        try:
            url = start_connection(channel_key)

            st.link_button(
                f"Continue with Google — {CHANNELS[channel_key]}",
                url,
                use_container_width=True
            )

        except Exception as e:
            st.error(f"Could not start connection: {e}")


# Dashboard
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


elif section == "RYAN PSYCHOLOGY":

    st.header("🧠 RYAN PSYCHOLOGY")
    st.info(
        "Psychology Topics, Scripts, Visuals, SEO and Thumbnails"
    )


elif section == "Daily Channel Audit":

    st.header("Daily Channel Audit")
    st.info("Channel performance audit will be added next.")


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
