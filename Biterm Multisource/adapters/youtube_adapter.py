import os
from datetime import date, datetime, timezone

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError


def _build_client():
    api_key = os.getenv("YT_API_KEY")
    if not api_key:
        raise RuntimeError("YT_API_KEY no encontrada en .env")
    return build("youtube", "v3", developerKey=api_key)


def _get_videos_in_range(youtube, handle: str, start_date: date,
                          end_date: date, max_videos: int) -> list[str]:
    """Devuelve video IDs del canal cuya fecha de publicación cae en el rango."""
    try:
        ch_response = youtube.channels().list(
            part="contentDetails",
            forHandle=handle
        ).execute()
    except HttpError as e:
        print(f"  [YouTube] Error buscando canal @{handle}: {e}")
        return []

    if not ch_response.get("items"):
        print(f"  [YouTube] Canal no encontrado: @{handle}")
        return []

    uploads_id = ch_response["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]

    video_ids = []
    next_page = None

    while len(video_ids) < max_videos:
        kwargs = dict(part="snippet", playlistId=uploads_id, maxResults=50)
        if next_page:
            kwargs["pageToken"] = next_page

        try:
            pl_response = youtube.playlistItems().list(**kwargs).execute()
        except HttpError as e:
            print(f"  [YouTube] Error paginando playlist de @{handle}: {e}")
            break

        for item in pl_response.get("items", []):
            published_raw = item["snippet"]["publishedAt"]  # ISO 8601 UTC
            published = datetime.fromisoformat(
                published_raw.replace("Z", "+00:00")
            ).astimezone(timezone.utc).date()

            # La playlist viene de más reciente a más antigua → early-exit
            if published < start_date:
                return video_ids

            if published <= end_date:
                video_ids.append(item["snippet"]["resourceId"]["videoId"])

            if len(video_ids) >= max_videos:
                return video_ids

        next_page = pl_response.get("nextPageToken")
        if not next_page:
            break

    return video_ids


def _get_comments(youtube, video_id: str, max_comments: int) -> list[str]:
    comments = []
    next_page = None

    while len(comments) < max_comments:
        try:
            response = youtube.commentThreads().list(
                part="snippet",
                videoId=video_id,
                maxResults=min(100, max_comments - len(comments)),
                textFormat="plainText",
                pageToken=next_page,
            ).execute()
        except HttpError as e:
            if "commentsDisabled" in str(e) or e.resp.status == 403:
                pass  # comentarios desactivados o quota → salir silenciosamente
            else:
                print(f"  [YouTube] Error obteniendo comentarios de {video_id}: {e}")
            break

        for item in response.get("items", []):
            text = item["snippet"]["topLevelComment"]["snippet"]["textDisplay"]
            comments.append(text)

        next_page = response.get("nextPageToken")
        if not next_page:
            break

    return comments


def fetch(start_date: date, end_date: date, config: dict) -> list[str]:
    channels      = config.get("channels", [])
    max_videos    = config.get("max_videos_per_channel", 5)
    max_comments  = config.get("max_comments_per_video", 500)

    youtube = _build_client()
    all_docs = []

    for handle in channels:
        print(f"  [YouTube] Procesando @{handle}...")
        video_ids = _get_videos_in_range(youtube, handle, start_date, end_date, max_videos)

        for vid in video_ids:
            comments = _get_comments(youtube, vid, max_comments)
            if comments:
                print(f"  [YouTube] @{handle} / {vid} → {len(comments)} comentarios")
            all_docs.extend(comments)

    return all_docs
