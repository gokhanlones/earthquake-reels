"""Publish output.jpg as an Instagram Story on the account linked to the Facebook Page.

Uses the never-expiring Facebook Page token (FACEBOOK_PAGE_TOKEN). That token
must include instagram_basic and instagram_content_publishing.

Instagram needs a public image URL, so the image is pushed to the `stories`
branch of this (public) repo and served from raw.githubusercontent.com. The
branch is force-pushed as a single commit each time, so it never grows.
"""
import os
import re
import subprocess
import sys
import tempfile
import time

import requests

GRAPH = "https://graph.facebook.com/v20.0"


def fail(msg):
    raise SystemExit(f"Instagram hikaye: {msg}")


def graph_get(path, token, **params):
    params["access_token"] = token
    r = requests.get(f"{GRAPH}/{path}", params=params, timeout=30)
    data = r.json()
    if not r.ok:
        fail(f"GET {path} başarısız: {data.get('error', {}).get('message', data)}")
    return data


def graph_post(path, token, **data):
    data["access_token"] = token
    r = requests.post(f"{GRAPH}/{path}", data=data, timeout=60)
    result = r.json()
    if not r.ok:
        fail(f"POST {path} başarısız: {result.get('error', {}).get('message', result)}")
    return result


def host_image(quake_id):
    """Push output.jpg to the `stories` branch and return its raw URL."""
    repo = os.environ["GITHUB_REPOSITORY"]
    gh_token = os.environ["GH_TOKEN"]
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", quake_id) + ".jpg"
    with tempfile.TemporaryDirectory() as tmp:
        with open("output.jpg", "rb") as src, open(os.path.join(tmp, name), "wb") as dst:
            dst.write(src.read())

        def git(*args):
            subprocess.run(["git", *args], cwd=tmp, check=True, capture_output=True)

        git("init", "-q", "-b", "stories")
        git("config", "user.name", "github-actions")
        git("config", "user.email", "actions@github.com")
        git("add", name)
        git("commit", "-q", "-m", f"Story image {quake_id}")
        remote = f"https://x-access-token:{gh_token}@github.com/{repo}.git"
        git("push", "-q", "--force", remote, "stories")
    return f"https://raw.githubusercontent.com/{repo}/stories/{name}"


def main():
    token = os.environ.get("FB_TOKEN", "").strip()
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    if not token or not page_id:
        fail("FACEBOOK_PAGE_TOKEN veya FACEBOOK_PAGE_ID eksik.")

    mag = float(os.environ["MAG"])
    min_mag = float(os.environ.get("STORY_MIN_MAG", "3.0") or 3.0)
    if mag < min_mag:
        print(f"M{mag:.1f} < M{min_mag:.1f}, hikaye atlanıyor.")
        return

    # Depth filter: DEPTH arrives like "11 km".
    max_depth = float(os.environ.get("STORY_MAX_DEPTH_KM", "50") or 50)
    m = re.search(r"[-+]?\d+(?:\.\d+)?", os.environ.get("DEPTH", ""))
    if not m:
        print(f"Derinlik okunamadı ({os.environ.get('DEPTH')!r}), hikaye atlanıyor.")
        return
    depth_km = float(m.group())
    if depth_km > max_depth:
        print(f"Derinlik {depth_km:g} km > {max_depth:g} km, hikaye atlanıyor.")
        return

    # Land-only filter using the epicentre coordinates.
    if os.environ.get("STORY_LAND_ONLY", "1") == "1":
        from global_land_mask import globe
        lat, lon = float(os.environ["LAT"]), float(os.environ["LON"])
        if not globe.is_land(lat, lon):
            print(f"Merkez üssü denizde ({lat}, {lon}), hikaye atlanıyor.")
            return

    page = graph_get(page_id, token, fields="instagram_business_account")
    ig_id = (page.get("instagram_business_account") or {}).get("id")
    if not ig_id:
        fail("Sayfaya bağlı Instagram hesabı görünmüyor (token'da instagram_basic izni var mı?).")

    # Stay below Instagram's 24-hour API publishing limit.
    limit = graph_get(f"{ig_id}/content_publishing_limit", token, fields="config,quota_usage")
    entry = (limit.get("data") or [{}])[0]
    usage = entry.get("quota_usage", 0)
    total = (entry.get("config") or {}).get("quota_total", 100)
    if usage >= total - 5:
        print(f"Günlük paylaşım sınırına yakın ({usage}/{total}), hikaye atlanıyor.")
        return

    image_url = host_image(os.environ["QUAKE_ID"])
    print("Görsel adresi:", image_url)

    # Wait until the raw URL actually serves the image.
    for _ in range(12):
        head = requests.get(image_url, timeout=30)
        if head.ok and head.headers.get("content-type", "").startswith("image/"):
            break
        time.sleep(5)
    else:
        fail("Görsel adresi hazır olmadı.")

    container = graph_post(f"{ig_id}/media", token, media_type="STORIES", image_url=image_url)
    creation_id = container.get("id")
    if not creation_id:
        fail(f"Container oluşmadı: {container}")

    for _ in range(20):
        status = graph_get(creation_id, token, fields="status_code").get("status_code")
        if status == "FINISHED":
            break
        if status in ("ERROR", "EXPIRED"):
            fail(f"Container durumu: {status}")
        time.sleep(3)
    else:
        fail("Container zamanında hazır olmadı.")

    if os.environ.get("DRY_RUN") == "1":
        print("DRY_RUN: container hazır, yayınlanmadı.")
        return

    published = graph_post(f"{ig_id}/media_publish", token, creation_id=creation_id)
    if not published.get("id"):
        fail(f"Yayınlanamadı: {published}")
    print(f"Instagram hikayesi paylaşıldı. ID: {published['id']}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        print("git hatası:", (exc.stderr or b"").decode()[-500:], file=sys.stderr)
        raise SystemExit(1)
