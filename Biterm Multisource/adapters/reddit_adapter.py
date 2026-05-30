import time
import requests
from datetime import date, datetime

HEADERS = {"User-Agent": "script-tesis/1.0"}


def _flatten_comments(items: list) -> list[str]:
    texts = []
    for item in items:
        if item["kind"] != "t1":
            continue
        data = item["data"]
        body = data.get("body", "").strip()
        if body and body not in ("[deleted]", "[removed]"):
            texts.append(body)
        replies = data.get("replies")
        if replies and isinstance(replies, dict):
            texts.extend(_flatten_comments(replies["data"]["children"]))
    return texts


def _fetch_post_comments(post_id: str, subreddit: str) -> list[str]:
    url = f"https://www.reddit.com/r/{subreddit}/comments/{post_id}.json"
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        data = r.json()
        return _flatten_comments(data[1]["data"]["children"])
    except Exception as e:
        print(f"  [Reddit] Error comentarios {post_id}: {e}")
        return []


def _fetch_subreddit(subreddit: str, listing: str, max_posts: int,
                     start_date: date, end_date: date) -> list[str]:
    MAX_SCAN = 3000

    docs = []
    after = None
    scanned = 0

    while scanned < MAX_SCAN:
        url = f"https://www.reddit.com/r/{subreddit}/{listing}.json?limit=100"
        if after:
            url += f"&after={after}"

        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            print(f"  [Reddit] Error paginando: {e}")
            break

        children = data["data"]["children"]
        if not children:
            break

        for post in children:
            p = post["data"]
            post_date = datetime.utcfromtimestamp(p["created_utc"]).date()
            scanned += 1

            # Con "new" la lista viene de más reciente a más antigua → early-exit
            if listing == "new" and post_date < start_date:
                return docs

            if start_date <= post_date <= end_date:
                selftext = p.get("selftext", "").strip()
                if selftext and selftext not in ("[deleted]", "[removed]"):
                    docs.append(selftext)

                comments = _fetch_post_comments(p["id"], subreddit)
                docs.extend(comments)
                print(f"  [Reddit] '{p['title'][:55]}' → {len(comments)} comentarios")
                time.sleep(1)

                if len(docs) >= max_posts:
                    return docs

        after = data["data"].get("after")
        if not after:
            break

    return docs


def fetch(start_date: date, end_date: date, config: dict) -> list[str]:
    subreddits = config.get("subreddits", ["uruguay"])
    listing    = config.get("listing", "new")
    max_posts  = config.get("max_posts", 200)

    all_docs = []
    for subreddit in subreddits:
        print(f"  [Reddit] Scrapeando r/{subreddit}...")
        docs = _fetch_subreddit(subreddit, listing, max_posts, start_date, end_date)
        print(f"  [Reddit] r/{subreddit} → {len(docs)} documentos")
        all_docs.extend(docs)

    return all_docs
