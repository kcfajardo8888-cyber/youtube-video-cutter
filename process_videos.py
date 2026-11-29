import os
import math
import random
import subprocess
import requests
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload

SRC_FOLDER_ID = '1dYPgbN1_L6fayIu2w2CG6TcUDjLbbEuh'  # 01_元動画
DST_FOLDER_ID = '1RgpI2oPZpjDPv4VkgCpV0eg8CUjzURlh'  # 02_投稿待ち
GOOGLE_API_KEY = os.environ['GOOGLE_API_KEY']

creds = Credentials(
    token=None,
    refresh_token=os.environ['GOOGLE_REFRESH_TOKEN'].strip(),
    token_uri='https://oauth2.googleapis.com/token',
    client_id=os.environ['GOOGLE_CLIENT_ID'].strip(),
    client_secret=os.environ['GOOGLE_CLIENT_SECRET'].strip(),
    scopes=['https://www.googleapis.com/auth/drive']
)
creds.refresh(Request())
drive_service = build('drive', 'v3', credentials=creds)

def fetch_top_restaurants():
    queries = [
        ("French restaurant in Phnom Penh", "フランス料理"),
        ("Steakhouse in Phnom Penh", "ステーキ"),
        ("Cambodian restaurant in Phnom Penh", "カンボジア料理")
    ]
    spots = []
    url = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": GOOGLE_API_KEY,
        "X-Goog-FieldMask": "places.displayName,places.rating,places.userRatingCount"
    }
    for query, genre in queries:
        res = requests.post(url, headers=headers, json={"textQuery": query, "languageCode": "ja"})
        data = res.json()
        for p in data.get("places", []):
            rating = p.get("rating", 0)
            reviews = p.get("userRatingCount", 0)
            if rating >= 4.3 and reviews >= 20:
                name = p.get("displayName", {}).get("text", "")
                spots.append({"name": name, "rating": rating, "genre": genre})
    return spots

def make_kansai_caption(spot):
    templates = [
        f"★{spot['rating']}の{spot['genre']}！\n「{spot['name']}」マジで美味すぎて優勝やで！",
        f"プノンペンで評判の{spot['genre']}やで！\n★{spot['rating']}「{spot['name']}」行かな損するわ〜！",
        f"ハズレなしの絶品{spot['genre']}見つけたで！\n★{spot['rating']}「{spot['name']}」最高すぎるやろ！",
        f"現地でも大人気の{spot['genre']}スポット！\n★{spot['rating']}「{spot['name']}」一回食べてみぃ！"
    ]
    return random.choice(templates)

def get_video_duration(filepath):
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", filepath]
    out = subprocess.check_output(cmd).decode().strip()
    return float(out)

def main():
    query = f"'{SRC_FOLDER_ID}' in parents and mimeType contains 'video/' and trashed = false"
    results = drive_service.files().list(q=query, fields="files(id, name)").execute()
    files = results.get('files', [])
    if not files:
        print("元動画フォルダに動画がありません。")
        return

    spots = fetch_top_restaurants()
    if not spots:
        print("高評価店舗が見つかりませんでした。")
        return

    target = files[0]
    input_path = "input.mp4"
    request = drive_service.files().get_media(fileId=target['id'])
    with open(input_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()

    duration = min(get_video_duration(input_path), 600.0)
    num_clips = math.floor(duration / 10)
    print(f"動画時間: {duration}秒 -> {num_clips}本の10秒動画を作成します。")

    for i in range(num_clips):
        start_sec = i * 10
        spot = spots[i % len(spots)]
        caption = make_kansai_caption(spot)
        with open("caption.txt", "w", encoding="utf-8") as cf:
            cf.write(caption)

        safe_name = "".join(c for c in spot['name'] if c.isalnum() or c in (' ', '_', '-')).strip()
        out_filename = f"{i+1:02d}_{safe_name}_{spot['genre']}.mp4"

        vf = (
            "scale=1080:1920:force_original_aspect_ratio=decrease,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,"
            "drawbox=x=0:y=140:w=1080:h=260:color=black@0.9:t=fill,"
            "drawtext=fontfile=/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc:"
            "textfile=caption.txt:fontcolor=white:fontsize=44:line_spacing=18:"
            "x=(w-text_w)/2:y=210"
        )

        cmd = [
            "ffmpeg", "-y", "-ss", str(start_sec), "-t", "10", "-i", input_path,
            "-vf", vf, "-c:v", "libx264", "-preset", "fast", "-c:a", "aac", out_filename
        ]
        subprocess.run(cmd, check=True)

        file_metadata = {'name': out_filename, 'parents': [DST_FOLDER_ID]}
        media = MediaFileUpload(out_filename, mimetype='video/mp4', resumable=True)
        drive_service.files().create(body=file_metadata, media_body=media, fields='id').execute()
        os.remove(out_filename)
        print(f"アップロード完了: {out_filename}")

    drive_service.files().update(fileId=target['id'], body={'trashed': True}).execute()

if __name__ == "__main__":
    main()
