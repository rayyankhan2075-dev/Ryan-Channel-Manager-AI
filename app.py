
import streamlit as st
import secrets
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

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

CLIENT_CONFIG = {
    "web": {
        "client_id": st.secrets["google"]["client_id"],
        "client_secret": st.secrets["google"]["client_secret"],
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [REDIRECT_URI]
    }
}

def start_connection(channel):
    state = secrets.token_urlsafe(24)

    flow = Flow.from_client_config(
        CLIENT_CONFIG,
        scopes=SCOPES,
        state=state
    )
    flow.redirect_uri = REDIRECT_URI

    auth_url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent"
    )

    st.session_state["oauth_states"][state] = channel
    return auth_url


if "oauth_states" not in st.session_state:
    st.session_state["oauth_states"] = {}

if "connected_channels" not in st.session_state:
    st.session_state["connected_channels"] = {}

# Handle Google's OAuth response
params = st.query_params
code = params.get("code")
returned_state = params.get("state")

if code and returned_state:
    channel = st.session_state["oauth_states"].get(returned_state)

    if channel:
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
                st.session_state["connected_channels"][channel] = {
                    "credentials": credentials,
                    "info": result["items"][0]
                }
                st.success(f"{channel} connected successfully!")
            else:
                st.error("No YouTube channel found in this Google account.")

            del st.session_state["oauth_states"][returned_state]
            st.query_params.clear()

        except Exception as e:
            st.error(f"Connection failed: {e}")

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

def show_channel(channel):
    data = st.session_state["connected_channels"].get(channel)

    if data:
        info = data["info"]["snippet"]
        stats = data["info"].get("statistics", {})

        st.success("Connected")
        st.write("Channel:", info["title"])
        st.write("Subscribers:", stats.get("subscriberCount", "Hidden"))
        st.write("Total views:", stats.get("viewCount", "0"))
    else:
        st.warning("Not connected yet.")

def connect_button(channel):
    if channel not in st.session_state["connected_channels"]:
        if st.button(f"Connect {channel}"):
            url = start_connection(channel)
            st.link_button("Continue with Google", url)

if section == "Dashboard":
    st.header("Main Dashboard")
    col1, col2 = st.columns(2)

    with col1:
        st.subheader("💰 RYAN FINANCE")
        show_channel("RYAN FINANCE")

    with col2:
        st.subheader("🧠 RYAN PSYCHOLOGY")
        show_channel("RYAN PSYCHOLOGY")

elif section == "RYAN FINANCE":
    st.header("💰 RYAN FINANCE")
    st.info("Topic Finder, Scripts, Visuals, SEO and Thumbnails")

elif section == "RYAN PSYCHOLOGY":
    st.header("🧠 RYAN PSYCHOLOGY")
    st.info("Psychology Topics, Scripts, Visuals, SEO and Thumbnails")

elif section == "Daily Channel Audit":
    st.header("Daily Channel Audit")
    st.info("Channel performance audit will be added next.")

elif section == "Warnings & Approvals":
    st.header("⚠️ Warnings & Approvals")
    st.warning("No YouTube changes will be made without your explicit approval.")

elif section == "Thumbnail Analysis":
    st.header("Thumbnail Analysis")

elif section == "All Prompts Library":
    st.header("All Prompts Library")

elif section == "Performance History":
    st.header("Performance History")

elif section == "Settings & Connections":
    st.header("⚙️ Settings & Connections")

    st.subheader("RYAN FINANCE")
    connect_button("RYAN FINANCE")
    show_channel("RYAN FINANCE")

    st.divider()

    st.subheader("RYAN PSYCHOLOGY")
    connect_button("RYAN PSYCHOLOGY")
    show_channel("RYAN PSYCHOLOGY")
