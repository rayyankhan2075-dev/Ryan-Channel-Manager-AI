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


def load_font(size, bold=True):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make_short_thumbnail_text(title):
    clean = re.sub(r"[^A-Za-z0-9' ]", " ", title.upper())
    words = clean.split()
    stop = {
        "THE", "A", "AN", "AND", "OR", "OF", "TO", "IN", "ON", "FOR",
        "WITH", "HOW", "WHY", "WHAT", "IS", "ARE", "WAS", "WERE",
        "THIS", "THAT", "YOUR", "YOU", "FROM", "AT", "BY", "IT",
    }
    selected = [word for word in words if word not in stop][:4]
    if not selected:
        selected = words[:4]
    return " ".join(selected)[:42] if selected else "WATCH NOW"


def draw_ryan_stickman(draw, x, y, scale=1.0, color=(20, 20, 20)):
    line_width = max(4, int(7 * scale))
    radius = int(48 * scale)
    cx, cy = int(x), int(y)
    draw.ellipse(
        (cx - radius, cy - radius, cx + radius, cy + radius),
        outline=color,
        width=line_width,
    )
    eye_radius = max(3, int(5 * scale))
    draw.ellipse(
        (cx - 18, cy - 10, cx - 18 + 2 * eye_radius, cy - 10 + 2 * eye_radius),
        fill=color,
    )
    draw.ellipse(
        (cx + 12, cy - 10, cx + 12 + 2 * eye_radius, cy - 10 + 2 * eye_radius),
        fill=color,
    )
    draw.arc(
        (cx - 16, cy + 3, cx + 16, cy + 28),
        start=10,
        end=170,
        fill=color,
        width=max(3, int(4 * scale)),
    )
    top = cy + radius + int(8 * scale)
    body_end = top + int(125 * scale)
    draw.line((cx, top, cx, body_end), fill=color, width=line_width)
    draw.line(
        (cx, top + int(25 * scale), cx - int(65 * scale), top + int(95 * scale)),
        fill=color,
        width=line_width,
    )
    draw.line(
        (cx, top + int(25 * scale), cx + int(65 * scale), top + int(95 * scale)),
        fill=color,
        width=line_width,
    )
    draw.line(
        (cx, body_end, cx - int(48 * scale), body_end + int(85 * scale)),
        fill=color,
        width=line_width,
    )
    draw.line(
        (cx, body_end, cx + int(48 * scale), body_end + int(85 * scale)),
        fill=color,
        width=line_width,
    )


def fit_title_lines(draw, text, font, max_width, max_lines=3):
    words = text.split()
    lines = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:22].rstrip()
    return lines or ["WATCH NOW"]


def generate_branded_thumbnail(channel_key, title, source_image=None):
    width, height = 1280, 720
    offwhite = (248, 247, 242)
    canvas = Image.new("RGB", (width, height), offwhite)
    draw = ImageDraw.Draw(canvas)
    red = (145, 20, 30) if channel_key == "finance" else (145, 35, 42)
    black = (18, 18, 18) if channel_key == "finance" else (25, 25, 25)
    brand = "RYAN FINANCE" if channel_key == "finance" else "RYAN PSYCHOLOGY"

    draw.rectangle((0, 0, 24, height), fill=red)
    draw.rounded_rectangle((68, 105, 520, 158), radius=12, fill=black)
    draw.text((88, 116), brand, font=load_font(28), fill=offwhite)
    title_text = make_short_thumbnail_text(title)
    title_font = load_font(76)
    lines = fit_title_lines(draw, title_text, title_font, 720, max_lines=3)
    y = 235
    for index, line in enumerate(lines):
        draw.text(
            (75, y),
            line,
            font=title_font,
            fill=red if index == len(lines) - 1 else black,
        )
        y += 100

    if source_image is not None:
        try:
            thumb = source_image.convert("RGB")
            thumb.thumbnail((330, 190))
            x0, y0 = 850, 470
            draw.rounded_rectangle(
                (x0 - 8, y0 - 8, x0 + 346, y0 + 206), radius=18, fill=red
            )
            canvas.paste(thumb, (x0, y0))
        except Exception:
            pass

    draw_ryan_stickman(draw, 1010, 230, scale=1.0, color=black)
    draw.rounded_rectangle((75, 625, 450, 675), radius=12, fill=red)
    draw.text(
        (96, 635),
        "WATCH THE EXPLANATION",
        font=load_font(22),
        fill=(255, 255, 255),
    )
    output = BytesIO()
    canvas.save(output, format="JPEG", quality=94, optimize=True)
    output.seek(0)
    return output


def fetch_thumbnail(url):
    if not url:
        return None
    response = requests.get(url, timeout=20)
    response.raise_for_status()
    return Image.open(BytesIO(response.content)).convert("RGB")


def scan_channel_thumbnails(channel_key):
    youtube, channel_data = get_youtube_service(channel_key)
    if not youtube or not channel_data:
        raise RuntimeError("Channel is not connected.")

    videos = get_latest_videos(youtube, channel_data, limit=50)
    for video in videos:
        try:
            image = fetch_thumbnail(video.get("thumbnail_url"))
            video["review"] = analyze_thumbnail_image(image) if image else None
        except Exception as exc:
            video["review"] = None
            video["thumbnail_error"] = str(exc)
    st.session_state.thumbnail_videos[channel_key] = videos
    return videos


def upload_thumbnail_to_youtube(channel_key, video_id, image_bytes):
    youtube, channel_data = get_youtube_service(channel_key)
    if not youtube or not channel_data:
        raise RuntimeError("Channel is not connected.")
    image_bytes.seek(0)
    media = MediaIoBaseUpload(
        image_bytes, mimetype="image/jpeg", resumable=False
    )
    youtube.thumbnails().set(videoId=video_id, media_body=media).execute()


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
    st.header("🖼️ Thumbnail Manager")
    st.write(
        "Scan existing YouTube thumbnails, review basic technical signals, "
        "create a branded replacement preview, and update only after approval."
    )
    st.warning(
        "The quality review is rule-based, not a prediction of CTR or a "
        "semantic AI judgement. The built-in generator creates a local "
        "branded template using the video title and RYAN-style stick figure; "
        "it does not create photorealistic AI artwork."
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
            with st.spinner(f"Loading {CHANNELS[channel_key]} thumbnails..."):
                scan_channel_thumbnails(channel_key)
            st.success("Thumbnail scan completed.")
        except Exception as exc:
            st.error(f"Could not scan thumbnails: {exc}")

    videos = st.session_state.thumbnail_videos.get(channel_key, [])
    if not videos:
        st.info("Press the scan button to load this channel's latest thumbnails.")
        return

    st.caption(f"{len(videos)} videos loaded. Choose a video to create a replacement.")
    for video in videos:
        video_id = video["id"]
        review = video.get("review")
        with st.expander(video["title"], expanded=False):
            st.write(f'Views: {video["views"]:,} | Published: {video["published"]}')
            if video.get("thumbnail_url"):
                st.image(
                    video["thumbnail_url"],
                    caption="Current YouTube thumbnail",
                    use_container_width=True,
                )
            else:
                st.warning("Current thumbnail URL was not available.")

            if review:
                col1, col2, col3 = st.columns(3)
                col1.metric("Technical score", f'{review["score"]}/100')
                col2.metric(
                    "Resolution", f'{review["width"]} × {review["height"]}'
                )
                col3.metric("Contrast", f'{review["contrast"]:.1f}')
                if review["score"] < 70:
                    st.warning("Technical review: consider improving this thumbnail.")
                else:
                    st.success("No major technical issue detected by basic checks.")
                for suggestion in review["suggestions"]:
                    st.write(f"• {suggestion}")
            else:
                st.info("Technical review unavailable for this thumbnail.")

            draft_key = f"{channel_key}_{video_id}"
            if st.button(
                "GENERATE NEW BRANDED THUMBNAIL",
                key=f"generate_{draft_key}",
                use_container_width=True,
            ):
                try:
                    source = fetch_thumbnail(video.get("thumbnail_url"))
                    draft = generate_branded_thumbnail(
                        channel_key, video["title"], source
                    )
                    st.session_state.thumbnail_drafts[draft_key] = draft.getvalue()
                    st.success("New thumbnail preview generated.")
                except Exception as exc:
                    st.error(f"Could not generate preview: {exc}")

            draft_bytes = st.session_state.thumbnail_drafts.get(draft_key)
            if draft_bytes:
                st.markdown("### Replacement Preview")
                st.image(
                    draft_bytes,
                    caption="New proposed thumbnail",
                    use_container_width=True,
                )
                st.download_button(
                    "DOWNLOAD PREVIEW",
                    data=draft_bytes,
                    file_name=f"{channel_key}_{video_id}_thumbnail.jpg",
                    mime="image/jpeg",
                    key=f"download_{draft_key}",
                )
                st.warning(
                    "YouTube par change sirf neeche approval button dabane ke "
                    "baad hoga. Preview ko pehle check kar lein."
                )
                approved = st.checkbox(
                    "I reviewed this preview and approve updating this exact video.",
                    key=f"confirm_{draft_key}",
                )
                if st.button(
                    "APPROVE & UPDATE THIS VIDEO",
                    key=f"approve_{draft_key}",
                    type="primary",
                    disabled=not approved,
                    use_container_width=True,
                ):
                    try:
                        with st.spinner("Uploading approved thumbnail to YouTube..."):
                            upload_thumbnail_to_youtube(
                                channel_key, video_id, BytesIO(draft_bytes)
                            )
                        st.success(
                            "YouTube accepted the thumbnail update for this video."
                        )
                        del st.session_state.thumbnail_drafts[draft_key]
                        st.session_state.thumbnail_videos[channel_key] = []
                        st.rerun()
                    except HttpError as exc:
                        st.error(
                            "YouTube could not update this thumbnail. Check YouTube "
                            "API quota, channel permissions, and thumbnail eligibility. "
                            f"Details: {exc}"
                        )
                    except Exception as exc:
                        st.error(f"Thumbnail update failed: {exc}")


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
    st.info(
        "Recommendations are advisory. Thumbnail changes require a separate "
        "video-specific approval in Thumbnail Manager."
    )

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
