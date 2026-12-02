import hashlib
import hmac
import re
import secrets
from datetime import date, timedelta
from io import BytesIO

import requests
import streamlit as st
from PIL import Image, ImageFilter, ImageStat
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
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

SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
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
    "thumbnail_analytics_errors": {},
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
        if channel_key not in CHANNELS:
            return None, None
        payload = f"{channel_key}.{nonce}"
        expected = hmac.new(
            CLIENT_SECRET.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None, None
        return channel_key, derive_code_verifier(channel_key, nonce)
    except (ValueError, AttributeError):
        return None, None


def start_connection(channel_key):
    state = create_state(channel_key)
    _, nonce, _ = state.split(".", 2)
    verifier = derive_code_verifier(channel_key, nonce)
    flow = Flow.from_client_config(
        CLIENT_CONFIG,
        scopes=SCOPES,
        code_verifier=verifier,
    )
    flow.redirect_uri = REDIRECT_URI
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        include_granted_scopes="true",
        state=state,
    )
    return auth_url


def save_refresh_token(channel_key, refresh_token):
    existing = (
        supabase.table("youtube_connections")
        .select("refresh_token")
        .eq("channel_key", channel_key)
        .execute()
    )
    if not refresh_token:
        if existing.data:
            refresh_token = existing.data[0]["refresh_token"]
        else:
            raise RuntimeError(
                "Google did not provide a refresh token. Please reconnect."
            )

    supabase.table("youtube_connections").upsert(
        {
            "channel_key": channel_key,
            "channel_name": CHANNELS[channel_key],
            "refresh_token": refresh_token,
        },
        on_conflict="channel_key",
    ).execute()
    return refresh_token


def load_channel(channel_key):
    if channel_key in st.session_state.connected_channels:
        cached = st.session_state.connected_channels[channel_key]
        credentials = cached.get("credentials")
        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        return cached

    response = (
        supabase.table("youtube_connections")
        .select("refresh_token")
        .eq("channel_key", channel_key)
        .execute()
    )
    if not response.data:
        return None

    credentials = Credentials(
        token=None,
        refresh_token=response.data[0]["refresh_token"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=SCOPES,
    )
    credentials.refresh(Request())
    youtube = build("youtube", "v3", credentials=credentials)
    result = youtube.channels().list(
        part="snippet,statistics,contentDetails", mine=True
    ).execute()
    if not result.get("items"):
        return None

    data = {"credentials": credentials, "info": result["items"][0]}
    st.session_state.connected_channels[channel_key] = data
    return data


def get_youtube_service(channel_key):
    data = load_channel(channel_key)
    if not data:
        return None, None
    credentials = data["credentials"]
    if credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
    return build("youtube", "v3", credentials=credentials), data


# Process Google OAuth return parameters, if present.
params = st.query_params
code_param = params.get("code")
returned_state = params.get("state")
oauth_error = params.get("error")
oauth_error_description = params.get("error_description")

if oauth_error:
    st.error(f"Google connection error: {oauth_error}")
    if oauth_error_description:
        st.warning(oauth_error_description)
elif code_param and returned_state:
    channel_key, code_verifier = verify_state(returned_state)
    if not channel_key:
        st.error("Connection security check failed. Please start again.")
    else:
        try:
            flow = Flow.from_client_config(
                CLIENT_CONFIG,
                scopes=SCOPES,
                code_verifier=code_verifier,
            )
            flow.redirect_uri = REDIRECT_URI
            flow.fetch_token(code=code_param)
            credentials = flow.credentials
            youtube = build("youtube", "v3", credentials=credentials)
            result = youtube.channels().list(
                part="snippet,statistics,contentDetails", mine=True
            ).execute()
            if result.get("items"):
                channel_info = result["items"][0]
                save_refresh_token(channel_key, credentials.refresh_token)
                st.session_state.connected_channels[channel_key] = {
                    "credentials": credentials,
                    "info": channel_info,
                }
                st.query_params.clear()
                st.success(f"{CHANNELS[channel_key]} connected and saved!")
                st.rerun()
            else:
                st.error("No YouTube channel found in this Google account.")
        except HttpError as exc:
            st.error(f"YouTube API error: {exc}")
        except Exception as exc:
            st.error(f"Connection failed: {exc}")


# --------------------------------------------------
# VIDEO RETRIEVAL
# --------------------------------------------------
def get_thumbnail_url(thumbnails):
    for size in ("maxres", "standard", "high", "medium", "default"):
        if thumbnails.get(size, {}).get("url"):
            return thumbnails[size]["url"]
    return None


def get_latest_videos(youtube, channel_data, limit=50):
    uploads_playlist = (
        channel_data["info"]
        .get("contentDetails", {})
        .get("relatedPlaylists", {})
        .get("uploads")
    )
    if not uploads_playlist:
        return []

    playlist_result = youtube.playlistItems().list(
        part="snippet",
        playlistId=uploads_playlist,
        maxResults=min(limit, 50),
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

    result = youtube.videos().list(
        part="snippet,statistics", id=",".join(video_ids)
    ).execute()
    videos = []
    for item in result.get("items", []):
        snippet = item.get("snippet", {})
        stats = item.get("statistics", {})
        views = int(stats.get("viewCount", 0))
        likes = int(stats.get("likeCount", 0))
        comments = int(stats.get("commentCount", 0))
        videos.append(
            {
                "id": item.get("id"),
                "title": snippet.get("title", "Untitled video"),
                "views": views,
                "likes": likes,
                "comments": comments,
                "engagement": ((likes + comments) / views * 100) if views else 0,
                "published": snippet.get("publishedAt", ""),
                "thumbnail_url": get_thumbnail_url(snippet.get("thumbnails", {})),
            }
        )
    return videos


# --------------------------------------------------
# DAILY AUDIT AND HISTORY
# --------------------------------------------------
def get_previous_audit(channel_key, today):
    response = (
        supabase.table("daily_audit_history")
        .select("audit_date,subscribers,total_views,video_count")
        .eq("channel_key", channel_key)
        .lt("audit_date", today)
        .order("audit_date", desc=True)
        .limit(1)
        .execute()
    )
    return response.data[0] if response.data else None


def save_daily_audit(channel_key, audit_data):
    supabase.table("daily_audit_history").upsert(
        {
            "channel_key": channel_key,
            "audit_date": date.today().isoformat(),
            "subscribers": audit_data["subscribers"],
            "total_views": audit_data["total_views"],
            "video_count": audit_data["video_count"],
        },
        on_conflict="channel_key,audit_date",
    ).execute()


def run_channel_audit(channel_key):
    youtube, channel_data = get_youtube_service(channel_key)
    if not youtube or not channel_data:
        raise RuntimeError("Channel is not connected.")

    result = youtube.channels().list(
        part="snippet,statistics,contentDetails", mine=True
    ).execute()
    if not result.get("items"):
        raise RuntimeError("YouTube channel information not found.")

    channel = result["items"][0]
    stats = channel.get("statistics", {})
    today = date.today().isoformat()
    audit = {
        "channel_name": channel.get("snippet", {}).get("title", CHANNELS[channel_key]),
        "subscribers": int(stats.get("subscriberCount", 0)),
        "total_views": int(stats.get("viewCount", 0)),
        "video_count": int(stats.get("videoCount", 0)),
        "recent_videos": get_latest_videos(youtube, {"info": channel}, limit=5),
        "previous": get_previous_audit(channel_key, today),
        "audit_date": today,
    }
    save_daily_audit(channel_key, audit)
    return audit


# --------------------------------------------------
# VIDEO PERFORMANCE ANALYSIS
# --------------------------------------------------
def run_video_analysis(channel_key):
    youtube, channel_data = get_youtube_service(channel_key)
    if not youtube or not channel_data:
        raise RuntimeError("Channel is not connected.")

    videos = get_latest_videos(youtube, channel_data, limit=50)
    if not videos:
        raise RuntimeError("No public videos found for analysis.")

    average_views = sum(video["views"] for video in videos) / len(videos)
    by_views = sorted(videos, key=lambda video: video["views"], reverse=True)
    by_engagement = sorted(
        videos, key=lambda video: video["engagement"], reverse=True
    )
    for video in videos:
        ratio = video["views"] / average_views if average_views else 0
        if ratio >= 1.25:
            video["performance"] = "Above channel average"
            video["recommendation"] = "Study this video's topic, title and format."
        elif ratio <= 0.50:
            video["performance"] = "Below channel average"
            video["recommendation"] = (
                "Review topic demand, title clarity and thumbnail relevance."
            )
        else:
            video["performance"] = "Near channel average"
            video["recommendation"] = (
                "Monitor performance and compare similar videos."
            )

    return {
        "channel_name": CHANNELS[channel_key],
        "videos": videos,
        "average_views": average_views,
        "top_views": by_views[:5],
        "top_engagement": by_engagement[:5],
        "video_count_analyzed": len(videos),
        "analysis_date": date.today().isoformat(),
    }


# --------------------------------------------------
# THUMBNAIL REVIEW AND GENERATION
# --------------------------------------------------
def analyze_thumbnail_image(image):
    image = image.convert("RGB")
    width, height = image.size
    gray = image.convert("L")
    brightness = ImageStat.Stat(gray).mean[0]
    contrast = ImageStat.Stat(gray).stddev[0]
    edge_image = gray.filter(ImageFilter.FIND_EDGES)
    sharpness = ImageStat.Stat(edge_image).mean[0]
    saturation = ImageStat.Stat(image.convert("HSV")).mean[1]
    score = 100
    suggestions = []

    if width < 1280 or height < 720:
        score -= 20
        suggestions.append("Image resolution is below 1280 × 720.")
    ratio = width / height if height else 0
    if not 1.70 <= ratio <= 1.80:
        score -= 10
        suggestions.append("Use a 16:9 aspect ratio.")
    if brightness < 65:
        score -= 10
        suggestions.append("Image may be too dark.")
    elif brightness > 205:
        score -= 8
        suggestions.append("Image may be too bright.")
    if contrast < 35:
        score -= 12
        suggestions.append(
            "Contrast is low; subject/background separation may be weak."
        )
    if sharpness < 8:
        score -= 10
        suggestions.append("Image may look soft or blurry.")
    if saturation > 180:
        score -= 5
        suggestions.append("Colors may be overly saturated.")

    return {
        "width": width,
        "height": height,
        "brightness": brightness,
        "contrast": contrast,
        "sharpness": sharpness,
        "saturation": saturation,
        "score": max(0, score),
        "suggestions": suggestions,
    }


def make_thumbnail_idea(channel_key, title, review):
    """Return a practical written redesign brief based on the video title."""
    title_lower = title.lower()
    short_text = " ".join(
        word for word in re.findall(r"[A-Za-z0-9']+", title.upper())
        if word not in {
            "THE", "A", "AN", "AND", "OR", "OF", "TO", "IN", "ON",
            "FOR", "WITH", "HOW", "WHY", "WHAT", "IS", "ARE", "WAS",
            "WERE", "THIS", "THAT", "YOUR", "YOU", "FROM", "AT", "BY",
        }
    )
    short_text = " ".join(short_text.split()[:4]) or "THE BIG PROBLEM"

    if channel_key == "finance":
        if any(word in title_lower for word in ["bank", "svb", "collapse", "crisis"]):
            subject = "A large, instantly recognisable bank building with a dramatic crack or a falling bank sign; keep the visual focused on one clear banking-crisis idea."
        elif any(word in title_lower for word in ["inflation", "price", "cost", "raise", "salary", "pay"]):
            subject = "A simple wallet or paycheck beside sharply rising price tags, with one obvious visual showing money losing purchasing power."
        elif any(word in title_lower for word in ["stock", "ipo", "invest", "market", "share"]):
            subject = "One bold stock-market symbol or company-building visual paired with a clear upward or downward price movement; avoid tiny chart details."
        elif any(word in title_lower for word in ["debt", "bond", "loan", "credit"]):
            subject = "A large debt document or loan bill with a heavy weight/chain visual, making the financial burden obvious at a glance."
        else:
            subject = "Choose one large object that represents the main financial subject in the video, then show one clear consequence or conflict beside it."
        character = "Place the permanent RYAN FINANCE stickman beside the main object, reacting to it; keep the character secondary so the finance subject remains the focal point."
        palette = "Use the channel's dark red, black and off-white palette, with red reserved for the key warning or important detail."
    else:
        if any(word in title_lower for word in ["present bias", "procrast", "delay", "future"]):
            subject = "Show the character choosing an immediately tempting reward while a larger future reward sits visibly farther away; make the choice understandable without reading."
        elif any(word in title_lower for word in ["anxiety", "fear", "stress", "worry"]):
            subject = "Show the psychology character facing one oversized thought cloud or simple pressure symbol, with a clear emotional expression and very few extra objects."
        elif any(word in title_lower for word in ["habit", "motivation", "discipline", "routine"]):
            subject = "Show one simple repeated-action metaphor, such as a small loop of steps or a habit chain, with the character taking the first step."
        elif any(word in title_lower for word in ["relationship", "people", "social", "friend"]):
            subject = "Show two simple characters with a clear emotional or communication cue between them; keep the interaction as the main focal point."
        else:
            subject = "Choose one relatable everyday situation that demonstrates the video's psychological idea, with the character clearly showing the central emotion or decision."
        character = "Use the permanent RYAN PSYCHOLOGY hoodie character as the main subject; keep the pose and facial expression directly connected to the video's idea."
        palette = "Keep the clean white/off-white background and black-and-white character style, using a restrained red accent only to highlight the key idea."

    problems = review.get("suggestions", []) if review else ["The thumbnail could not be downloaded for technical inspection."]
    if not problems:
        problems = ["The basic file checks passed, but this thumbnail was flagged for a manual visual review."]

    return {
        "short_text": short_text[:34],
        "subject": subject,
        "character": character,
        "palette": palette,
        "problems": problems,
        "layout": "Use one dominant focal point, a simple background, and large readable text of 2–4 words. Keep important elements away from the edges so they remain clear on a small mobile screen.",
    }


def fetch_thumbnail(url):
    if not url:
        return None
    response = requests.get(url, timeout=20)
    response.raise_for_status()
    return Image.open(BytesIO(response.content)).convert("RGB")



def get_video_analytics(channel_key, days=28):
    """Fetch read-only video-level YouTube Analytics for the recent period."""
    channel_data = load_channel(channel_key)
    if not channel_data:
        raise RuntimeError("Channel is not connected.")
    credentials = channel_data["credentials"]
    if credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
    analytics = build("youtubeAnalytics", "v2", credentials=credentials)
    end_date = date.today()
    start_date = end_date - timedelta(days=days)
    response = analytics.reports().query(
        ids="channel==MINE",
        startDate=start_date.isoformat(),
        endDate=end_date.isoformat(),
        metrics=(
            "views,estimatedMinutesWatched,averageViewDuration,"
            "impressions,impressionsClickThroughRate"
        ),
        dimensions="video",
        sort="-impressions",
        maxResults=200,
    ).execute()

    headers = [item.get("name") for item in response.get("columnHeaders", [])]
    result = {}
    for row in response.get("rows", []):
        values = dict(zip(headers, row))
        video_id = values.get("video")
        if not video_id:
            continue
        result[video_id] = {
            "views_28d": int(values.get("views", 0) or 0),
            "watch_minutes_28d": float(values.get("estimatedMinutesWatched", 0) or 0),
            "avg_view_duration": float(values.get("averageViewDuration", 0) or 0),
            "impressions_28d": int(values.get("impressions", 0) or 0),
            "ctr_28d": float(values.get("impressionsClickThroughRate", 0) or 0),
        }
    return result, start_date.isoformat(), end_date.isoformat()


def scan_channel_thumbnails(channel_key):
    youtube, channel_data = get_youtube_service(channel_key)
    if not youtube or not channel_data:
        raise RuntimeError("Channel is not connected.")

    videos = get_latest_videos(youtube, channel_data, limit=50)

    # Analytics is optional for the technical scan. If the new permission has
    # not yet been granted, keep the scan usable and show a reconnect message.
    analytics_by_video = {}
    try:
        analytics_by_video, analytics_start, analytics_end = get_video_analytics(
            channel_key, days=28
        )
        st.session_state.thumbnail_analytics_errors.pop(channel_key, None)
    except Exception as exc:
        st.session_state.thumbnail_analytics_errors[channel_key] = str(exc)
        analytics_start = (date.today() - timedelta(days=28)).isoformat()
        analytics_end = date.today().isoformat()

    ctr_values = [
        item["ctr_28d"]
        for item in analytics_by_video.values()
        if item["impressions_28d"] >= 300
    ]
    ctr_values.sort()
    median_ctr = ctr_values[len(ctr_values) // 2] if ctr_values else None

    for video in videos:
        try:
            image = fetch_thumbnail(video.get("thumbnail_url"))
            video["review"] = analyze_thumbnail_image(image) if image else None
        except Exception as exc:
            video["review"] = None
            video["thumbnail_error"] = str(exc)
        video["analytics"] = analytics_by_video.get(video["id"])
        video["median_channel_ctr"] = median_ctr
        video["analytics_period"] = f"{analytics_start} to {analytics_end}"
        analytics = video.get("analytics")
        video["low_ctr_flag"] = bool(
            analytics
            and analytics["impressions_28d"] >= 300
            and median_ctr is not None
            and median_ctr > 0
            and analytics["ctr_28d"] < median_ctr * 0.75
        )
    st.session_state.thumbnail_videos[channel_key] = videos
    return videos


# --------------------------------------------------
# DISPLAY HELPERS
# --------------------------------------------------
def show_channel(channel_key):
    try:
        data = load_channel(channel_key)
        if data:
            info = data["info"]["snippet"]
            stats = data["info"].get("statistics", {})
            st.success("Connected — Saved Permanently")
            st.write("Channel:", info.get("title", "Unknown"))
            st.write("Subscribers:", stats.get("subscriberCount", "Hidden"))
            st.write("Total views:", stats.get("viewCount", "0"))
        else:
            st.warning("Not connected yet.")
    except Exception as exc:
        st.error(f"Could not load channel: {exc}")


def connect_button(channel_key):
    try:
        existing = (
            supabase.table("youtube_connections")
            .select("channel_key")
            .eq("channel_key", channel_key)
            .execute()
        )
        if existing.data:
            st.success("Saved Google connection found.")
            st.link_button(
                f"Continue with Google — {CHANNELS[channel_key]}",
                start_connection(channel_key),
                use_container_width=True,
            )
        else:
            st.info("No saved connection found. Connect this channel first.")
            st.link_button(
                f"Connect Google — {CHANNELS[channel_key]}",
                start_connection(channel_key),
                use_container_width=True,
            )
    except Exception as exc:
        st.error(f"Could not start connection: {exc}")


def display_audit(audit):
    st.subheader(audit["channel_name"])
    col1, col2, col3 = st.columns(3)
    col1.metric("Subscribers", f'{audit["subscribers"]:,}')
    col2.metric("Total Views", f'{audit["total_views"]:,}')
    col3.metric("Total Videos", f'{audit["video_count"]:,}')
    previous = audit.get("previous")
    if previous:
        st.caption(
            "Compared with previous saved audit: "
            f'{previous["audit_date"]}'
        )
        col1, col2, col3 = st.columns(3)
        col1.metric(
            "Subscriber Change",
            f'{audit["subscribers"] - int(previous.get("subscribers", 0)):+,}',
        )
        col2.metric(
            "View Change",
            f'{audit["total_views"] - int(previous.get("total_views", 0)):+,}',
        )
        col3.metric(
            "Video Change",
            f'{audit["video_count"] - int(previous.get("video_count", 0)):+,}',
        )
    else:
        st.info("This is the first saved audit. Future audits will show comparisons.")

    st.markdown("**Recent 5 Videos**")
    for index, video in enumerate(audit["recent_videos"], 1):
        with st.expander(f'{index}. {video["title"]}'):
            st.write(f'Views: {video["views"]:,}')
            st.write(f'Likes: {video["likes"]:,}')
            st.write(f'Comments: {video["comments"]:,}')
            st.write(f'Engagement: {video["engagement"]:.2f}%')
            st.caption(f'Published: {video["published"]}')
    st.caption(f'Audit date: {audit["audit_date"]}')


def display_video_analysis(analysis):
    st.subheader(analysis["channel_name"])
    st.caption(
        f'Analysis date: {analysis["analysis_date"]} | '
        f'Videos analyzed: {analysis["video_count_analyzed"]}'
    )
    col1, col2 = st.columns(2)
    col1.metric("Average Views", f'{analysis["average_views"]:,.0f}')
    col2.metric("Videos Analyzed", analysis["video_count_analyzed"])
    st.info(
        "Comparisons use average lifetime views of the latest videos. "
        "They do not measure daily view growth."
    )
    for heading, key in [
        ("🏆 Top 5 Videos by Views", "top_views"),
        ("❤️ Top 5 by Engagement Rate", "top_engagement"),
        ("🔍 All Video Performance Results", "videos"),
    ]:
        st.markdown(f"### {heading}")
        for index, video in enumerate(analysis[key], 1):
            with st.expander(f'{index}. {video["title"]}'):
                st.write(f'Views: {video["views"]:,}')
                st.write(f'Likes: {video["likes"]:,}')
                st.write(f'Comments: {video["comments"]:,}')
                st.write(f'Engagement rate: {video["engagement"]:.2f}%')
                if "performance" in video:
                    st.write(f'**{video["performance"]}**')
                    st.write(video["recommendation"])
                st.caption(f'Published: {video["published"]}')


def display_thumbnail_manager(channel_key):
    st.header("🖼️ Thumbnail Problem Checker")
    st.write(
        "Scan the latest 50 videos and show only thumbnails with detected issues. "
        "For each flagged video, the app explains the issue and gives a written redesign idea."
    )
    st.info(
        "The checker combines basic image-quality checks with the last 28 days of "
        "YouTube Analytics (impressions, CTR, views and watch time). Low CTR can mean "
        "the title/thumbnail combination is underperforming; it does not prove the "
        "thumbnail alone caused low views."
    )
    if not load_channel(channel_key):
        st.error(f"{CHANNELS[channel_key]} is not connected.")
        return

    if st.button(
        f"SCAN LATEST 50 — {CHANNELS[channel_key]}",
        key=f"scan_{channel_key}",
        type="primary",
        use_container_width=True,
    ):
        try:
            with st.spinner(f"Checking {CHANNELS[channel_key]} thumbnails..."):
                scan_channel_thumbnails(channel_key)
            st.success("Scan completed.")
        except Exception as exc:
            st.error(f"Could not scan thumbnails: {exc}")

    videos = st.session_state.thumbnail_videos.get(channel_key, [])
    if not videos:
        st.info("Press the scan button to check the latest 50 thumbnails.")
        return

    analytics_error = st.session_state.thumbnail_analytics_errors.get(channel_key)
    if analytics_error:
        st.warning(
            "YouTube Analytics permission is not active yet. Reconnect this channel "
            "using the Google button in Settings & Connections, approve the Analytics "
            "read-only permission, then scan again."
        )
        with st.expander("Analytics connection details"):
            st.code(analytics_error)

    flagged = []
    for video in videos:
        review = video.get("review")
        if (
            review is None
            or review.get("score", 100) < 80
            or video.get("low_ctr_flag", False)
        ):
            flagged.append(video)

    if not flagged:
        if analytics_error:
            st.info(
                "No technical thumbnail issues were detected. CTR-based review is "
                "not available until Analytics permission is granted."
            )
        else:
            st.success(
                f"No thumbnail or low-CTR warning was detected in the latest {len(videos)} videos for the last 28 days."
            )
        return

    st.warning(f"{len(flagged)} thumbnail(s) need attention. Only these videos are shown.")
    for index, video in enumerate(flagged, 1):
        review = video.get("review")
        idea = make_thumbnail_idea(channel_key, video.get("title", "Untitled video"), review)
        with st.expander(f"{index}. {video.get('title', 'Untitled video')}", expanded=True):
            st.write(f"Lifetime views: {video.get('views', 0):,} | Published: {video.get('published', 'Unknown')}")
            analytics = video.get("analytics")
            if analytics:
                a1, a2, a3, a4, a5 = st.columns(5)
                a1.metric("28-day impressions", f"{analytics['impressions_28d']:,}")
                a2.metric("28-day CTR", f"{analytics['ctr_28d']:.2f}%")
                a3.metric("28-day views", f"{analytics['views_28d']:,}")
                a4.metric("Watch time", f"{analytics['watch_minutes_28d']:.1f} min")
                duration_seconds = int(analytics["avg_view_duration"])
                duration_text = f"{duration_seconds // 60}:{duration_seconds % 60:02d}"
                a5.metric("Avg view duration", duration_text)
                st.caption(
                    f"Analytics period: {video.get('analytics_period', 'last 28 days')}. "
                    "CTR is for the title + thumbnail together, not the thumbnail alone."
                )
                if video.get("low_ctr_flag"):
                    st.warning(
                        "CTR is at least 25% below the median CTR of videos with "
                        "300+ impressions on this channel. Review the thumbnail and title together."
                    )
            elif not analytics_error:
                st.caption("No video-level Analytics row was returned for this video in the selected period.")
            if video.get("thumbnail_url"):
                st.image(
                    video["thumbnail_url"],
                    caption="Current thumbnail — flagged for review",
                    use_container_width=True,
                )
            else:
                st.warning("Current thumbnail image is unavailable.")

            if review:
                col1, col2, col3 = st.columns(3)
                col1.metric("Technical score", f"{review['score']}/100")
                col2.metric("Resolution", f"{review['width']} × {review['height']}")
                col3.metric("Contrast", f"{review['contrast']:.1f}")
                st.markdown("**Detected problems**")
                for problem in idea["problems"]:
                    st.write(f"• {problem}")
            else:
                st.error("The thumbnail could not be downloaded, so its technical quality could not be checked.")
                for problem in idea["problems"]:
                    st.write(f"• {problem}")

            if video.get("low_ctr_flag"):
                idea["problems"].append(
                    "Recent impressions CTR is materially below this channel's median. "
                    "This is a title-and-thumbnail packaging warning, not proof that the thumbnail alone caused low views."
                )
                st.markdown("**Performance diagnosis**")
                st.write(
                    "The video is receiving impressions but fewer viewers are clicking "
                    "than comparable channel videos. Test a clearer single visual idea, "
                    "stronger subject separation and 2–4 large words; also review the title."
                )

            st.markdown("### Suggested new thumbnail design")
            st.markdown(f"**Main visual:** {idea['subject']}")
            st.markdown(f"**RYAN character:** {idea['character']}")
            st.markdown(f"**Suggested thumbnail text:** `{idea['short_text']}`")
            st.markdown(f"**Layout:** {idea['layout']}")
            st.markdown(f"**Brand style:** {idea['palette']}")
            st.caption("This is advice only. The app will not generate or change any YouTube thumbnail.")


# --------------------------------------------------
# MAIN MENU AND APP PAGES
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
        "Thumbnail Manager",
        "All Prompts Library",
        "Performance History",
        "Settings & Connections",
    ],
)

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
    st.info("Topic Finder, Scripts, Visuals, SEO and Thumbnails")
    show_channel("finance")

elif section == "RYAN PSYCHOLOGY":
    st.header("🧠 RYAN PSYCHOLOGY")
    st.info("Psychology Topics, Scripts, Visuals, SEO and Thumbnails")
    show_channel("psychology")

elif section == "Daily Channel Audit":
    st.header("📊 Daily Channel Audit")
    st.write("Fetch current channel performance and save a daily snapshot.")
    st.warning(
        "This audit only reads YouTube data. It does not change your videos "
        "or channel settings."
    )
    if st.button(
        "RUN DAILY AUDIT — BOTH CHANNELS",
        type="primary",
        use_container_width=True,
    ):
        for channel_key in CHANNELS:
            try:
                with st.spinner(f"Auditing {CHANNELS[channel_key]}..."):
                    result = run_channel_audit(channel_key)
                st.session_state.audit_results[channel_key] = result
                st.success(f'{CHANNELS[channel_key]} audit completed and saved.')
            except Exception as exc:
                st.error(f'{CHANNELS[channel_key]} audit failed: {exc}')

    for channel_key in CHANNELS:
        audit = st.session_state.audit_results.get(channel_key)
        if audit:
            st.divider()
            display_audit(audit)

elif section == "Video Performance Analysis":
    st.header("🎬 Video Performance Analysis")
    st.write("Analyze the latest videos using views, likes and comments.")
    st.warning("This section only reads public video statistics. It does not edit videos.")
    if st.button(
        "ANALYZE BOTH CHANNELS",
        type="primary",
        use_container_width=True,
    ):
        for channel_key in CHANNELS:
            try:
                with st.spinner(f'Analyzing {CHANNELS[channel_key]} videos...'):
                    result = run_video_analysis(channel_key)
                st.session_state.video_analysis_results[channel_key] = result
                st.success(f'{CHANNELS[channel_key]} analysis completed.')
            except Exception as exc:
                st.error(f'{CHANNELS[channel_key]} analysis failed: {exc}')

    for channel_key in CHANNELS:
        analysis = st.session_state.video_analysis_results.get(channel_key)
        if analysis:
            st.divider()
            display_video_analysis(analysis)

elif section == "Warnings & Approvals":
    st.header("⚠️ Warnings & Approvals")
    st.warning("No YouTube changes will be made without your explicit approval.")
    st.info("Thumbnail Manager only reports flagged videos and written redesign ideas. It does not generate or update thumbnails.")

elif section == "Thumbnail Manager":
    st.header("🖼️ Thumbnail Manager")
    st.caption("Manage thumbnails for both YouTube channels.")
    tab1, tab2 = st.tabs(["💰 RYAN FINANCE", "🧠 RYAN PSYCHOLOGY"])
    with tab1:
        display_thumbnail_manager("finance")
    with tab2:
        display_thumbnail_manager("psychology")

elif section == "All Prompts Library":
    st.header("All Prompts Library")
    st.info("Your prompt library will be added in a later step.")

elif section == "Performance History":
    st.header("📈 Performance History")
    try:
        history = (
            supabase.table("daily_audit_history")
            .select("*")
            .order("audit_date", desc=True)
            .limit(50)
            .execute()
        )
        if history.data:
            for item in history.data:
                channel_name = CHANNELS.get(
                    item["channel_key"], item["channel_key"]
                )
                st.write(f'**{channel_name}** — {item["audit_date"]}')
                col1, col2, col3 = st.columns(3)
                col1.metric(
                    "Subscribers", f'{int(item.get("subscribers", 0)):,}'
                )
                col2.metric("Views", f'{int(item.get("total_views", 0)):,}')
                col3.metric("Videos", f'{int(item.get("video_count", 0)):,}')
                st.divider()
        else:
            st.info("No audit history yet. Run your first Daily Channel Audit.")
    except Exception as exc:
        st.error(f"Could not load performance history: {exc}")

elif section == "Settings & Connections":
    st.header("⚙️ Settings & Connections")
    st.subheader("RYAN FINANCE")
    connect_button("finance")
    show_channel("finance")
    st.divider()
    st.subheader("RYAN PSYCHOLOGY")
    connect_button("psychology")
    show_channel("psychology")
