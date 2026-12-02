
import streamlit as st
import secrets
import hmac
import hashlib
from datetime import date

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

SCOPES = ["https://www.googleapis.com/auth/youtube"]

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

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)


# --------------------------------------------------
# SESSION STORAGE
# --------------------------------------------------

if "connected_channels" not in st.session_state:
    st.session_state.connected_channels = {}

if "audit_results" not in st.session_state:
    st.session_state.audit_results = {}

if "video_analysis_results" not in st.session_state:
    st.session_state.video_analysis_results = {}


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

        return channel_key, derive_code_verifier(
            channel_key,
            nonce
        )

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
# SAVE REFRESH TOKEN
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
# LOAD SAVED CHANNEL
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
        part="snippet,statistics,contentDetails",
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
                part="snippet,statistics,contentDetails",
                mine=True
            ).execute()

            if result.get("items"):
                channel_info = result["items"][0]

                save_refresh_token(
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
# YOUTUBE SERVICE
# --------------------------------------------------

def get_youtube_service(channel_key):
    data = load_channel(channel_key)

    if not data:
        return None, None

    credentials = data["credentials"]

    if credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())

    youtube = build(
        "youtube",
        "v3",
        credentials=credentials
    )

    return youtube, data


# --------------------------------------------------
# GET LATEST VIDEOS
# --------------------------------------------------

def get_latest_videos(youtube, channel_data, limit=50):
    channel = channel_data["info"]

    uploads_playlist = (
        channel.get("contentDetails", {})
        .get("relatedPlaylists", {})
        .get("uploads")
    )

    if not uploads_playlist:
        return []

    playlist_result = youtube.playlistItems().list(
        part="snippet",
        playlistId=uploads_playlist,
        maxResults=min(limit, 50)
    ).execute()

    video_ids = []

    for item in playlist_result.get("items", []):
        video_id = (
            item.get("snippet", {})
            .get("resourceId", {})
            .get("videoId")
        )

        if video_id:
            video_ids.append(video_id)

    if not video_ids:
        return []

    videos_result = youtube.videos().list(
        part="snippet,statistics",
        id=",".join(video_ids)
    ).execute()

    videos = []

    for video in videos_result.get("items", []):
        snippet = video.get("snippet", {})
        stats = video.get("statistics", {})

        views = int(stats.get("viewCount", 0))
        likes = int(stats.get("likeCount", 0))
        comments = int(stats.get("commentCount", 0))

        engagement = (
            ((likes + comments) / views) * 100
            if views > 0 else 0
        )

        videos.append({
            "id": video.get("id"),
            "title": snippet.get("title", "Untitled video"),
            "views": views,
            "likes": likes,
            "comments": comments,
            "engagement": engagement,
            "published": snippet.get("publishedAt", "")
        })

    return videos


# --------------------------------------------------
# DAILY AUDIT HISTORY
# --------------------------------------------------

def get_previous_audit(channel_key, today):
    response = supabase.table(
        "daily_audit_history"
    ).select(
        "audit_date,subscribers,total_views,video_count"
    ).eq(
        "channel_key",
        channel_key
    ).lt(
        "audit_date",
        today
    ).order(
        "audit_date",
        desc=True
    ).limit(1).execute()

    if response.data:
        return response.data[0]

    return None


def save_daily_audit(channel_key, audit_data):
    today = date.today().isoformat()

    supabase.table(
        "daily_audit_history"
    ).upsert(
        {
            "channel_key": channel_key,
            "audit_date": today,
            "subscribers": audit_data["subscribers"],
            "total_views": audit_data["total_views"],
            "video_count": audit_data["video_count"]
        },
        on_conflict="channel_key,audit_date"
    ).execute()


# --------------------------------------------------
# RUN DAILY CHANNEL AUDIT
# --------------------------------------------------

def run_channel_audit(channel_key):
    youtube, channel_data = get_youtube_service(channel_key)

    if not youtube or not channel_data:
        raise Exception("Channel is not connected.")

    channel_result = youtube.channels().list(
        part="snippet,statistics,contentDetails",
        mine=True
    ).execute()

    if not channel_result.get("items"):
        raise Exception("YouTube channel information not found.")

    channel = channel_result["items"][0]
    stats = channel.get("statistics", {})

    subscribers = int(stats.get("subscriberCount", 0))
    total_views = int(stats.get("viewCount", 0))
    video_count = int(stats.get("videoCount", 0))

    videos = get_latest_videos(
        youtube,
        {"info": channel},
        limit=5
    )

    today = date.today().isoformat()
    previous = get_previous_audit(channel_key, today)

    audit_data = {
        "channel_name": channel.get(
            "snippet", {}
        ).get("title", CHANNELS[channel_key]),
        "subscribers": subscribers,
        "total_views": total_views,
        "video_count": video_count,
        "recent_videos": videos,
        "previous": previous,
        "audit_date": today
    }

    save_daily_audit(channel_key, audit_data)

    return audit_data


# --------------------------------------------------
# RUN VIDEO PERFORMANCE ANALYSIS
# --------------------------------------------------

def run_video_analysis(channel_key):
    youtube, channel_data = get_youtube_service(channel_key)

    if not youtube or not channel_data:
        raise Exception("Channel is not connected.")

    videos = get_latest_videos(
        youtube,
        channel_data,
        limit=50
    )

    if not videos:
        raise Exception("No public videos found for analysis.")

    view_values = [video["views"] for video in videos]
    average_views = sum(view_values) / len(view_values)

    sorted_by_views = sorted(
        videos,
        key=lambda item: item["views"],
        reverse=True
    )

    sorted_by_engagement = sorted(
        videos,
        key=lambda item: item["engagement"],
        reverse=True
    )

    for video in videos:
        if average_views > 0:
            ratio = video["views"] / average_views

            if ratio >= 1.25:
                video["performance"] = "Above channel average"
                video["recommendation"] = (
                    "Study this video's topic, title and format "
                    "to identify what may have worked."
                )

            elif ratio <= 0.50:
                video["performance"] = "Below channel average"
                video["recommendation"] = (
                    "Review topic demand, title clarity and "
                    "thumbnail relevance before considering changes."
                )

            else:
                video["performance"] = "Near channel average"
                video["recommendation"] = (
                    "Monitor performance and compare with similar videos."
                )

        else:
            video["performance"] = "Not enough view data"
            video["recommendation"] = (
                "Collect more views before drawing conclusions."
            )

    return {
        "channel_name": CHANNELS[channel_key],
        "videos": videos,
        "average_views": average_views,
        "top_views": sorted_by_views[:5],
        "top_engagement": sorted_by_engagement[:5],
        "video_count_analyzed": len(videos),
        "analysis_date": date.today().isoformat()
    }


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

            st.write("Channel:", info.get("title", "Unknown"))
            st.write(
                "Subscribers:",
                stats.get("subscriberCount", "Hidden")
            )
            st.write("Total views:", stats.get("viewCount", "0"))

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
# DISPLAY DAILY AUDIT
# --------------------------------------------------

def display_audit(channel_key, audit):
    st.subheader(audit["channel_name"])

    col1, col2, col3 = st.columns(3)

    col1.metric("Subscribers", f'{audit["subscribers"]:,}')
    col2.metric("Total Views", f'{audit["total_views"]:,}')
    col3.metric("Total Videos", f'{audit["video_count"]:,}')

    previous = audit.get("previous")

    if previous:
        st.caption(
            f'Compared with previous saved audit: '
            f'{previous["audit_date"]}'
        )

        sub_change = (
            audit["subscribers"] -
            int(previous.get("subscribers", 0))
        )

        view_change = (
            audit["total_views"] -
            int(previous.get("total_views", 0))
        )

        video_change = (
            audit["video_count"] -
            int(previous.get("video_count", 0))
        )

        c1, c2, c3 = st.columns(3)

        c1.metric("Subscriber Change", f"{sub_change:+,}")
        c2.metric("View Change", f"{view_change:+,}")
        c3.metric("Video Change", f"{video_change:+,}")

        if sub_change < 0:
            st.warning("Subscriber count decreased.")

        if view_change < 0:
            st.warning("Total view count decreased.")

    else:
        st.info(
            "This is the first saved audit. "
            "Future audits will show comparisons."
        )

    st.markdown("**Recent 5 Videos**")

    for index, video in enumerate(
        audit["recent_videos"],
        start=1
    ):
        with st.expander(f'{index}. {video["title"]}'):
            st.write(f'Views: {video["views"]:,}')
            st.write(f'Likes: {video["likes"]:,}')
            st.write(f'Comments: {video["comments"]:,}')
            st.write(f'Engagement: {video["engagement"]:.2f}%')
            st.caption(f'Published: {video["published"]}')

    st.caption(f'Audit date: {audit["audit_date"]}')


# --------------------------------------------------
# DISPLAY VIDEO PERFORMANCE ANALYSIS
# --------------------------------------------------

def display_video_analysis(analysis):
    st.subheader(analysis["channel_name"])

    st.caption(
        f'Analysis date: {analysis["analysis_date"]} '
        f'| Videos analyzed: {analysis["video_count_analyzed"]}'
    )

    col1, col2 = st.columns(2)

    col1.metric(
        "Average Views",
        f'{analysis["average_views"]:,.0f}'
    )

    col2.metric(
        "Videos Analyzed",
        analysis["video_count_analyzed"]
    )

    st.info(
        "Comparisons use the average lifetime views of the latest "
        "videos analyzed. They do not measure daily view growth."
    )

    st.markdown("### 🏆 Top 5 Videos by Views")

    for index, video in enumerate(
        analysis["top_views"],
        start=1
    ):
        with st.expander(f'{index}. {video["title"]}'):
            st.write(f'Views: {video["views"]:,}')
            st.write(f'Likes: {video["likes"]:,}')
            st.write(f'Comments: {video["comments"]:,}')
            st.write(f'Engagement rate: {video["engagement"]:.2f}%')

    st.markdown("### ❤️ Top 5 by Engagement Rate")

    for index, video in enumerate(
        analysis["top_engagement"],
        start=1
    ):
        with st.expander(f'{index}. {video["title"]}'):
            st.write(f'Engagement rate: {video["engagement"]:.2f}%')
            st.write(f'Views: {video["views"]:,}')
            st.write(f'Likes: {video["likes"]:,}')
            st.write(f'Comments: {video["comments"]:,}')

    st.markdown("### 🔍 All Video Performance Results")

    for index, video in enumerate(analysis["videos"], start=1):
        with st.expander(f'{index}. {video["title"]}'):
            st.write(f'Views: {video["views"]:,}')
            st.write(f'Likes: {video["likes"]:,}')
            st.write(f'Comments: {video["comments"]:,}')
            st.write(
                f'Engagement rate: {video["engagement"]:.2f}%'
            )

            if video["performance"] == "Above channel average":
                st.success(video["performance"])

            elif video["performance"] == "Below channel average":
                st.warning(video["performance"])

            else:
                st.info(video["performance"])

            st.write("**Recommendation:**")
            st.write(video["recommendation"])

            st.caption(f'Published: {video["published"]}')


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
        "Video Performance Analysis",
        "Warnings & Approvals",
        "Thumbnail Analysis",
        "All Prompts Library",
        "Performance History",
        "Settings & Connections"
    ]
)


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


# --------------------------------------------------
# RYAN FINANCE
# --------------------------------------------------

elif section == "RYAN FINANCE":
    st.header("💰 RYAN FINANCE")

    st.info(
        "Topic Finder, Scripts, Visuals, SEO and Thumbnails"
    )

    show_channel("finance")


# --------------------------------------------------
# RYAN PSYCHOLOGY
# --------------------------------------------------

elif section == "RYAN PSYCHOLOGY":
    st.header("🧠 RYAN PSYCHOLOGY")

    st.info(
        "Psychology Topics, Scripts, Visuals, SEO and Thumbnails"
    )

    show_channel("psychology")


# --------------------------------------------------
# DAILY CHANNEL AUDIT
# --------------------------------------------------

elif section == "Daily Channel Audit":
    st.header("📊 Daily Channel Audit")

    st.write(
        "Fetch current channel performance and save a daily snapshot."
    )

    st.warning(
        "This audit only reads YouTube data. "
        "It does not change your videos or channel settings."
    )

    if st.button(
        "RUN DAILY AUDIT — BOTH CHANNELS",
        type="primary",
        use_container_width=True
    ):
        for channel_key in CHANNELS:
            try:
                with st.spinner(
                    f"Auditing {CHANNELS[channel_key]}..."
                ):
                    result = run_channel_audit(channel_key)

                    st.session_state.audit_results[channel_key] = result

                st.success(
                    f'{CHANNELS[channel_key]} audit completed and saved.'
                )

            except Exception as e:
                st.error(
                    f'{CHANNELS[channel_key]} audit failed: {e}'
                )

    for channel_key in CHANNELS:
        audit = st.session_state.audit_results.get(channel_key)

        if audit:
            st.divider()
            display_audit(channel_key, audit)


# --------------------------------------------------
# VIDEO PERFORMANCE ANALYSIS
# --------------------------------------------------

elif section == "Video Performance Analysis":
    st.header("🎬 Video Performance Analysis")

    st.write(
        "Analyze the latest videos on both channels "
        "using views, likes and comments."
    )

    st.warning(
        "This section only reads public video statistics. "
        "It does not edit, delete or change any YouTube video."
    )

    if st.button(
        "ANALYZE BOTH CHANNELS",
        type="primary",
        use_container_width=True
    ):
        for channel_key in CHANNELS:
            try:
                with st.spinner(
                    f'Analyzing {CHANNELS[channel_key]} videos...'
                ):
                    result = run_video_analysis(channel_key)

                    st.session_state.video_analysis_results[
                        channel_key
                    ] = result

                st.success(
                    f'{CHANNELS[channel_key]} analysis completed.'
                )

            except Exception as e:
                st.error(
                    f'{CHANNELS[channel_key]} analysis failed: {e}'
                )

    for channel_key in CHANNELS:
        analysis = st.session_state.video_analysis_results.get(
            channel_key
        )

        if analysis:
            st.divider()
            display_video_analysis(analysis)


# --------------------------------------------------
# WARNINGS & APPROVALS
# --------------------------------------------------

elif section == "Warnings & Approvals":
    st.header("⚠️ Warnings & Approvals")

    st.warning(
        "No YouTube changes will be made without your "
        "explicit approval."
    )

    st.info(
        "Video and channel recommendations are advisory only. "
        "No changes are applied automatically."
    )


# --------------------------------------------------
# THUMBNAIL ANALYSIS
# --------------------------------------------------

elif section == "Thumbnail Analysis":
    st.header("Thumbnail Analysis")
    st.info("Thumbnail analysis tools will be added in a later step.")


# --------------------------------------------------
# ALL PROMPTS LIBRARY
# --------------------------------------------------

elif section == "All Prompts Library":
    st.header("All Prompts Library")
    st.info("Your prompt library will be added in a later step.")


# --------------------------------------------------
# PERFORMANCE HISTORY
# --------------------------------------------------

elif section == "Performance History":
    st.header("📈 Performance History")

    try:
        history = supabase.table(
            "daily_audit_history"
        ).select(
            "*"
        ).order(
            "audit_date",
            desc=True
        ).limit(50).execute()

        if history.data:
            for item in history.data:
                st.write(
                    f'**{CHANNELS.get(item["channel_key"], item["channel_key"])}** '
                    f'— {item["audit_date"]}'
                )

                c1, c2, c3 = st.columns(3)

                c1.metric(
                    "Subscribers",
                    f'{int(item.get("subscribers", 0)):,}'
                )

                c2.metric(
                    "Views",
                    f'{int(item.get("total_views", 0)):,}'
                )

                c3.metric(
                    "Videos",
                    f'{int(item.get("video_count", 0)):,}'
                )

                st.divider()

        else:
            st.info(
                "No audit history yet. Run your first Daily Channel Audit."
            )

    except Exception as e:
        st.error(f"Could not load performance history: {e}")


# --------------------------------------------------
# SETTINGS & CONNECTIONS
# --------------------------------------------------

elif section == "Settings & Connections":
    st.header("⚙️ Settings & Connections")

    st.subheader("RYAN FINANCE")
    connect_button("finance")
    show_channel("finance")

    st.divider()

    st.subheader("RYAN PSYCHOLOGY")
    connect_button("psychology")
    show_channel("psychology")
