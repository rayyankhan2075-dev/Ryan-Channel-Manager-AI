import base64
import json
import csv
import hashlib
import hmac
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from io import StringIO, BytesIO

import requests
import streamlit as st
from PIL import Image, ImageFilter, ImageStat
import pytesseract
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from supabase import create_client


# ==================================================
# PAGE / CONFIG
# ==================================================
st.set_page_config(page_title="RYAN CHANNEL MANAGER AI", page_icon="🎯", layout="wide")
st.title("🎯 RYAN CHANNEL MANAGER AI")
st.caption("Two-Channel YouTube Management Studio")

SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
REDIRECT_URI = "https://ryan-channel-manager-ai-q6sghqxsz8rphfendtngkz.streamlit.app/"
CHANNELS = {"finance": "RYAN FINANCE", "psychology": "RYAN PSYCHOLOGY"}
REACH_REPORT_TYPE = "channel_reach_basic_a1"

try:
    CLIENT_ID = st.secrets["google"]["client_id"]
    CLIENT_SECRET = st.secrets["google"]["client_secret"]
    SUPABASE_URL = st.secrets["supabase"]["url"]
    SUPABASE_KEY = st.secrets["supabase"]["service_role_key"]
    supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
except Exception as exc:
    st.error("App configuration is incomplete. Check Google and Supabase secrets.")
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

DEFAULTS = {
    "connected_channels": {},
    "audit_results": {},
    "video_analysis_results": {},
    "thumbnail_videos": {},
    "thumbnail_analytics_errors": {},
    "thumbnail_report_status": {},
}
for key, default in DEFAULTS.items():
    if key not in st.session_state:
        st.session_state[key] = default


# ==================================================
# OAUTH / SAVED CONNECTIONS
# ==================================================
def create_state(channel_key):
    nonce = secrets.token_urlsafe(24)
    payload = f"{channel_key}.{nonce}"
    signature = hmac.new(CLIENT_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def derive_code_verifier(channel_key, nonce):
    payload = f"pkce:{channel_key}.{nonce}"
    return hmac.new(CLIENT_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()


def verify_state(state):
    try:
        channel_key, nonce, signature = state.split(".", 2)
        if channel_key not in CHANNELS:
            return None, None
        payload = f"{channel_key}.{nonce}"
        expected = hmac.new(CLIENT_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None, None
        return channel_key, derive_code_verifier(channel_key, nonce)
    except (ValueError, AttributeError):
        return None, None


def start_connection(channel_key):
    state = create_state(channel_key)
    _, nonce, _ = state.split(".", 2)
    flow = Flow.from_client_config(
        CLIENT_CONFIG, scopes=SCOPES,
        code_verifier=derive_code_verifier(channel_key, nonce),
    )
    flow.redirect_uri = REDIRECT_URI
    url, _ = flow.authorization_url(
        access_type="offline", prompt="consent",
        include_granted_scopes="true", state=state,
    )
    return url


def save_refresh_token(channel_key, refresh_token):
    old = (
        supabase.table("youtube_connections")
        .select("refresh_token").eq("channel_key", channel_key).execute()
    )
    if not refresh_token:
        if old.data:
            refresh_token = old.data[0]["refresh_token"]
        else:
            raise RuntimeError("Google did not provide a refresh token. Please reconnect.")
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
    cached = st.session_state.connected_channels.get(channel_key)
    if cached:
        creds = cached.get("credentials")
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        return cached

    response = (
        supabase.table("youtube_connections")
        .select("refresh_token").eq("channel_key", channel_key).execute()
    )
    if not response.data:
        return None

    creds = Credentials(
        token=None,
        refresh_token=response.data[0]["refresh_token"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
    )
    creds.refresh(Request())
    yt = build("youtube", "v3", credentials=creds)
    result = yt.channels().list(
        part="snippet,statistics,contentDetails", mine=True
    ).execute()
    if not result.get("items"):
        return None
    data = {"credentials": creds, "info": result["items"][0]}
    st.session_state.connected_channels[channel_key] = data
    return data


def get_youtube_service(channel_key):
    data = load_channel(channel_key)
    if not data:
        return None, None
    creds = data["credentials"]
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return build("youtube", "v3", credentials=creds), data


# OAuth callback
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
    channel_key, verifier = verify_state(returned_state)
    if not channel_key:
        st.error("Connection security check failed. Start the connection again.")
    else:
        try:
            flow = Flow.from_client_config(CLIENT_CONFIG, scopes=SCOPES, code_verifier=verifier)
            flow.redirect_uri = REDIRECT_URI
            flow.fetch_token(code=code_param)
            creds = flow.credentials
            yt = build("youtube", "v3", credentials=creds)
            result = yt.channels().list(
                part="snippet,statistics,contentDetails", mine=True
            ).execute()
            if result.get("items"):
                save_refresh_token(channel_key, creds.refresh_token)
                st.session_state.connected_channels[channel_key] = {
                    "credentials": creds, "info": result["items"][0]
                }
                st.query_params.clear()
                st.success(f"{CHANNELS[channel_key]} connected and saved!")
                st.rerun()
            else:
                st.error("No YouTube channel found in this Google account.")
        except Exception as exc:
            st.error(f"Connection failed: {exc}")


# ==================================================
# VIDEO DATA
# ==================================================
def get_thumbnail_url(thumbnails):
    for size in ("maxres", "standard", "high", "medium", "default"):
        url = thumbnails.get(size, {}).get("url")
        if url:
            return url
    return None


def get_latest_videos(youtube, channel_data, limit=None):
    uploads = (
        channel_data["info"].get("contentDetails", {})
        .get("relatedPlaylists", {}).get("uploads")
    )

    if not uploads:
        return []

    ids = []
    page_token = None

    while True:
        response = youtube.playlistItems().list(
            part="snippet",
            playlistId=uploads,
            maxResults=50,
            pageToken=page_token
        ).execute()

        for item in response.get("items", []):
            vid = item.get("snippet", {}).get(
                "resourceId", {}
            ).get("videoId")

            if vid:
                ids.append(vid)

        page_token = response.get("nextPageToken")

        if not page_token:
            break

        if limit and len(ids) >= limit:
            ids = ids[:limit]
            break

    videos = []
    video_details = {}

    for start in range(0, len(ids), 50):
        batch = ids[start:start + 50]

        result = youtube.videos().list(
            part="snippet,statistics",
            id=",".join(batch)
        ).execute()

        for item in result.get("items", []):
            video_details[item["id"]] = item

    for video_id in ids:
        item = video_details.get(video_id)

        if not item:
            continue

        snip = item.get("snippet", {})
        stats = item.get("statistics", {})

        views = int(stats.get("viewCount", 0) or 0)
        likes = int(stats.get("likeCount", 0) or 0)
        comments = int(stats.get("commentCount", 0) or 0)

        videos.append({
            "id": video_id,
            "title": snip.get("title", "Untitled video"),
            "views": views,
            "likes": likes,
            "comments": comments,
            "engagement": (
                ((likes + comments) / views * 100)
                if views else 0
            ),
            "published": snip.get("publishedAt", ""),
            "thumbnail_url": get_thumbnail_url(
                snip.get("thumbnails", {})
            ),
        })

    return videos

# ==================================================
# DAILY AUDIT / VIDEO PERFORMANCE
# ==================================================
def get_previous_audit(channel_key, today):
    result = (
        supabase.table("daily_audit_history")
        .select("audit_date,subscribers,total_views,video_count")
        .eq("channel_key", channel_key).lt("audit_date", today)
        .order("audit_date", desc=True).limit(1).execute()
    )
    return result.data[0] if result.data else None


def save_daily_audit(channel_key, audit):
    supabase.table("daily_audit_history").upsert({
        "channel_key": channel_key,
        "audit_date": date.today().isoformat(),
        "subscribers": audit["subscribers"],
        "total_views": audit["total_views"],
        "video_count": audit["video_count"],
    }, on_conflict="channel_key,audit_date").execute()


def run_channel_audit(channel_key):
    yt, data = get_youtube_service(channel_key)
    if not yt or not data:
        raise RuntimeError("Channel is not connected.")
    result = yt.channels().list(
        part="snippet,statistics,contentDetails", mine=True
    ).execute()
    if not result.get("items"):
        raise RuntimeError("YouTube channel information not found.")
    channel = result["items"][0]
    stats = channel.get("statistics", {})
    today = date.today().isoformat()
    audit = {
        "channel_name": channel.get("snippet", {}).get("title", CHANNELS[channel_key]),
        "subscribers": int(stats.get("subscriberCount", 0) or 0),
        "total_views": int(stats.get("viewCount", 0) or 0),
        "video_count": int(stats.get("videoCount", 0) or 0),
        "recent_videos": get_latest_videos(yt, {"info": channel}, 5),
        "previous": get_previous_audit(channel_key, today),
        "audit_date": today,
    }
    save_daily_audit(channel_key, audit)
    return audit


def run_video_analysis(channel_key):
    yt, data = get_youtube_service(channel_key)
    if not yt or not data:
        raise RuntimeError("Channel is not connected.")
    videos = get_latest_videos(yt, data, 50)
    if not videos:
        raise RuntimeError("No public videos found for analysis.")
    avg = sum(v["views"] for v in videos) / len(videos)
    for video in videos:
        ratio = video["views"] / avg if avg else 0
        if ratio >= 1.25:
            video["performance"] = "Above channel average"
            video["recommendation"] = "Study this video's topic, title and format."
        elif ratio <= 0.50:
            video["performance"] = "Below channel average"
            video["recommendation"] = "Review topic demand, title clarity and thumbnail relevance."
        else:
            video["performance"] = "Near channel average"
            video["recommendation"] = "Monitor and compare with similar videos."
    return {
        "channel_name": CHANNELS[channel_key], "videos": videos,
        "average_views": avg,
        "top_views": sorted(videos, key=lambda x: x["views"], reverse=True)[:5],
        "top_engagement": sorted(videos, key=lambda x: x["engagement"], reverse=True)[:5],
        "video_count_analyzed": len(videos),
        "analysis_date": date.today().isoformat(),
    }



# ==================================================
# THUMBNAIL IMAGE CHECKS / WRITTEN REDESIGN IDEAS
# ==================================================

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


def analyze_thumbnail_image(image):
    image = image.convert("RGB")
    width, height = image.size
    gray = image.convert("L")

    brightness = ImageStat.Stat(gray).mean[0]
    contrast = ImageStat.Stat(gray).stddev[0]
    sharpness = ImageStat.Stat(
        gray.filter(ImageFilter.FIND_EDGES)
    ).mean[0]
    saturation = ImageStat.Stat(
        image.convert("HSV")
    ).mean[1]

    score = 100
    suggestions = []
    extracted_text = ""

    try:
        extracted_text = pytesseract.image_to_string(image).strip()
        word_count = len(extracted_text.split())

        if word_count > 8:
            score -= 10
            suggestions.append(
                f"Text may be crowded ({word_count} words). Use fewer, stronger words."
            )
        elif word_count > 0:
            suggestions.append(
                f"OCR detected {word_count} words. Check mobile readability."
            )
        else:
            suggestions.append(
                "No text detected. An image-led thumbnail can still work well."
            )
    except Exception:
        suggestions.append("Text readability could not be checked.")

    if width < 1280 or height < 720:
        score -= 20
        suggestions.append("Resolution is below 1280 × 720.")

    ratio = width / height if height else 0
    if not 1.70 <= ratio <= 1.80:
        score -= 10
        suggestions.append("Aspect ratio is not close to 16:9.")

    if brightness < 65:
        score -= 10
        suggestions.append("Image may be too dark.")
    elif brightness > 205:
        score -= 8
        suggestions.append("Image may be too bright.")

    if contrast < 35:
        score -= 12
        suggestions.append("Low contrast may weaken subject separation.")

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
        "extracted_text": extracted_text,
        "score": max(0, score),
        "suggestions": suggestions,
    }


def fetch_thumbnail(url):
    if not url:
        return None

    response = requests.get(url, timeout=20)
    response.raise_for_status()

    return Image.open(
        BytesIO(response.content)
    ).convert("RGB")

def analyze_thumbnail_with_gemini(image, title, channel_key):
    api_key = st.secrets.get("GOOGLE_GEMINI_API_KEY", "")

    if not api_key:
        return {"status": "error", "message": "API key missing."}

    prompt = """
    Act as a professional YouTube thumbnail designer.
    Review this thumbnail for the video title: {title}
    Channel: {channel}

    Judge:
    1. Design and visual hierarchy
    2. Text readability on mobile
    3. Contrast and clutter
    4. Visual impact
    5. Match between thumbnail and title

    Return JSON only:
    {{
      "verdict": "NEEDS_IMPROVEMENT or LOOKS_GOOD",
      "score": 0,
      "issues": [],
      "strengths": [],
      "text_readability": "",
      "title_match": "",
      "redesign": []
    }}

    Do not claim that a thumbnail caused low views.
    """.format(
        title=title,
        channel=CHANNELS.get(channel_key, channel_key)
    )

    buffer = BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=88)

    image_data = base64.b64encode(
        buffer.getvalue()
    ).decode("utf-8")

    url = (
        "https://generativelanguage.googleapis.com/v1beta/"
        "models/gemini-2.5-flash:generateContent"
    )

    response = requests.post(
        url,
        params={"key": api_key},
        json={
            "contents": [{
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": "image/jpeg",
                            "data": image_data
                        }
                    }
                ]
            }],
            "generationConfig": {
                "responseMimeType": "application/json"
            }
        },
        timeout=60
    )

    response.raise_for_status()

    result = response.json()
    answer = result["candidates"][0]["content"]["parts"][0]["text"]

    review = json.loads(answer)
    review["status"] = "ok"

    return review
def scan_channel_thumbnails(channel_key):
    yt, data = get_youtube_service(channel_key)

    if not yt or not data:
        raise RuntimeError("Channel is not connected.")

    videos = get_latest_videos(yt, data, 50)
    results = []

    for index, video in enumerate(videos):
        thumbnail_url = video.get("thumbnail_url")
        review = None
        ai_review = {"status": "not_checked"}

        if thumbnail_url:
            try:
                image = fetch_thumbnail(thumbnail_url)

                if image:
                    review = analyze_thumbnail_image(image)

                    try:
                        ai_review = analyze_thumbnail_with_gemini(
                            image,
                            video.get("title", "Untitled video"),
                            channel_key
                        )
                    except Exception as exc:
                        ai_review = {
                            "status": "error",
                            "message": str(exc)
                        }
                            ai_review = {
                                "status": "error",
                                "message": str(exc)
                            }

            except Exception:
                review = None

        results.append({
            "video_id": video.get("id"),
            "title": video.get("title", "Untitled video"),
            "views": video.get("views", 0),
            "published": video.get("published", ""),
            "thumbnail_url": thumbnail_url,
            "review": review,
            "ai_review": ai_review,
        })

    st.session_state.thumbnail_videos[channel_key] = results


def make_thumbnail_idea(channel_key, title, review):
    low = title.lower()

    words = [
        word for word in re.findall(r"[A-Za-z0-9']+", title.upper())
        if word not in {
            "THE", "A", "AN", "AND", "OR", "OF", "TO", "IN", "ON",
            "FOR", "WITH", "HOW", "WHY", "WHAT", "IS", "ARE", "WAS",
            "WERE", "THIS", "THAT", "YOUR", "YOU", "FROM", "AT", "BY",
        }
    ]

    short_text = " ".join(words[:4]) or "THE BIG IDEA"

    if channel_key == "finance":
        if any(x in low for x in ["bank", "svb", "collapse", "crisis"]):
            subject = "One large bank building or bank sign with a dramatic crack."
        elif any(x in low for x in ["inflation", "price", "cost", "salary", "pay"]):
            subject = "A large wallet or paycheck beside rising price tags."
        elif any(x in low for x in ["stock", "ipo", "invest", "market", "share"]):
            subject = "One bold stock-market symbol with a clear price movement."
        elif any(x in low for x in ["debt", "bond", "loan", "credit"]):
            subject = "A large debt document or loan bill with a heavy chain."
        else:
            subject = "One oversized object representing the video's main financial subject."

        character = (
            "Add the permanent RYAN FINANCE minimalist stickman beside "
            "the main object, reacting to it."
        )
        palette = "Dark red, black and off-white only."

    else:
        if any(x in low for x in ["present bias", "procrast", "delay", "future"]):
            subject = "Show the character choosing an immediate small reward over a larger future reward."
        elif any(x in low for x in ["anxiety", "fear", "stress", "worry"]):
            subject = "Show the character facing one oversized thought cloud or pressure symbol."
        elif any(x in low for x in ["habit", "motivation", "discipline", "routine"]):
            subject = "Show one simple habit-loop metaphor with the character taking the first step."
        elif any(x in low for x in ["relationship", "people", "social", "friend"]):
            subject = "Show two simple characters with a clear emotional or communication cue."
        else:
            subject = "Show one relatable everyday situation that makes the psychological idea obvious."

        character = (
            "Use the permanent RYAN PSYCHOLOGY young male hoodie character "
            "as the main subject."
        )
        palette = "White/off-white background, black-and-white character, restrained red accent."

    problems = (
        review.get("suggestions", [])
        if review else ["Thumbnail image could not be inspected."]
    )
    extracted_text = review.get("extracted_text", "") if review else ""

    if not problems:
        problems = [
            "Basic file checks passed; visual design and readability still need manual review."
        ]

    return {
        "short_text": short_text[:34],
        "subject": subject,
        "character": character,
        "palette": palette,
        "problems": problems,
        "extracted_text": extracted_text,
        "layout": (
            "Use one dominant focal point, large 2–4 word text, "
            "strong separation and generous empty space."
        ),
    }


def display_thumbnail_manager(channel_key):
    st.header("🖼️ Thumbnail Manager")

    if not load_channel(channel_key):
        st.error(f"{CHANNELS[channel_key]} is not connected.")
        return

    videos = st.session_state.thumbnail_videos.get(channel_key, [])

    if st.button(
        f"SCAN LATEST 50 — {CHANNELS[channel_key]}",
        key=f"scan_{channel_key}"
    ):
        try:
            with st.spinner("Scanning thumbnails..."):
                scan_channel_thumbnails(channel_key)
            st.success("Scan completed.")
            st.rerun()
        except Exception as exc:
            st.error(f"Scan failed: {exc}")

    if not videos:
        st.info("No thumbnail scan results yet. Click Scan Latest 50.")
        return

    flagged = []

    for video in videos:
        review = video.get("review")
        if review is None or review.get("score", 100) < 80:
            flagged.append(video)

    if not flagged:
        st.success("No technical thumbnail problems detected.")
        st.caption(
            "This basic check cannot guarantee strong design or high CTR."
        )
        return

    st.warning(f"{len(flagged)} thumbnails need review.")
    ai_checked = sum(
        1 for video in videos
        if video.get("ai_review", {}).get("status") == "ok"
    )
    st.caption(
        f"Gemini AI reviewed {ai_checked} thumbnails. "
        "AI review is limited to the latest 5 per scan."
    )
    for index, video in enumerate(flagged, 1):
        review = video.get("review")
        idea = make_thumbnail_idea(
            channel_key,
            video.get("title", "Untitled video"),
            review,
        )

        with st.expander(
            f'{index}. {video.get("title", "Untitled video")}',
            expanded=True,
        ):
            st.write(f'Views: {video.get("views", 0):,}')

            if video.get("thumbnail_url"):
                st.image(
                    video["thumbnail_url"],
                    caption="Current thumbnail",
                    use_container_width=True,
                )

            if review:
                st.metric("Technical score", f'{review["score"]}/100')
                st.markdown("**Detected problems**")
                for problem in idea["problems"]:
                    st.write(f"• {problem}")
                                            ai_review = video.get("ai_review", {})

            if ai_review.get("status") == "ok":
                st.markdown("### Gemini AI Visual Analysis")
                st.write("**Verdict:**", ai_review.get("verdict", "Not available"))
                st.write("**AI Score:**", ai_review.get("score", "N/A"), "/100")

                st.markdown("**AI detected issues**")
                for issue in ai_review.get("issues", []):
                    st.write(f"• {issue}")

                st.markdown("**What works well**")
                for strength in ai_review.get("strengths", []):
                    st.write(f"• {strength}")

                st.write(
                    "**Mobile text readability:**",
                    ai_review.get("text_readability", "Not available")
                )
                st.write(
                    "**Title and thumbnail match:**",
                    ai_review.get("title_match", "Not available")
                )

                st.markdown("**AI redesign suggestions**")
                for suggestion in ai_review.get("redesign", []):
                    st.write(f"• {suggestion}")
                                elif ai_review.get("status") == "error":
                st.warning(
                    "Gemini AI review failed: "
                    + ai_review.get("message", "Unknown error")
                )
            else:
                st.caption("Gemini AI review was not run for this thumbnail.")

            elif ai_review.get("status") == "error":
                st.warning(
                    "Gemini AI review failed: "
                    + ai_review.get("message", "Unknown error")
                )
            else:
                st.caption("Gemini AI review was not run for this thumbnail.")
            else:
                st.warning("Thumbnail image could not be inspected.")

            st.markdown("### Suggested redesign idea")
            st.write("**Main visual:**", idea["subject"])
            st.write("**RYAN character:**", idea["character"])
            st.write("**Suggested text:**", idea["short_text"])
            st.write("**Brand style:**", idea["palette"])
            st.write("**Layout:**", idea["layout"])

            st.markdown("**Text detected in current thumbnail:**")
            if idea["extracted_text"]:
                st.write(idea["extracted_text"])
            else:
                st.caption("No readable text detected by OCR.")

            st.caption(
                "Advice only. This app does not generate or change YouTube thumbnails."
            )
# YOUTUBE ANALYTICS API: SUPPORTED METRICS ONLY
# ==================================================
def get_video_analytics(channel_key, days=28):
    data = load_channel(channel_key)
    if not data:
        raise RuntimeError("Channel is not connected.")
    creds = data["credentials"]
    if creds.expired:
        creds.refresh(Request())
    service = build("youtubeAnalytics", "v2", credentials=creds)
    end_date = date.today() - timedelta(days=2)
    start_date = end_date - timedelta(days=days - 1)
    response = service.reports().query(
        ids="channel==MINE",
        startDate=start_date.isoformat(),
        endDate=end_date.isoformat(),
        metrics="views,estimatedMinutesWatched,averageViewDuration",
        dimensions="video",
        sort="-views",
        maxResults=200,
    ).execute()
    headers = [x.get("name") for x in response.get("columnHeaders", [])]
    output = {}
    for row in response.get("rows", []):
        values = dict(zip(headers, row))
        video_id = values.get("video")
        if video_id:
            output[video_id] = {
                "views_28d": int(values.get("views", 0) or 0),
                "watch_minutes_28d": float(values.get("estimatedMinutesWatched", 0) or 0),
                "avg_view_duration": float(values.get("averageViewDuration", 0) or 0),
            }
    return output, start_date.isoformat(), end_date.isoformat()


# ==================================================
# YOUTUBE REPORTING API: THUMBNAIL IMPRESSIONS + CTR
# ==================================================
def get_or_create_reach_job(credentials):
    reporting = build("youtubereporting", "v1", credentials=credentials)
    response = reporting.jobs().list().execute()
    jobs = response.get("jobs", [])
    for job in jobs:
        if job.get("reportTypeId") == REACH_REPORT_TYPE:
            return reporting, job["id"], False
    created = reporting.jobs().create(body={
        "reportTypeId": REACH_REPORT_TYPE,
        "name": "RYAN Channel Manager - Thumbnail Reach",
    }).execute()
    return reporting, created["id"], True


def normalise_ctr(value):
    value = float(value or 0)
    # Reporting CTR is normally a fraction. Accommodate percentage-form values too.
    return value * 100 if 0 <= value <= 1 else value


def get_thumbnail_reach_data(channel_key, days=60):
    data = load_channel(channel_key)
    if not data:
        raise RuntimeError("Channel is not connected.")
    creds = data["credentials"]
    if creds.expired:
        creds.refresh(Request())

    reporting, job_id, created = get_or_create_reach_job(creds)
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=min(days, 58))
    reports_response = reporting.jobs().reports().list(
        jobId=job_id,
        startTimeAtOrAfter=start.isoformat().replace("+00:00", "Z"),
        startTimeBefore=now.isoformat().replace("+00:00", "Z"),
        pageSize=100,
    ).execute()
    reports = reports_response.get("reports", [])
    totals = {}
    downloaded = 0
    errors = []

    for report in reports:
        url = report.get("downloadUrl")
        if not url:
            continue
        try:
            if creds.expired:
                creds.refresh(Request())
            headers = {"Authorization": f"Bearer {creds.token}"}
            file_response = requests.get(url, headers=headers, timeout=60)
            file_response.raise_for_status()
            text_data = file_response.content.decode("utf-8-sig", errors="replace")
            reader = csv.DictReader(StringIO(text_data))
            for row in reader:
                video_id = row.get("video_id") or row.get("video")
                if not video_id:
                    continue
                impressions = int(float(row.get("video_thumbnail_impressions", 0) or 0))
                ctr = normalise_ctr(row.get("video_thumbnail_impressions_ctr", 0))
                item = totals.setdefault(video_id, {"impressions": 0, "clicks_est": 0.0})
                item["impressions"] += impressions
                item["clicks_est"] += impressions * ctr / 100
            downloaded += 1
        except Exception as exc:
            errors.append(str(exc))

    for item in totals.values():
        item["ctr"] = (
            item["clicks_est"] / item["impressions"] * 100
            if item["impressions"] else 0
        )
    status = {
        "job_created": created,
        "reports_found": len(reports),
        "reports_downloaded": downloaded,
        "errors": errors[:3],
        "job_id": job_id,
    }
    return totals, status


    api_errors = st.session_state.thumbnail_analytics_errors.get(channel_key, [])
    status = st.session_state.thumbnail_report_status.get(channel_key, {})

    if api_errors:
        with st.expander("Analytics / Reporting API details"):
            for err in api_errors:
                st.code(err)

    if status.get("job_created"):
        st.info(
            "YouTube has started generating the thumbnail reach report. "
            "It may take time before the first daily report appears. Scan again later."
        )
    elif status.get("reports_found", 0) == 0:
        st.info(
            "No thumbnail reach report is available yet for this period. "
            "The app has checked for a report job; try scanning again later."
        )
    else:
        st.caption(
            f"Thumbnail reports found: {status.get('reports_found', 0)} | "
            f"Downloaded: {status.get('reports_downloaded', 0)}"
        )

    flagged = []
    for video in videos:
        review = video.get("review")

        if (
            review is None
            or review.get("score", 100) < 80
            or video.get("low_ctr_flag")
            or (
                review is not None
                and any("crowded" in s.lower() for s in review.get("suggestions", []))
            )
        ):
            flagged.append(video)

    if not flagged:
        st.success(
            f"No technical or low-CTR warning was detected in the latest {len(videos)} videos. "
            "This does not guarantee that every thumbnail has strong design or readability."
        )
        return

    st.warning(f"{len(flagged)} video(s) need attention. Only these are shown.")
    for i, video in enumerate(flagged, 1):
        review = video.get("review")
        idea = make_thumbnail_idea(channel_key, video.get("title", "Untitled"), review)
        with st.expander(f'{i}. {video.get("title", "Untitled video")}', expanded=True):
            st.write(f'Lifetime views: {video.get("views", 0):,} | Published: {video.get("published", "Unknown")}')
            if video.get("thumbnail_url"):
                st.image(video["thumbnail_url"], caption="Current thumbnail", use_container_width=True)
            else:
                st.warning("Current thumbnail image is unavailable.")

            analytics = video.get("analytics")
            reach = video.get("reach")
            cols = st.columns(5)
            if reach:
                cols[0].metric("Thumbnail impressions", f'{reach["impressions"]:,}')
                cols[1].metric("Thumbnail CTR", f'{reach["ctr"]:.2f}%')
            else:
                cols[0].metric("Thumbnail impressions", "Not available")
                cols[1].metric("Thumbnail CTR", "Not available")
            if analytics:
                cols[2].metric("28-day views", f'{analytics["views_28d"]:,}')
                cols[3].metric("Watch time", f'{analytics["watch_minutes_28d"]:.1f} min')
                seconds = int(analytics["avg_view_duration"])
                cols[4].metric("Avg view duration", f"{seconds // 60}:{seconds % 60:02d}")
            else:
                cols[2].metric("28-day views", "Not available")
                cols[3].metric("Watch time", "Not available")
                cols[4].metric("Avg view duration", "Not available")

            if review:
                c1, c2, c3 = st.columns(3)
                c1.metric("Technical score", f'{review["score"]}/100')
                c2.metric("Resolution", f'{review["width"]} × {review["height"]}')
                c3.metric("Contrast", f'{review["contrast"]:.1f}')
                st.markdown("**Detected technical problems**")
                for problem in idea["problems"]:
                    st.write(f"• {problem}")
            else:
                st.warning("Thumbnail image could not be downloaded for technical inspection.")

            if video.get("low_ctr_flag"):
                st.warning(
                    "This video's thumbnail CTR is at least 25% below the channel median "
                    "among videos with 300+ impressions. Review title and thumbnail together."
                )
                st.write(
                    "The video has received enough impressions for a comparison, but a "
                    "smaller share of impressions became views. Consider a clearer visual "
                    "promise, stronger subject separation and a more specific title."
                )

            st.markdown("### Suggested new thumbnail design")
            st.markdown(f'**Main visual:** {idea["subject"]}')
            st.markdown(f'**RYAN character:** {idea["character"]}')
            st.markdown(f'**Suggested thumbnail text:** `{idea["short_text"]}`')
            st.markdown("**Text detected in current thumbnail:**")
            if idea.get("extracted_text"):
                st.write(idea["extracted_text"])
            else:
                st.caption("No readable text detected by OCR.")
            st.markdown(f'**Layout:** {idea["layout"]}')
            st.markdown(f'**Brand style:** {idea["palette"]}')
            st.caption("Advice only. This app does not generate or change any YouTube thumbnail.")


# ==================================================
# MAIN MENU
# ==================================================
section = st.sidebar.radio(
    "Select Section",
    [
        "Dashboard", "RYAN FINANCE", "RYAN PSYCHOLOGY",
        "Daily Channel Audit", "Video Performance Analysis",
        "Warnings & Approvals", "Thumbnail Manager",
        "All Prompts Library", "Performance History",
        "Settings & Connections",
    ],
)

if section == "Dashboard":
    st.header("Main Dashboard")
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("💰 RYAN FINANCE")
        show_channel("finance")
    with c2:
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
    st.warning("This audit only reads YouTube data. It does not change videos or channel settings.")
    if st.button("RUN DAILY AUDIT — BOTH CHANNELS", type="primary", use_container_width=True):
        for key in CHANNELS:
            try:
                with st.spinner(f"Auditing {CHANNELS[key]}..."):
                    result = run_channel_audit(key)
                st.session_state.audit_results[key] = result
                st.success(f'{CHANNELS[key]} audit completed and saved.')
            except Exception as exc:
                st.error(f'{CHANNELS[key]} audit failed: {exc}')
    for key in CHANNELS:
        result = st.session_state.audit_results.get(key)
        if result:
            st.divider()
            display_audit(result)

elif section == "Video Performance Analysis":
    st.header("🎬 Video Performance Analysis")
    st.write("Analyze latest videos using views, likes and comments.")
    st.warning("Read-only analysis. It does not edit videos.")
    if st.button("ANALYZE BOTH CHANNELS", type="primary", use_container_width=True):
        for key in CHANNELS:
            try:
                with st.spinner(f'Analyzing {CHANNELS[key]}...'):
                    result = run_video_analysis(key)
                st.session_state.video_analysis_results[key] = result
                st.success(f'{CHANNELS[key]} analysis completed.')
            except Exception as exc:
                st.error(f'{CHANNELS[key]} analysis failed: {exc}')
    for key in CHANNELS:
        result = st.session_state.video_analysis_results.get(key)
        if result:
            st.divider()
            display_video_analysis(result)

elif section == "Warnings & Approvals":
    st.header("⚠️ Warnings & Approvals")
    st.warning("No YouTube changes will be made without your explicit approval.")
    st.info("Thumbnail Manager provides warnings and written redesign ideas only.")

elif section == "Thumbnail Manager":
    st.header("🖼️ Thumbnail Manager")
    st.caption("Read-only thumbnail and performance review for both channels.")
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
            supabase.table("daily_audit_history").select("*")
            .order("audit_date", desc=True).limit(50).execute()
        )
        if history.data:
            for item in history.data:
                name = CHANNELS.get(item["channel_key"], item["channel_key"])
                st.write(f'**{name}** — {item["audit_date"]}')
                c1, c2, c3 = st.columns(3)
                c1.metric("Subscribers", f'{int(item.get("subscribers", 0)):,}')
                c2.metric("Views", f'{int(item.get("total_views", 0)):,}')
                c3.metric("Videos", f'{int(item.get("video_count", 0)):,}')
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
