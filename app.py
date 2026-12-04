import streamlit as st
import secrets
import hmac
import hashlib
import re
import time
from datetime import date
from io import BytesIO

import requests
from PIL import Image, ImageStat, ImageFilter, ImageDraw, ImageFont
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
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
REDIRECT_URI = "https://ryan-channel-manager-ai-q6sghqxsz8rphfendtngkz.streamlit.app/"

CHANNELS = {
    "finance": "RYAN FINANCE",
    "psychology": "RYAN PSYCHOLOGY"
}

CLIENT_ID = st.secrets["google"]["client_id"]
CLIENT_SECRET = st.secrets["google"]["client_secret"]
SUPABASE_URL = st.secrets["supabase"]["url"]
SUPABASE_KEY = st.secrets["supabase"]["service_role_key"]
GEMINI_API_KEY = st.secrets.get("GOOGLE_GEMINI_API_KEY", st.secrets.get("supabase", {}).get("GOOGLE_GEMINI_API_KEY", ""))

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

for key, default in {
    "connected_channels": {},
    "audit_results": {},
    "video_analysis_results": {},
    "thumbnail_videos": {},
    "thumbnail_drafts": {},
    "video_seo_results": {},
    "daily_outputs": {},
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


# --------------------------------------------------
# SECURE OAUTH STATE AND PKCE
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


# --------------------------------------------------
# GOOGLE CONNECTION
# --------------------------------------------------

def start_connection(channel_key):
    state = create_state(channel_key)
    _, nonce, _ = state.split(".", 2)
    code_verifier = derive_code_verifier(channel_key, nonce)
    flow = Flow.from_client_config(
        CLIENT_CONFIG, scopes=SCOPES, code_verifier=code_verifier
    )
    flow.redirect_uri = REDIRECT_URI
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        include_granted_scopes="true",
        state=state
    )
    return auth_url


def save_refresh_token(channel_key, refresh_token):
    existing = supabase.table("youtube_connections").select(
        "refresh_token"
    ).eq("channel_key", channel_key).execute()

    if not refresh_token:
        if existing.data:
            refresh_token = existing.data[0]["refresh_token"]
        else:
            raise Exception(
                "Google did not provide a refresh token. Please reconnect."
            )

    supabase.table("youtube_connections").upsert(
        {
            "channel_key": channel_key,
            "channel_name": CHANNELS[channel_key],
            "refresh_token": refresh_token
        },
        on_conflict="channel_key"
    ).execute()
    return refresh_token


def load_channel(channel_key):
    if channel_key in st.session_state.connected_channels:
        cached = st.session_state.connected_channels[channel_key]
        credentials = cached.get("credentials")
        try:
            if credentials and credentials.expired and credentials.refresh_token:
                credentials.refresh(Request())
            return cached
        except Exception as exc:
            st.session_state.connected_channels.pop(channel_key, None)
            st.session_state[f"connection_error_{channel_key}"] = str(exc)
            return None
    try:
        response = supabase.table("youtube_connections").select(
            "refresh_token"
        ).eq("channel_key", channel_key).execute()
        if not response.data or not response.data[0].get("refresh_token"):
            return None
        credentials = Credentials(
            token=None,
            refresh_token=response.data[0]["refresh_token"],
            token_uri="https://oauth2.googleapis.com/token",
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            scopes=SCOPES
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
        st.session_state.pop(f"connection_error_{channel_key}", None)
        return data
    except Exception as exc:
        st.session_state.connected_channels.pop(channel_key, None)
        st.session_state[f"connection_error_{channel_key}"] = str(exc)
        return None


# --------------------------------------------------
# GOOGLE OAUTH CALLBACK
# --------------------------------------------------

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
                CLIENT_CONFIG, scopes=SCOPES, code_verifier=code_verifier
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
                    "info": channel_info
                }
                st.query_params.clear()
                st.success(f"{CHANNELS[channel_key]} connected and saved!")
                st.rerun()
            else:
                st.error("No YouTube channel found in this Google account.")
        except HttpError as e:
            st.error(f"YouTube API error: {e}")
        except Exception as e:
            st.error(f"Connection failed: {e}")


# --------------------------------------------------
# YOUTUBE SERVICE AND VIDEO RETRIEVAL
# --------------------------------------------------

def get_youtube_service(channel_key):
    data = load_channel(channel_key)
    if not data:
        return None, None
    credentials = data["credentials"]
    try:
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        return build("youtube", "v3", credentials=credentials), data
    except Exception as exc:
        st.session_state.connected_channels.pop(channel_key, None)
        st.session_state[f"connection_error_{channel_key}"] = str(exc)
        return None, None


def get_latest_videos(youtube, channel_data, limit=None):
    """Retrieve every upload when limit=None; otherwise retrieve up to limit."""
    uploads_playlist = (
        channel_data["info"].get("contentDetails", {})
        .get("relatedPlaylists", {}).get("uploads")
    )
    if not uploads_playlist:
        return []

    video_ids = []
    page_token = None
    while True:
        request_args = {
            "part": "snippet",
            "playlistId": uploads_playlist,
            "maxResults": 50,
        }
        if page_token:
            request_args["pageToken"] = page_token
        page = youtube.playlistItems().list(**request_args).execute()
        for item in page.get("items", []):
            video_id = item.get("snippet", {}).get("resourceId", {}).get("videoId")
            if video_id:
                video_ids.append(video_id)
                if limit and len(video_ids) >= limit:
                    break
        if (limit and len(video_ids) >= limit) or not page.get("nextPageToken"):
            break
        page_token = page.get("nextPageToken")

    videos = []
    for offset in range(0, len(video_ids), 50):
        ids = video_ids[offset:offset + 50]
        result = youtube.videos().list(
            part="snippet,statistics,contentDetails,status",
            id=",".join(ids)
        ).execute()
        for item in result.get("items", []):
            snippet = item.get("snippet", {})
            stats = item.get("statistics", {})
            views = int(stats.get("viewCount", 0))
            likes = int(stats.get("likeCount", 0))
            comments = int(stats.get("commentCount", 0))
            videos.append({
                "id": item.get("id"),
                "title": snippet.get("title", "Untitled video"),
                "description": snippet.get("description", ""),
                "tags": snippet.get("tags", []),
                "category_id": snippet.get("categoryId", ""),
                "default_language": snippet.get("defaultLanguage", ""),
                "views": views,
                "likes": likes,
                "comments": comments,
                "engagement": ((likes + comments) / views * 100) if views else 0,
                "published": snippet.get("publishedAt", ""),
                "thumbnail_url": get_thumbnail_url(snippet.get("thumbnails", {})),
                "duration": item.get("contentDetails", {}).get("duration", ""),
                "privacy_status": item.get("status", {}).get("privacyStatus", ""),
            })
    # Keep playlist order (newest first), not API batch order assumptions.
    order = {video_id: index for index, video_id in enumerate(video_ids)}
    videos.sort(key=lambda v: order.get(v["id"], 10**9))
    return videos


def get_thumbnail_url(thumbnails):
    for size in ("maxres", "standard", "high", "medium", "default"):
        if thumbnails.get(size, {}).get("url"):
            return thumbnails[size]["url"]
    return None


# --------------------------------------------------
# DAILY AUDIT HISTORY
# --------------------------------------------------

def get_previous_audit(channel_key, today):
    response = supabase.table("daily_audit_history").select(
        "audit_date,subscribers,total_views,video_count"
    ).eq("channel_key", channel_key).lt(
        "audit_date", today
    ).order("audit_date", desc=True).limit(1).execute()
    return response.data[0] if response.data else None


def save_daily_audit(channel_key, audit_data):
    supabase.table("daily_audit_history").upsert(
        {
            "channel_key": channel_key,
            "audit_date": date.today().isoformat(),
            "subscribers": audit_data["subscribers"],
            "total_views": audit_data["total_views"],
            "video_count": audit_data["video_count"]
        },
        on_conflict="channel_key,audit_date"
    ).execute()


def run_channel_audit(channel_key):
    youtube, channel_data = get_youtube_service(channel_key)
    if not youtube or not channel_data:
        raise Exception("Channel is not connected.")

    result = youtube.channels().list(
        part="snippet,statistics,contentDetails", mine=True
    ).execute()
    if not result.get("items"):
        raise Exception("YouTube channel information not found.")

    channel = result["items"][0]
    stats = channel.get("statistics", {})
    today = date.today().isoformat()
    audit = {
        "channel_name": channel.get("snippet", {}).get(
            "title", CHANNELS[channel_key]
        ),
        "subscribers": int(stats.get("subscriberCount", 0)),
        "total_views": int(stats.get("viewCount", 0)),
        "video_count": int(stats.get("videoCount", 0)),
        "recent_videos": get_latest_videos(
            youtube, {"info": channel}, limit=5
        ),
        "previous": get_previous_audit(channel_key, today),
        "audit_date": today
    }
    save_daily_audit(channel_key, audit)
    return audit


# --------------------------------------------------
# VIDEO PERFORMANCE ANALYSIS
# --------------------------------------------------

def run_video_analysis(channel_key):
    youtube, channel_data = get_youtube_service(channel_key)
    if not youtube or not channel_data:
        raise Exception("Channel is not connected.")

    videos = get_latest_videos(youtube, channel_data, limit=None)
    if not videos:
        raise Exception("No uploaded videos found for analysis.")

    average_views = sum(v["views"] for v in videos) / len(videos)
    by_views = sorted(videos, key=lambda v: v["views"], reverse=True)
    by_engagement = sorted(
        videos, key=lambda v: v["engagement"], reverse=True
    )

    for video in videos:
        ratio = video["views"] / average_views if average_views else 0
        if ratio >= 1.25:
            video["performance"] = "Above channel average"
            video["recommendation"] = (
                "Study this video's topic, title and format."
            )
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
        "analysis_date": date.today().isoformat()
    }


# --------------------------------------------------
# THUMBNAIL TECHNICAL REVIEW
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
        suggestions.append("Contrast is low; subject/background separation may be weak.")
    if sharpness < 8:
        score -= 10
        suggestions.append("Image may look soft or blurry.")
    if saturation > 180:
        score -= 5
        suggestions.append("Colors may be overly saturated.")

    return {
        "width": width, "height": height, "brightness": brightness,
        "contrast": contrast, "sharpness": sharpness,
        "saturation": saturation, "score": max(0, score),
        "suggestions": suggestions
    }


# --------------------------------------------------
# IN-APP THUMBNAIL DESIGN GENERATOR (NO PAID AI API)
# --------------------------------------------------

def load_font(size, bold=True):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def make_short_thumbnail_text(title):
    clean = re.sub(r"[^A-Za-z0-9' ]", " ", title.upper())
    words = clean.split()
    stop = {
        "THE", "A", "AN", "AND", "OR", "OF", "TO", "IN", "ON", "FOR",
        "WITH", "HOW", "WHY", "WHAT", "IS", "ARE", "WAS", "WERE",
        "THIS", "THAT", "YOUR", "YOU", "FROM", "AT", "BY", "IT"
    }
    selected = [w for w in words if w not in stop][:4]
    if not selected:
        selected = words[:4]
    return " ".join(selected)[:42] if selected else "WATCH NOW"


def draw_ryan_stickman(draw, x, y, scale=1.0, color=(20, 20, 20)):
    # Simple minimalist stick figure; intentionally not a realistic portrait.
    width = max(4, int(7 * scale))
    radius = int(48 * scale)
    cx = x
    cy = y
    draw.ellipse(
        (cx-radius, cy-radius, cx+radius, cy+radius),
        outline=color, width=width
    )
    eye_r = max(3, int(5 * scale))
    draw.ellipse((cx-18*scale, cy-10*scale,
                  cx-18*scale+2*eye_r, cy-10*scale+2*eye_r), fill=color)
    draw.ellipse((cx+12*scale, cy-10*scale,
                  cx+12*scale+2*eye_r, cy-10*scale+2*eye_r), fill=color)
    draw.arc(
        (cx-16*scale, cy+3*scale, cx+16*scale, cy+28*scale),
        start=10, end=170, fill=color, width=max(3, int(4*scale))
    )
    top = cy + radius + int(8*scale)
    body_end = top + int(125*scale)
    draw.line((cx, top, cx, body_end), fill=color, width=width)
    draw.line((cx, top+25*scale, cx-65*scale, top+95*scale),
              fill=color, width=width)
    draw.line((cx, top+25*scale, cx+65*scale, top+95*scale),
              fill=color, width=width)
    draw.line((cx, body_end, cx-48*scale, body_end+85*scale),
              fill=color, width=width)
    draw.line((cx, body_end, cx+48*scale, body_end+85*scale),
              fill=color, width=width)


def fit_title_lines(draw, text, font, max_width, max_lines=3):
    words = text.split()
    lines = []
    current = ""
    for word in words:
        test = f"{current} {word}".strip()
        if draw.textbbox((0, 0), test, font=font)[2] <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:22].rstrip()
    return lines


def generate_branded_thumbnail(channel_key, title, source_image=None):
    # Creates an original 1280x720 branded graphic locally with Pillow.
    # This is template-based design, not generative-AI image synthesis.
    W, H = 1280, 720
    canvas = Image.new("RGB", (W, H), (248, 247, 242))
    draw = ImageDraw.Draw(canvas)

    if channel_key == "finance":
        red = (145, 20, 30)
        black = (18, 18, 18)
        offwhite = (248, 247, 242)
        draw.rectangle((0, 0, 26, H), fill=red)
        draw.rectangle((65, 70, 570, 82), fill=red)
        # Small dark panel behind the brand label.
        draw.rounded_rectangle((68, 105, 430, 158), radius=12, fill=black)
        draw.text((88, 116), "RYAN FINANCE", font=load_font(28), fill=offwhite)
    else:
        red = (145, 35, 42)
        black = (25, 25, 25)
        offwhite = (250, 249, 245)
        draw.rectangle((0, 0, W, H), fill=offwhite)
        draw.rectangle((0, 0, 22, H), fill=red)
        draw.rounded_rectangle((68, 105, 500, 158), radius=12, fill=black)
        draw.text((88, 116), "RYAN PSYCHOLOGY",
                  font=load_font(28), fill=offwhite)

    text = make_short_thumbnail_text(title)
    font = load_font(76)
    lines = fit_title_lines(draw, text, font, 720, max_lines=3)
    y = 235
    for i, line in enumerate(lines):
        color = red if i == len(lines)-1 else black
        draw.text((75, y), line, font=font, fill=color,
                  stroke_width=0)
        y += 100

    # Optional small source-image strip provides a visual reference from the
    # existing thumbnail without copying it as the full new design.
    if source_image is not None:
        try:
            thumb = source_image.convert("RGB")
            thumb.thumbnail((330, 190))
            x0, y0 = 850, 470
            draw.rounded_rectangle(
                (x0-8, y0-8, x0+346, y0+206), radius=18, fill=red
            )
            canvas.paste(thumb, (x0, y0))
        except Exception:
            pass

    # Permanent minimalist RYAN-style stick figure.
    draw_ryan_stickman(draw, 1010, 230, scale=1.0, color=black)
    draw.rounded_rectangle((75, 625, 450, 675), radius=12, fill=red)
    draw.text((96, 635), "WATCH THE EXPLANATION",
              font=load_font(22), fill=(255, 255, 255))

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
        raise Exception("Channel is not connected.")
    videos = get_latest_videos(youtube, channel_data, limit=50)
    for video in videos:
        try:
            img = fetch_thumbnail(video.get("thumbnail_url"))
            video["review"] = analyze_thumbnail_image(img) if img else None
        except Exception as exc:
            video["review"] = None
            video["thumbnail_error"] = str(exc)
    st.session_state.thumbnail_videos[channel_key] = videos
    return videos


# --------------------------------------------------
# CHANNEL DISPLAY AND CONNECTION BUTTONS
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
            if st.session_state.get(f"connection_error_{channel_key}"):
                st.error("Saved Google connection is invalid or expired. Please reconnect this channel in Settings & Connections.")
            else:
                st.warning("Not connected yet.")
    except Exception as e:
        st.error(f"Could not load channel: {e}")


def connect_button(channel_key):
    try:
        existing = supabase.table("youtube_connections").select(
            "channel_key"
        ).eq("channel_key", channel_key).execute()
        if existing.data:
            st.success("Saved Google connection found.")
        st.link_button(
            f"Continue with Google — {CHANNELS[channel_key]}",
            start_connection(channel_key),
            use_container_width=True
        )
    except Exception as e:
        st.error(f"Could not start connection: {e}")


# --------------------------------------------------
# DISPLAY HELPERS
# --------------------------------------------------

def display_audit(audit):
    st.subheader(audit["channel_name"])
    c1, c2, c3 = st.columns(3)
    c1.metric("Subscribers", f'{audit["subscribers"]:,}')
    c2.metric("Total Views", f'{audit["total_views"]:,}')
    c3.metric("Total Videos", f'{audit["video_count"]:,}')

    previous = audit.get("previous")
    if previous:
        st.caption(f'Compared with previous saved audit: {previous["audit_date"]}')
        a, b, c = st.columns(3)
        a.metric("Subscriber Change",
                 f'{audit["subscribers"] - int(previous.get("subscribers", 0)):+,}')
        b.metric("View Change",
                 f'{audit["total_views"] - int(previous.get("total_views", 0)):+,}')
        c.metric("Video Change",
                 f'{audit["video_count"] - int(previous.get("video_count", 0)):+,}')
    else:
        st.info("This is the first saved audit. Future audits will show comparisons.")

    st.markdown("**Recent 5 Videos**")
    for i, video in enumerate(audit["recent_videos"], 1):
        with st.expander(f'{i}. {video["title"]}'):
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
    c1, c2 = st.columns(2)
    c1.metric("Average Views", f'{analysis["average_views"]:,.0f}')
    c2.metric("Videos Analyzed", analysis["video_count_analyzed"])
    st.info(
        "Comparisons use average lifetime views of the latest videos. "
        "They do not measure daily view growth."
    )
    for heading, key in [
        ("🏆 Top 5 Videos by Views", "top_views"),
        ("❤️ Top 5 by Engagement Rate", "top_engagement"),
        ("🔍 All Video Performance Results", "videos")
    ]:
        st.markdown(f"### {heading}")
        for i, video in enumerate(analysis[key], 1):
            with st.expander(f'{i}. {video["title"]}'):
                st.write(f'Views: {video["views"]:,}')
                st.write(f'Likes: {video["likes"]:,}')
                st.write(f'Comments: {video["comments"]:,}')
                st.write(f'Engagement rate: {video["engagement"]:.2f}%')
                if "performance" in video:
                    st.write(f'**{video["performance"]}**')
                    st.write(video["recommendation"])
                st.caption(f'Published: {video["published"]}')


# --------------------------------------------------
# VIDEO SEO MANAGER — READ-ONLY REVIEW OF ALL CHANNEL VIDEOS
# --------------------------------------------------


def get_video_analytics_map(channel_key, days=90):
    """Fetch per-video analytics in pages. Returns {} if API access is unavailable."""
    youtube, channel_data = get_youtube_service(channel_key)
    if not youtube or not channel_data:
        return {}, "Channel is not connected."
    credentials = channel_data["credentials"]
    try:
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        analytics = build("youtubeAnalytics", "v2", credentials=credentials)
        from datetime import timedelta
        end_day = date.today() - timedelta(days=3)  # allow normal analytics processing delay
        start_day = end_day - timedelta(days=days - 1)
        result_map = {}
        start_index = 1
        while True:
            report = analytics.reports().query(
                ids="channel==MINE",
                startDate=start_day.isoformat(),
                endDate=end_day.isoformat(),
                metrics="views,estimatedMinutesWatched,averageViewDuration,likes,comments",
                dimensions="video",
                sort="-views",
                startIndex=start_index,
                maxResults=200,
            ).execute()
            rows = report.get("rows", [])
            for row in rows:
                result_map[row[0]] = {
                    "period_views": float(row[1] or 0),
                    "watch_minutes": float(row[2] or 0),
                    "average_view_duration": float(row[3] or 0),
                    "period_likes": float(row[4] or 0),
                    "period_comments": float(row[5] or 0),
                }
            if len(rows) < 200:
                break
            start_index += len(rows)
        return result_map, f"YouTube Analytics: last {days} complete days through {end_day.isoformat()}"
    except Exception as exc:
        return {}, f"Analytics unavailable: {exc}"


def get_thumbnail_ctr_map(channel_key):
    """Read official thumbnail impression/CTR reporting data when a report exists."""
    youtube, channel_data = get_youtube_service(channel_key)
    if not youtube or not channel_data:
        return {}, "Channel is not connected."
    credentials = channel_data["credentials"]
    try:
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        reporting = build("youtubereporting", "v1", credentials=credentials)
        jobs = reporting.jobs().list().execute().get("jobs", [])
        reach_job = next((j for j in jobs if j.get("reportTypeId") == "channel_reach_basic_a1"), None)
        if not reach_job:
            reach_job = reporting.jobs().create(body={
                "reportTypeId": "channel_reach_basic_a1",
                "name": "RYAN Channel Manager thumbnail reach report"
            }).execute()
            return {}, "Thumbnail reach report has been requested. YouTube must generate its first report before CTR data appears."

        reports = reporting.jobs().reports().list(
            jobId=reach_job["id"],
            pageSize=10,
            includeSystemManaged=True,
        ).execute().get("reports", [])
        if not reports:
            return {}, "Thumbnail reach report is enabled but no report file is available yet."
        report = max(reports, key=lambda r: r.get("createTime", ""))
        download_url = report.get("downloadUrl")
        if not download_url:
            return {}, "YouTube has not supplied a download URL for the reach report yet."
        response = requests.get(
            download_url,
            headers={"Authorization": f"Bearer {credentials.token}"},
            timeout=60,
        )
        response.raise_for_status()
        import csv
        from io import StringIO
        reader = csv.DictReader(StringIO(response.text))
        totals = {}
        for row in reader:
            video_id = row.get("video_id") or row.get("videoId")
            if not video_id:
                continue
            impressions = int(float(row.get("video_thumbnail_impressions", 0) or 0))
            ctr_raw = float(row.get("video_thumbnail_impressions_ctr", 0) or 0)
            # Reporting API CTR is expressed as a fraction (e.g. 0.045).
            slot = totals.setdefault(video_id, {"impressions": 0, "clicks_est": 0.0})
            slot["impressions"] += impressions
            slot["clicks_est"] += impressions * ctr_raw
        for video_id, values in totals.items():
            values["ctr"] = (values["clicks_est"] / values["impressions"] * 100) if values["impressions"] else None
        return totals, "Official YouTube thumbnail impressions and CTR report loaded."
    except Exception as exc:
        return {}, f"Thumbnail CTR data unavailable: {exc}"


def gemini_video_review(channel_key, video, thumbnail_image, analytics, reach):
    """Review actual metadata and thumbnail with Gemini using bounded retries."""
    api_key = GEMINI_API_KEY
    if not api_key:
        return None, "GOOGLE_GEMINI_API_KEY is missing from Streamlit secrets."

    import base64
    import json

    prompt = f"""
You are a rigorous YouTube channel packaging and SEO auditor. Review this real video from {CHANNELS[channel_key]}.
Channel niche: {'finance and economics documentary explainers' if channel_key == 'finance' else 'human psychology and behavior explainers'}.
Use the provided real title, description, tags, thumbnail image and analytics context. Do not invent performance facts.
Judge only problems supported by the supplied evidence. Do not claim a title is bad only because it is short or long. Tags are a lower-priority discovery aid; do not exaggerate their importance.
Return ONLY valid JSON with keys: overall_status ("problem" or "no_clear_problem"), issues (array of objects with field, severity (high/medium/low), evidence, why_it_matters, recommended_fix), title_alternatives (array of 3), improved_description (complete rewritten description only if current description has a meaningful issue, otherwise empty string), improved_tags (array only if tags need correction, otherwise empty), thumbnail_review (object with what_is_visible, specific_weaknesses array, detailed_new_concept, suggested_thumbnail_text), summary.
Do not recommend misleading clickbait, false claims, keyword stuffing, or generic unrelated tags. Keep title alternatives faithful to the actual video topic. For thumbnail concept, describe clear subject, focal hierarchy, composition, contrast, and minimal text.

REAL VIDEO DATA:
Title: {video.get('title', '')}
Description: {video.get('description', '')[:5000]}
Tags: {json.dumps(video.get('tags', []), ensure_ascii=False)}
Views lifetime: {video.get('views', 0)}
Published: {video.get('published', '')}
Analytics period: {json.dumps(analytics or {}, ensure_ascii=False)}
Thumbnail performance: {json.dumps(reach or {}, ensure_ascii=False)}
"""

    parts = [{"text": prompt}]
    if thumbnail_image is not None:
        image_buffer = BytesIO()
        thumbnail_image.convert("RGB").save(image_buffer, format="JPEG", quality=88)
        parts.append({
            "inline_data": {
                "mime_type": "image/jpeg",
                "data": base64.b64encode(image_buffer.getvalue()).decode("ascii")
            }
        })

    url = (
        "https://generativelanguage.googleapis.com/v1beta/"
        "models/gemini-3.5-flash-lite:generateContent"
    )
    request_body = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json"
        }
    }

    retryable_statuses = {429, 500, 502, 503, 504}
    wait_schedule = [10, 20, 40, 60, 90]
    response = None

    for attempt in range(6):
        try:
            response = requests.post(
                url,
                headers={"x-goog-api-key": api_key},
                json=request_body,
                timeout=120
            )
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            if attempt == 5:
                raise
            time.sleep(wait_schedule[attempt])
            continue

        if response.status_code in retryable_statuses:
            if attempt == 5:
                response.raise_for_status()
            retry_after = response.headers.get("Retry-After")
            try:
                wait_seconds = float(retry_after)
            except (TypeError, ValueError):
                wait_seconds = wait_schedule[attempt]
            time.sleep(min(max(wait_seconds, 5), 120))
            continue

        response.raise_for_status()
        break

    if response is None:
        raise RuntimeError("Gemini did not return a response after automatic retries.")

    payload = response.json()
    try:
        candidate = payload["candidates"][0]["content"]["parts"]
        text_out = "\n".join(part.get("text", "") for part in candidate if part.get("text"))
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        detail = payload.get("promptFeedback") or payload.get("error") or "No candidate text returned"
        raise RuntimeError(f"Gemini returned no usable review text: {detail}") from exc

    def parse_review_json(raw_text):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.I)
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        # Recover a JSON object if Gemini added prose or code fences around it.
        start = cleaned.find("{")
        if start >= 0:
            depth = 0
            in_string = False
            escaped = False
            for pos in range(start, len(cleaned)):
                char = cleaned[pos]
                if in_string:
                    if escaped:
                        escaped = False
                    elif char == "\\":
                        escaped = True
                    elif char == '"':
                        in_string = False
                    continue
                if char == '"':
                    in_string = True
                elif char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth == 0:
                        fragment = cleaned[start:pos + 1]
                        fragment = re.sub(r",\s*([}\]])", r"\1", fragment)
                        try:
                            parsed = json.loads(fragment)
                            if isinstance(parsed, dict):
                                return parsed
                        except json.JSONDecodeError:
                            break
        raise ValueError("Gemini returned malformed JSON")

    try:
        review_data = parse_review_json(text_out)
    except ValueError:
        # Ask Gemini to repair its own malformed JSON once, without changing the review.
        repair_body = {
            "contents": [{"parts": [{"text": (
                "Convert the following content into one valid JSON object. "
                "Preserve all information exactly; do not add facts or commentary. "
                "Return JSON only.\n\n" + text_out[:18000]
            )}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}
        }
        repair_response = requests.post(
            url,
            headers={"x-goog-api-key": api_key},
            json=repair_body,
            timeout=120
        )
        repair_response.raise_for_status()
        repair_payload = repair_response.json()
        try:
            repair_text = "\n".join(
                part.get("text", "")
                for part in repair_payload["candidates"][0]["content"]["parts"]
                if part.get("text")
            )
            review_data = parse_review_json(repair_text)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError("Gemini returned malformed JSON twice; this video needs another retry.") from exc

    return review_data, "AI review completed using supplied video data and thumbnail."

def scan_video_seo_channel(channel_key):
    youtube, channel_data = get_youtube_service(channel_key)
    if not youtube or not channel_data:
        raise RuntimeError("Channel is not connected.")
    videos = get_latest_videos(youtube, channel_data, limit=None)
    if not videos:
        raise RuntimeError("No uploaded videos were found for this channel.")

    analytics_map, analytics_status = get_video_analytics_map(channel_key, days=90)
    reach_map, reach_status = get_thumbnail_ctr_map(channel_key)
    reviewed = []
    progress = st.progress(0, text=f"Preparing {len(videos)} videos...")
    for index, video in enumerate(videos, 1):
        image_obj = None
        image_error = None
        try:
            image_obj = fetch_thumbnail(video.get("thumbnail_url"))
        except Exception as exc:
            image_error = str(exc)
        analytics = analytics_map.get(video["id"], {})
        reach = reach_map.get(video["id"], {})
        try:
            review, review_status = gemini_video_review(
                channel_key, video, image_obj, analytics, reach
            )
        except Exception as exc:
            review, review_status = None, f"AI review failed: {exc}"
        item = dict(video)
        item["analytics"] = analytics
        item["reach"] = reach
        item["ai_review"] = review
        item["review_status"] = review_status
        item["thumbnail_error"] = image_error
        item["thumbnail_bytes"] = None
        if image_obj is not None:
            buf = BytesIO()
            image_obj.save(buf, format="JPEG", quality=88)
            item["thumbnail_bytes"] = buf.getvalue()
        item["has_problem"] = bool(review and review.get("overall_status") == "problem")
        item["review_failed"] = review is None
        reviewed.append(item)
        progress.progress(index / len(videos), text=f"Reviewed {index} of {len(videos)} videos")
        if index < len(videos):
            time.sleep(5)
    progress.empty()
    result = {
        "channel_name": CHANNELS[channel_key],
        "videos_total": len(videos),
        "videos_with_problems": sum(1 for v in reviewed if v["has_problem"]),
        "review_failures": sum(1 for v in reviewed if v["review_failed"]),
        "videos": reviewed,
        "analytics_status": analytics_status,
        "reach_status": reach_status,
        "scan_date": date.today().isoformat(),
    }
    st.session_state.video_seo_results[channel_key] = result
    return result



def retry_failed_video_reviews(channel_key):
    """Retry only failed reviews; retain all successful reviews from the saved scan."""
    result = st.session_state.video_seo_results.get(channel_key)
    if not result:
        return None

    failed_videos = [v for v in result.get("videos", []) if v.get("review_failed")]
    total = len(failed_videos)
    if not total:
        return result

    progress = st.progress(0, text=f"Retrying {total} failed video reviews...")
    for index, video in enumerate(failed_videos, 1):
        image_obj = None
        try:
            image_obj = fetch_thumbnail(video.get("thumbnail_url"))
        except Exception as exc:
            video["thumbnail_error"] = str(exc)

        try:
            review, status = gemini_video_review(
                channel_key,
                video,
                image_obj,
                video.get("analytics", {}),
                video.get("reach", {})
            )
            video["ai_review"] = review
            video["review_status"] = status
            video["has_problem"] = bool(
                review and review.get("overall_status") == "problem"
            )
            video["review_failed"] = review is None
        except Exception as exc:
            video["ai_review"] = None
            video["review_status"] = f"AI review failed after automatic retries: {exc}"
            video["has_problem"] = False
            video["review_failed"] = True

        if image_obj is not None:
            buf = BytesIO()
            image_obj.save(buf, format="JPEG", quality=88)
            video["thumbnail_bytes"] = buf.getvalue()

        progress.progress(index / total, text=f"Retried {index} of {total} failed videos")
        if index < total:
            time.sleep(5)

    progress.empty()
    result["videos_with_problems"] = sum(
        1 for v in result["videos"] if v.get("has_problem")
    )
    result["review_failures"] = sum(
        1 for v in result["videos"] if v.get("review_failed")
    )
    result["videos_total"] = len(result["videos"])
    st.session_state.video_seo_results[channel_key] = result
    return result

def display_video_seo_manager(channel_key):
    st.header(f"🔎 {CHANNELS[channel_key]} — Video SEO Manager")
    st.write("Scan every uploaded video and flag only evidence-backed packaging or SEO problems.")
    st.warning(
        "Read-only review: this manager will not edit titles, descriptions, tags, or thumbnails. "
        "AI review uses the video's actual YouTube metadata and thumbnail; available Analytics/CTR data is included when YouTube provides it."
    )
    if not load_channel(channel_key):
        st.error(f"{CHANNELS[channel_key]} is not connected.")
        return
    if not GEMINI_API_KEY:
        st.error("GOOGLE_GEMINI_API_KEY is missing in Streamlit secrets. Add it to enable the detailed AI review.")
        return
    if st.button(f"SCAN ALL VIDEOS — {CHANNELS[channel_key]}", key=f"seo_scan_{channel_key}", type="primary", use_container_width=True):
        try:
            with st.spinner("Reading all uploads and reviewing metadata, thumbnails and available analytics..."):
                result = scan_video_seo_channel(channel_key)
            st.success(f"Scan completed: {result['videos_total']} videos checked.")
        except Exception as exc:
            st.error(f"Scan failed: {exc}")
    result = st.session_state.video_seo_results.get(channel_key)
    if not result:
        st.info("Press SCAN ALL VIDEOS to start the first full-channel review.")
        return
    c1, c2, c3 = st.columns(3)
    c1.metric("Videos scanned", result["videos_total"])
    c2.metric("Videos with problems", result["videos_with_problems"])
    c3.metric("Reviews needing retry", result["review_failures"])
    st.caption(f"Scan date: {result['scan_date']}")
    with st.expander("Data source and analytics status"):
        st.write(result["analytics_status"])
        st.write(result["reach_status"])
        st.caption("YouTube Analytics can have a processing delay; CTR reports may take time to become available after first activation.")
    problems = [v for v in result["videos"] if v["has_problem"]]
    failures = [v for v in result["videos"] if v["review_failed"]]
    if failures:
        if st.button(
            f"RETRY FAILED REVIEWS — {len(failures)} VIDEOS",
            key=f"seo_retry_failed_{channel_key}",
            type="primary",
            use_container_width=True
        ):
            try:
                with st.spinner("Retrying only failed videos. Successful reviews will be kept..."):
                    result = retry_failed_video_reviews(channel_key)
                st.success(f"Retry finished. {result['review_failures']} videos still need review.")
                st.rerun()
            except Exception as exc:
                st.error(f"Retry failed: {exc}")
    if not problems and not failures:
        st.success("No clear problems were found in the completed reviews. This is not a guarantee of high CTR or viral reach.")
    elif not problems:
        st.info("No confirmed problems in completed reviews. Some videos could not be reviewed; retry the scan before treating the channel as fully cleared.")
    for video in problems:
        review = video["ai_review"] or {}
        with st.expander(f"⚠️ {video['title']}", expanded=False):
            st.write(f"Views: {video['views']:,} | Likes: {video['likes']:,} | Comments: {video['comments']:,} | Published: {video['published']}")
            if video.get("thumbnail_url"):
                st.image(video["thumbnail_url"], caption="Current YouTube thumbnail", use_container_width=True)
            if video.get("reach"):
                st.write(f"Thumbnail impressions: {video['reach'].get('impressions', 0):,} | CTR: {video['reach'].get('ctr', 0):.2f}%")
            if video.get("analytics"):
                a = video["analytics"]
                st.write(f"Last 90-day views: {a.get('period_views', 0):,.0f} | Average view duration: {a.get('average_view_duration', 0):.0f} sec")
            st.markdown("**Issues found**")
            for issue in review.get("issues", []):
                st.markdown(f"- **{issue.get('field','Issue')} — {issue.get('severity','').upper()}**: {issue.get('evidence','')}\n  - Why it matters: {issue.get('why_it_matters','')}\n  - Recommended fix: {issue.get('recommended_fix','')}")
            alternatives = review.get("title_alternatives", [])
            if alternatives:
                st.markdown("**Suggested title alternatives**")
                for i, title in enumerate(alternatives, 1):
                    st.write(f"{i}. {title}")
            if review.get("improved_description"):
                st.markdown("**Complete improved description**")
                st.code(review["improved_description"], language="text")
            if review.get("improved_tags"):
                st.markdown("**Suggested tags**")
                st.code(", ".join(review["improved_tags"]), language="text")
            thumb_review = review.get("thumbnail_review", {})
            if thumb_review:
                st.markdown("**Thumbnail review**")
                st.write(thumb_review.get("what_is_visible", ""))
                for weakness in thumb_review.get("specific_weaknesses", []):
                    st.write(f"- {weakness}")
                st.markdown("**Detailed new thumbnail concept**")
                st.write(thumb_review.get("detailed_new_concept", ""))
                if thumb_review.get("suggested_thumbnail_text"):
                    st.write(f"Suggested thumbnail text: {thumb_review['suggested_thumbnail_text']}")
            if review.get("summary"):
                st.info(review["summary"])
    if failures:
        with st.expander(f"⚠️ {len(failures)} videos could not be reviewed — retry needed"):
            for video in failures:
                st.write(f"- {video['title']}: {video['review_status']}")


# --------------------------------------------------
# DAILY VIDEO SYSTEM + PROMPT LIBRARY
# --------------------------------------------------
FINANCE_CATEGORIES = [
    "Stock Market & Stocks",
    "Investing & Investment Strategies",
    "Personal Finance & Money Management",
    "Saving, Wealth Building & Financial Freedom",
    "Cryptocurrency & Digital Assets",
    "Macroeconomics, Banking & Global Financial Systems",
]
PSYCHOLOGY_CATEGORIES = [
    "Human Behavior & Social Psychology",
    "Personality & Identity Psychology",
    "Intelligence, Brain & Cognitive Psychology",
    "Habits, Motivation & Behavioral Change",
    "Emotional Psychology & Relationships",
    "Mental Wellbeing, Resilience & Self-Development",
]

def get_categories(channel_key):
    return FINANCE_CATEGORIES if channel_key == "finance" else PSYCHOLOGY_CATEGORIES

def daily_category(channel_key):
    # Each channel rotates independently through its own six-category cycle.
    offset = 0 if channel_key == "finance" else 3
    return get_categories(channel_key)[(date.today().toordinal() + offset) % 6]

def daily_character(channel_key):
    if channel_key == "finance":
        return (
            "Permanent RYAN FINANCE character: minimalist stickman with a perfectly circular "
            "black-outline head, two small black dot eyes, tiny curved mouth, slim torso, thin "
            "line arms and legs, and simple hands/feet. Keep identical proportions and line weight. "
            "Clean white/off-white hand-drawn editorial finance explainer; black line art; use "
            "dark red, muted green, blue or yellow only when meaningful. Thumbnail palette: "
            "dark red, black and white/off-white only."
        )
    return (
        "Permanent RYAN PSYCHOLOGY character: minimalist round-headed stickman with two dot eyes, "
        "tiny curved mouth, slim body, thin line arms and legs, simple hands and feet; no hair, "
        "ears, eyebrows, beard, nose, hoodie, clothing or accessories. Keep the design consistent. "
        "White/off-white background, black line art, restrained muted blue, coral, yellow and green; "
        "human-centered situations and metaphors, fewer charts and less text."
    )

def daily_titles_text(uploaded_titles):
    titles = [x.strip() for x in (uploaded_titles or "").splitlines() if x.strip()]
    return "\n".join("- " + x for x in titles) if titles else "No uploaded titles supplied."

def daily_stage_prompt(channel_key, form, stage, category, uploaded_titles, topic="", source=""):
    channel = CHANNELS[channel_key]
    character = daily_character(channel_key)
    titles = daily_titles_text(uploaded_titles)
    is_finance = channel_key == "finance"
    is_short = form == "Short Form"
    context = (
        f"CHANNEL: {channel}\nFORMAT: {form}\nTODAY'S CATEGORY: {category}\n"
        f"PERMANENT CHARACTER / VISUAL IDENTITY: {character}\n"
        f"ALREADY UPLOADED TITLES — avoid exact and semantic duplicates:\n{titles}\n"
    )
    if stage == "Topic Finder":
        return f"""You are the original-topic research strategist for {channel}, an English-language faceless YouTube documentary channel.
{context}
Find exactly TWO distinct candidate topics, both strictly inside today's category. Research the subject carefully using reliable current sources where available. Evaluate each candidate for audience curiosity, search intent, originality, evidence quality, SEO potential and format suitability. Do not invent search-volume or trend statistics, and do not promise virality. Avoid the uploaded titles and close semantic duplicates. Do not copy competitors.
For each candidate provide: a clear topic/title, specific documentary angle, why viewers may care, key questions the video should answer, and credible sources or source types to verify. End by clearly recommending ONE strongest candidate. Do not write the script yet.
{ "Short-form suitability: one focused idea deliverable in approximately 30–60 seconds." if is_short else "Long-form suitability: a substantial, coherent documentary with enough verified material to sustain a detailed narrative." }"""
    if stage == "Script":
        if is_finance and not is_short:
            length_rule = "Write 2,000–2,500 words."
            style = "Create a deeply researched finance documentary with a compelling hook, clear narrative progression, accurate context and a strong conclusion. Use primary sources and reputable financial journalism where possible. No fabricated numbers, quotations or unsupported claims. Output one continuous voice-over script without headings."
        elif not is_finance and is_short:
            length_rule = "Write 110–150 words for a 30–60 second Short."
            style = "Build around one central psychological idea, a specific hook and natural narration. Prefer peer-reviewed studies, reviews or meta-analyses and authoritative sources such as APA, APS, NIH, NIMH, WHO and universities. Avoid pseudoscience, diagnosis and unsupported mental-health or treatment claims. Output one continuous English paragraph with no title, headings, citations or research notes."
        elif is_finance and is_short:
            length_rule = "Write a concise 30–60 second Short script focused on one clear idea."
            style = "Use a strong opening, clear explanation and memorable close. Keep every financial claim accurate and verifiable; do not invent numbers, quotes or sources. Output one continuous voice-over paragraph."
        else:
            length_rule = "Write a complete, substantial long-form documentary script appropriate to the selected topic; do not pad it with filler."
            style = "Use a compelling hook, a coherent evidence-led narrative and a satisfying conclusion. Prefer peer-reviewed research and authoritative sources for psychology claims. Explain uncertainty, avoid pseudoscience, diagnosis and unsupported treatment claims. Output the complete narration as continuous prose without production headings."
        return f"""You are the senior original scriptwriter for {channel}.
{context}
SELECTED TOPIC: {topic}
Use the selected topic and the research direction below:
{source}
{length_rule}
{style}
Write in natural, engaging English for a faceless YouTube audience. Do not copy competitor scripts. Do not fabricate facts, statistics, studies or quotations. Flag nothing as fact unless it can be verified; where evidence is uncertain, communicate that uncertainty. Return only the finished script."""
    if stage == "Visual Script":
        return f"""You are the master visual director and storyboard artist for {channel}.
{context}
SELECTED TOPIC: {topic}
Convert the COMPLETE supplied voice-over into a scene-by-scene visual plan. Preserve every original spoken word exactly once and in the same order; do not rewrite, omit, add or paraphrase voice-over words. Split at natural information beats, not merely sentence punctuation or fixed timers. Pair every segment using exactly:
Voice Script : [exact words from the voice-over]
Visual Prompt : [detailed, self-contained image-generation prompt]
Each visual prompt must independently describe the composition, action, setting, expression, objects and visual metaphor, and repeat the full permanent character description whenever the character appears. { "Use vertical 9:16, 1080×1920 composition suitable for Shorts, with quick visual changes and simple readable scenes." if is_short else "Use widescreen 16:9 composition suitable for long-form video; vary visual scale and composition while maintaining continuity." }
Keep visuals clean, coherent and relevant. Do not invent data, labels, charts or numbers absent from the script. Avoid photorealism, 3D, anime/Pixar, clutter and generic cinematic imagery. Psychology visuals should prioritize relatable human situations and metaphors; finance visuals may use simple charts, maps, arrows, documents and diagrams.
VOICE-OVER SCRIPT — preserve verbatim:
{source}"""
    if stage == "Video SEO":
        if is_finance:
            seo_rules = (
                "Create one accurate, compelling title; for long-form aim for 60–70 characters and use words/spaces only, no punctuation. "
                "Write a useful description with a clear overview, learning points, one subscribe CTA, truthful production credit, educational/investing-risk disclaimer and 5–6 relevant hashtags. "
                "Tags must be comma-separated and exactly 500 characters including commas and spaces."
            )
        elif is_short:
            seo_rules = (
                "Title must be exactly 35–40 characters, words and spaces only, no punctuation. "
                "Description must be exactly 500 characters including spaces, punctuation, line breaks and hashtags. "
                "Tags must be exactly 500 characters including commas and spaces."
            )
        else:
            seo_rules = (
                "Create one accurate, compelling title of 60–70 characters with words/spaces only and no punctuation. "
                "Write a useful description with overview, learning points, one subscribe CTA, truthful production credit, educational-only / not professional mental-health advice disclaimer and 5–6 relevant hashtags. "
                "Tags must be comma-separated and exactly 500 characters including commas and spaces."
            )
        return f"""You are the senior YouTube SEO and video-packaging strategist for {channel}.
{context}
SELECTED TOPIC: {topic}
Use the script and visual plan below to understand the actual content:
{source}
Research relevant viewer search intent, topic keywords and competitor positioning where possible. Prioritize relevance and clarity; do not invent keyword volumes, trends or performance data. Do not keyword-stuff, mislead viewers or copy competitor wording.
{seo_rules}
Return only:
TITLE:
DESCRIPTION:
TAGS:
Check all stated character limits before responding."""
    if stage == "Thumbnail Text Options":
        return f"""You are the thumbnail concept strategist for {channel}.
{context}
VIDEO TOPIC: {topic}
Generate exactly 10 distinct thumbnail text options. Every option must be ALL CAPS and contain 3–7 words. Make them emotionally clear, curiosity-driven and faithful to the video; no misleading clickbait. Do not generate the image prompt yet. Return only a numbered list of 10 options."""
    if stage == "Thumbnail Image Prompt":
        return f"""You are the professional YouTube thumbnail art director for {channel}.
{context}
VIDEO TOPIC: {topic}
USER-SELECTED THUMBNAIL TEXT: {source}
Create ONE detailed image-generation prompt for a 16:9, 1280×720 YouTube thumbnail. Use a strong focal subject, clear visual hierarchy, high contrast and uncluttered composition. Include the permanent channel character and maintain its exact design.
{ "Use only dark red, black and white/off-white; minimalist hand-drawn editorial finance illustration. No photorealism, 3D, anime/Pixar, neon, clutter or tiny text." if is_finance else "Use white/off-white with restrained muted blue, coral, yellow and green; one relatable psychological metaphor, human-centered composition, minimalist 2D line art. No photorealism, 3D, anime/Pixar, clutter or diagnostic stereotypes." }
Include the selected thumbnail text exactly as supplied, with correct spelling and highly readable typography. Return only the final image prompt."""
    return ""

def daily_generate_stage(channel_key, form, stage, category, uploaded, topic="", source=""):
    prompt = daily_stage_prompt(channel_key, form, stage, category, uploaded, topic, source)
    if not GEMINI_API_KEY:
        st.error("Gemini API key is not configured in Streamlit Secrets.")
        return None
    try:
        response = requests.post(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
            params={"key": GEMINI_API_KEY},
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=180,
        )
        response.raise_for_status()
        payload = response.json()
        return payload["candidates"][0]["content"]["parts"][0]["text"]
    except Exception as exc:
        st.error(f"{stage} generation failed: {exc}")
        return None

def render_prompt_library(channel_key):
    st.subheader(CHANNELS[channel_key])
    st.markdown("**Daily category rotation**")
    st.write(" → ".join(get_categories(channel_key)))
    st.markdown("**Workflow**")
    st.write("Topic Finder (2 candidates) → choose 1 topic → Script → Visual Script → Video SEO → Thumbnail (Long Form only).")
    st.caption("The same daily category is used by Long Form and Short Form for this channel; each format develops its own topic.")

def daily_video_system():
    st.header("Daily Channel Video System")
    st.caption("Each channel rotates through its own six categories. Long Form and Short Form share that channel's category but use separate topics and saved outputs.")
    tabs = st.tabs(["💰 RYAN FINANCE", "🧠 RYAN PSYCHOLOGY"])
    for key, tab in zip(["finance", "psychology"], tabs):
        with tab:
            category = daily_category(key)
            st.subheader(CHANNELS[key])
            st.markdown(f"**Today's category:** {category}")
            uploaded = st.text_area(
                "Paste already-uploaded titles (one per line) to avoid duplicates",
                key=f"daily_uploaded_{key}",
                height=110,
            )
            formats = st.tabs(["Long Form", "Short Form"])
            for form, form_tab in zip(["Long Form", "Short Form"], formats):
                with form_tab:
                    state_key = f"{key}_{form.lower().replace(' ', '_')}"
                    if "daily_outputs" not in st.session_state:
                        st.session_state.daily_outputs = {}
                    saved = st.session_state.daily_outputs.setdefault(state_key, {})
                    st.caption(f"Today's category for both formats: {category}")
                    st.markdown("**Step 1 — Topic research**")
                    if st.button(f"Find 2 topic candidates — {form}", key=f"topic_{state_key}", type="primary"):
                        result = daily_generate_stage(key, form, "Topic Finder", category, uploaded)
                        if result:
                            saved["topic_candidates"] = result
                    if saved.get("topic_candidates"):
                        st.text_area("Two researched topic candidates and recommendation", value=saved["topic_candidates"], key=f"topic_candidates_view_{state_key}", height=220, disabled=True)
                    st.markdown("**Step 2 — Select one final topic**")
                    selected_topic = st.text_input(
                        "Enter the one topic to produce in this format",
                        value=saved.get("selected_topic", ""),
                        key=f"selected_topic_{state_key}",
                        placeholder="Paste the recommended topic or your chosen alternative",
                    )
                    if st.button(f"Save selected topic — {form}", key=f"save_topic_{state_key}"):
                        saved["selected_topic"] = selected_topic.strip()
                        if not saved["selected_topic"]:
                            st.warning("Pehle final topic enter karo.")
                        else:
                            st.success("Final topic saved. Ab Script generate karo.")
                    topic_value = saved.get("selected_topic", "")
                    st.markdown("**Step 3 — Generate each production stage separately**")
                    if not topic_value:
                        st.info("Topic Finder run karo aur phir final topic save karo.")
                    else:
                        script_key = f"script_{state_key}"
                        if st.button(f"Generate Script — {form}", key=f"script_btn_{state_key}"):
                            out = daily_generate_stage(key, form, "Script", category, uploaded, topic_value, saved.get("topic_candidates", ""))
                            if out:
                                saved[script_key] = out
                        if saved.get(script_key):
                            saved[script_key] = st.text_area("Script (editable draft)", value=saved[script_key], key=f"script_edit_{state_key}", height=300)
                            if st.button(f"Generate Visual Script — {form}", key=f"visual_btn_{state_key}"):
                                out = daily_generate_stage(key, form, "Visual Script", category, uploaded, topic_value, saved[script_key])
                                if out:
                                    saved[f"visual_{state_key}"] = out
                        if saved.get(f"visual_{state_key}"):
                            saved[f"visual_{state_key}"] = st.text_area("Visual Script (editable draft)", value=saved[f"visual_{state_key}"], key=f"visual_edit_{state_key}", height=320)
                            if st.button(f"Generate Video SEO — {form}", key=f"seo_btn_{state_key}"):
                                out = daily_generate_stage(key, form, "Video SEO", category, uploaded, topic_value, saved[f"script_{state_key}"] + "\n\nVISUAL PLAN:\n" + saved[f"visual_{state_key}"])
                                if out:
                                    saved[f"seo_{state_key}"] = out
                        if saved.get(f"seo_{state_key}"):
                            saved[f"seo_{state_key}"] = st.text_area("Video SEO package (editable draft)", value=saved[f"seo_{state_key}"], key=f"seo_edit_{state_key}", height=260)
                        if form == "Long Form":
                            st.markdown("**Step 4 — Thumbnail (Long Form only)**")
                            if st.button("Generate 10 thumbnail text options", key=f"thumb_text_btn_{state_key}"):
                                out = daily_generate_stage(key, form, "Thumbnail Text Options", category, uploaded, topic_value, saved.get(script_key, ""))
                                if out:
                                    saved[f"thumb_options_{state_key}"] = out
                            if saved.get(f"thumb_options_{state_key}"):
                                saved[f"thumb_options_{state_key}"] = st.text_area("10 thumbnail text options", value=saved[f"thumb_options_{state_key}"], key=f"thumb_options_edit_{state_key}", height=220)
                                chosen_text = st.text_input("Enter your chosen thumbnail text", value=saved.get(f"thumb_choice_{state_key}", ""), key=f"thumb_choice_input_{state_key}")
                                if st.button("Generate final thumbnail image prompt", key=f"thumb_prompt_btn_{state_key}"):
                                    saved[f"thumb_choice_{state_key}"] = chosen_text.strip()
                                    if saved[f"thumb_choice_{state_key}"]:
                                        out = daily_generate_stage(key, form, "Thumbnail Image Prompt", category, uploaded, topic_value, saved[f"thumb_choice_{state_key}"])
                                        if out:
                                            saved[f"thumb_prompt_{state_key}"] = out
                                    else:
                                        st.warning("Pehle 10 options mein se ek text choose karo.")
                                if saved.get(f"thumb_prompt_{state_key}"):
                                    st.text_area("Final thumbnail image prompt", value=saved[f"thumb_prompt_{state_key}"], key=f"thumb_prompt_view_{state_key}", height=220)
                    st.caption("Ye drafts hain. App YouTube par title, description, tags ya thumbnail automatically update nahi karegi.")

# FINAL SEVEN-SECTION MENU
# --------------------------------------------------
st.sidebar.title("MAIN MENU")
section = st.sidebar.radio("Select Section", ["Main Dashboard", "Video SEO Manager", "Video Performance", "Daily Channel Video System", "All Prompts Library", "Performance History", "Settings & Connections"])

if section == "Main Dashboard":
    st.header("Main Dashboard")
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("💰 RYAN FINANCE")
        show_channel("finance")
    with c2:
        st.subheader("🧠 RYAN PSYCHOLOGY")
        show_channel("psychology")
    st.divider()
    st.subheader("Daily Channel Audit")
    if st.button("RUN DAILY AUDIT — BOTH CHANNELS", type="primary", use_container_width=True):
        for key in CHANNELS:
            try:
                with st.spinner(f"Auditing {CHANNELS[key]}..."):
                    audit = run_channel_audit(key)
                    st.session_state.audit_results[key] = audit
                st.success(f"{CHANNELS[key]} audit completed and saved.")
            except Exception as exc:
                st.error(f"{CHANNELS[key]} audit failed: {exc}")
    for key in CHANNELS:
        if st.session_state.audit_results.get(key):
            display_audit(st.session_state.audit_results[key])

elif section == "Video SEO Manager":
    st.header("Video SEO Manager")
    st.caption("Scans every uploaded video. Only evidence-backed issues are displayed. Read-only: no YouTube changes.")
    tab1, tab2 = st.tabs(["💰 RYAN FINANCE", "🧠 RYAN PSYCHOLOGY"])
    with tab1: display_video_seo_manager("finance")
    with tab2: display_video_seo_manager("psychology")

elif section == "Video Performance":
    st.header("Video Performance")
    st.caption("All uploaded videos, with public statistics and available YouTube Analytics. No edits are made.")
    if st.button("ANALYZE ALL VIDEOS — BOTH CHANNELS", type="primary", use_container_width=True):
        for key in CHANNELS:
            try:
                with st.spinner(f"Analyzing {CHANNELS[key]}..."):
                    st.session_state.video_analysis_results[key] = run_video_analysis(key)
                st.success(f"{CHANNELS[key]} analysis completed.")
            except Exception as exc:
                st.error(f"{CHANNELS[key]} analysis failed: {exc}")
    for key in CHANNELS:
        result = st.session_state.video_analysis_results.get(key)
        if result:
            st.divider()
            display_video_analysis(result)
            analytics, status = get_video_analytics_map(key, days=90)
            st.caption(status)
            reach, reach_status = get_thumbnail_ctr_map(key)
            st.caption(reach_status)
            if analytics or reach:
                st.markdown("**Available per-video reach and 90-day Analytics**")
                for v in result["videos"]:
                    m = analytics.get(v["id"], {})
                    r = reach.get(v["id"], {})
                    if m or r:
                        parts = [v["title"]]
                        if m:
                            parts.append(f"90-day views: {m.get('period_views', 0):,.0f}")
                            parts.append(f"average view duration: {m.get('average_view_duration', 0):.0f} sec")
                        if r:
                            parts.append(f"thumbnail impressions: {r.get('impressions', 0):,}")
                            if r.get("ctr") is not None:
                                parts.append(f"CTR: {r['ctr']:.2f}%")
                        st.write(" — ".join(parts))

elif section == "Daily Channel Video System":
    daily_video_system()

elif section == "All Prompts Library":
    st.header("All Prompts Library")
    tabs = st.tabs(["💰 RYAN FINANCE", "🧠 RYAN PSYCHOLOGY"])
    with tabs[0]: render_prompt_library("finance")
    with tabs[1]: render_prompt_library("psychology")

elif section == "Performance History":
    st.header("Performance History")
    st.caption("Saved daily audit history. Existing Supabase records are preserved.")
    try:
        history = supabase.table("daily_audit_history").select("*").order("audit_date", desc=True).limit(200).execute()
        if history.data:
            for item in history.data:
                st.markdown(f"**{CHANNELS.get(item['channel_key'], item['channel_key'])} — {item['audit_date']}**")
                a, b, c = st.columns(3)
                a.metric("Subscribers", f"{int(item.get('subscribers', 0)):,}")
                b.metric("Total views", f"{int(item.get('total_views', 0)):,}")
                c.metric("Videos", f"{int(item.get('video_count', 0)):,}")
                st.divider()
        else: st.info("No audit history yet. Run a Daily Channel Audit from Main Dashboard.")
    except Exception as exc: st.error(f"Could not load performance history: {exc}")

elif section == "Settings & Connections":
    st.header("Settings & Connections")
    st.caption("Reconnect each Google channel separately. Reconnecting does not delete audit history.")
    st.subheader("💰 RYAN FINANCE")
    connect_button("finance")
    show_channel("finance")
    st.divider()
    st.subheader("🧠 RYAN PSYCHOLOGY")
    connect_button("psychology")
    show_channel("psychology")
    st.divider()
    st.write("Supabase: configured" if SUPABASE_URL and SUPABASE_KEY else "Supabase: configuration missing")
    st.write("Gemini AI: configured" if GEMINI_API_KEY else "Gemini AI: optional / not configured")
    st.info("GOOGLE_GEMINI_API_KEY is read from the top level of Streamlit Secrets; the previous [supabase] location is also supported for now.")
    st.warning("Read-only app: it never changes video titles, descriptions, tags, thumbnails or channel settings.")
