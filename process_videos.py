import os
import io
import re
import json
import math
import random
import asyncio
import textwrap
import subprocess
import requests
import edge_tts
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload, MediaIoBaseUpload

SRC_FOLDER_ID = '1dYPgbN1_L6fayIu2w2CG6TcUDjLbbEuh'   # 01_元動画
DST_FOLDER_ID = '1RgpI2oPZpjDPv4VkgCpV0eg8CUjzURlh'   # 02_投稿待ち
DONE_FOLDER_ID = '1JW7M3LWEmmAkY99pQOzU5PxOEsDHaG57'  # 03_投稿済み（処理済み元動画の移動先）
GOOGLE_API_KEY = os.environ['GOOGLE_API_KEY'].strip()
HISTORY_FILENAME = 'used_places.json'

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

def load_used_place_ids():
    query = f"'{DST_FOLDER_ID}' in parents and name = '{HISTORY_FILENAME}' and trashed = false"
    res = drive_service.files().list(q=query, fields="files(id)").execute()
    files = res.get('files', [])
    if not files:
        return set(), None
    file_id = files[0]['id']
    request = drive_service.files().get_media(fileId=file_id)
    fh = io.BytesIO()
    downloader = MediaIoBaseDownload(fh, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    try:
        data = json.loads(fh.getvalue().decode('utf-8'))
        return set(data.get('used_ids', [])), file_id
    except Exception:
        return set(), file_id

def save_used_place_ids(used_ids, file_id):
    content = json.dumps({"used_ids": list(used_ids)}, ensure_ascii=False, indent=2).encode('utf-8')
    media = MediaIoBaseUpload(io.BytesIO(content), mimetype='application/json', resumable=True)
    if file_id:
        drive_service.files().update(fileId=file_id, media_body=media).execute()
    else:
        meta = {'name': HISTORY_FILENAME, 'parents': [DST_FOLDER_ID]}
        drive_service.files().create(body=meta, media_body=media, fields='id').execute()

def extract_review_highlight(reviews):
    """Googleマップの実際の口コミのみから文を抽出（勝手な定型文は一切生成しない）"""
    if not reviews:
        return None
    jp_reviews = []
    other_reviews = []
    for r in reviews:
        txt = r.get("text", {}).get("text", "").replace("\r", "").replace("\n", " ").strip()
        if not txt:
            continue
        if re.search(r'[ぁ-んァ-ヶ一-龥]', txt):
            jp_reviews.append(txt)
        else:
            other_reviews.append(txt)

    target_list = jp_reviews if jp_reviews else other_reviews
    random.shuffle(target_list)

    for txt in target_list:
        sentences = [s.strip() for s in re.split(r'[。！!？?\.]', txt) if 8 <= len(s.strip()) <= 44]
        if sentences:
            return random.choice(sentences)
        clean = txt[:44].strip()
        if len(clean) >= 8:
            return clean
    return None

def fetch_spots_by_genre(base_query, genre, used_ids):
    areas = [
        "Phnom Penh", "BKK1 Phnom Penh", "Toul Tom Poung Phnom Penh",
        "Daun Penh Phnom Penh", "Riverside Phnom Penh", "Chamkarmon Phnom Penh"
    ]
    random.shuffle(areas)
    spots = []
    seen_in_batch = set()

    url = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": GOOGLE_API_KEY,
        "X-Goog-FieldMask": "places.id,places.displayName,places.rating,places.userRatingCount,places.reviews"
    }

    for area in areas:
        query = f"{base_query} in {area}"
        res = requests.post(url, headers=headers, json={"textQuery": query, "languageCode": "ja", "maxResultCount": 20})
        data = res.json()
        for p in data.get("places", []):
            pid = p.get("id", "")
            if not pid or pid in used_ids or pid in seen_in_batch:
                continue
            rating = p.get("rating", 0)
            reviews_count = p.get("userRatingCount", 0)
            if rating >= 4.1 and reviews_count >= 10:
                highlight = extract_review_highlight(p.get("reviews", []))
                if not highlight:
                    continue
                name = p.get("displayName", {}).get("text", "").replace("\r", "").replace("\n", " ").strip()
                seen_in_batch.add(pid)
                spots.append({
                    "id": pid,
                    "name": name,
                    "rating": rating,
                    "reviews_count": reviews_count,
                    "genre": genre,
                    "highlight": highlight
                })
        if len(spots) >= 20:
            break

    random.shuffle(spots)
    return spots

def make_spot_content(spot, num_label):
    wrapped_name = textwrap.wrap(f"「{spot['name']}」", width=22)
    if len(wrapped_name) > 2:
        wrapped_name = wrapped_name[:2]

    highlight = spot['highlight']
    wrapped_review = textwrap.wrap(highlight, width=22)
    if len(wrapped_review) > 2:
        wrapped_review = wrapped_review[:2]

    lines = [f"【{spot['genre']}{num_label}】★{spot['rating']}（口コミ{spot['reviews_count']}件）"] + wrapped_name + wrapped_review
    speech = f"{spot['genre']}{num_label}。星{spot['rating']}、{spot['name']}。{highlight}"
    return lines[:5], speech

async def generate_voice(text, out_mp3):
    raw_mp3 = out_mp3 + ".raw.mp3"
    try:
        communicate = edge_tts.Communicate(text, "ja-JP-AoiNeural")
        await communicate.save(raw_mp3)
    except Exception as e:
        print(f"edge-tts制限のためgTTSへ自動切替します: {e}")
        from gtts import gTTS
        tts = gTTS(text=text, lang="ja")
        tts.save(raw_mp3)

    # 音声スピード 1.5倍（50%アップ）
    subprocess.run(
        ["ffmpeg", "-y", "-i", raw_mp3, "-filter:a", "atempo=1.5", "-vn", out_mp3],
        check=True
    )
    if os.path.exists(raw_mp3):
        os.remove(raw_mp3)

def get_video_duration(filepath):
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", filepath]
    out = subprocess.check_output(cmd).decode().strip()
    return float(out)

def has_audio_stream(filepath):
    cmd = ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "csv=p=0", filepath]
    out = subprocess.check_output(cmd).decode().strip()
    return len(out) > 0

def main():
    query = f"'{SRC_FOLDER_ID}' in parents and mimeType contains 'video/' and trashed = false"
    results = drive_service.files().list(q=query, orderBy="name asc", fields="files(id, name)").execute()
    files = results.get('files', [])
    if not files:
        print("元動画フォルダに動画がありません。")
        return

    used_ids, history_file_id = load_used_place_ids()
    print(f"過去の紹介済み店舗数: {len(used_ids)}件")

    jp_spots = fetch_spots_by_genre("Japanese restaurant", "日本食", used_ids)
    fr_spots = fetch_spots_by_genre("French restaurant", "フランス料理", used_ids)
    kh_spots = fetch_spots_by_genre("Cambodian restaurant", "カンボジア料理", used_ids)

    if len(jp_spots) < 2 or len(fr_spots) < 2 or len(kh_spots) < 2:
        print("未紹介店舗が不足したため、履歴をリセットして再検索します。")
        used_ids = set()
        jp_spots = fetch_spots_by_genre("Japanese restaurant", "日本食", used_ids)
        fr_spots = fetch_spots_by_genre("French restaurant", "フランス料理", used_ids)
        kh_spots = fetch_spots_by_genre("Cambodian restaurant", "カンボジア料理", used_ids)

    if len(jp_spots) < 2 or len(fr_spots) < 2 or len(kh_spots) < 2:
        print("各ジャンル2店舗以上の口コミ付き高評価店舗が取得できませんでした。")
        return

    target = files[0]
    print(f"処理対象元動画: {target['name']}")
    input_path = "input.mp4"
    request = drive_service.files().get_media(fileId=target['id'])
    with open(input_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()

    orig_has_audio = has_audio_stream(input_path)
    duration = min(get_video_duration(input_path), 600.0)
    max_clips_by_spots = min(len(jp_spots) // 2, len(fr_spots) // 2, len(kh_spots) // 2)

    # 60秒ごとの分割に加え、残り時間が40秒以上あれば1本としてカウント（40秒未満は切り捨て）
    full_clips = int(duration // 60)
    remainder = duration - (full_clips * 60)
    raw_num_clips = full_clips + (1 if remainder >= 40.0 else 0)
    num_clips = min(raw_num_clips, max_clips_by_spots)
    print(f"動画時間: {duration:.2f}秒 -> {num_clips}本の縦型動画(40〜60秒・9:16)を作成します。")

    base_name = os.path.splitext(target['name'])[0]

    for i in range(num_clips):
        start_sec = i * 60
        clip_duration = min(60.0, duration - start_sec)
        clip_dur_str = f"{clip_duration:.3f}"
        slot_duration = clip_duration / 6.0

        selected_spots = [
            (jp_spots[i * 2], "①"),
            (jp_spots[i * 2 + 1], "②"),
            (fr_spots[i * 2], "①"),
            (fr_spots[i * 2 + 1], "②"),
            (kh_spots[i * 2], "①"),
            (kh_spots[i * 2 + 1], "②"),
        ]

        font = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
        drawtext_filters = []
        voice_files = []
        y_positions = [165, 225, 285, 345, 405]

        for idx, (spot, num_label) in enumerate(selected_spots):
            used_ids.add(spot['id'])
            lines, speech_text = make_spot_content(spot, num_label)
            voice_mp3 = f"voice_{idx}.mp3"

            asyncio.run(generate_voice(speech_text, voice_mp3))
            voice_files.append(voice_mp3)

            t_start = round(idx * slot_duration, 3)
            t_end = round((idx + 1) * slot_duration - 0.05, 3)

            for line_idx, line_text in enumerate(lines):
                line_file = f"cap_{idx}_{line_idx}.txt"
                with open(line_file, "w", encoding="utf-8") as cf:
                    cf.write(line_text.strip())
                drawtext_filters.append(
                    f"drawtext=fontfile={font}:textfile={line_file}:fontcolor=white:fontsize=34:"
                    f"x=(w-text_w)/2:y={y_positions[line_idx]}:enable='between(t,{t_start},{t_end})'"
                )

        out_filename = f"{i+1:02d}_プノンペングルメ6選_{base_name}.mp4"

        # 横動画(16:9等)を画面いっぱいの9:16(1080x1920)へ中央クロップ変換
        vf = (
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,"
            "drawbox=x=0:y=130:w=1080:h=350:color=black@1.0:t=fill,"
            + ",".join(drawtext_filters)
        )

        cmd = ["ffmpeg", "-y", "-ss", str(start_sec), "-t", clip_dur_str, "-i", input_path]
        for vf_mp3 in voice_files:
            cmd.extend(["-i", vf_mp3])

        audio_filter_parts = []
        mix_labels = []
        for idx in range(6):
            delay_ms = int(round(idx * slot_duration * 1000))
            in_idx = idx + 1
            audio_filter_parts.append(f"[{in_idx}:a]adelay={delay_ms}|{delay_ms},volume=1.3[v{idx}]")
            mix_labels.append(f"[v{idx}]")

        if orig_has_audio:
            audio_filter_parts.append("[0:a]volume=0.25[base]")
            mix_labels.insert(0, "[base]")
        else:
            cmd.extend(["-f", "lavfi", "-t", clip_dur_str, "-i", "anullsrc=r=44100:cl=stereo"])
            audio_filter_parts.append("[7:a]volume=1.0[base]")
            mix_labels.insert(0, "[base]")

        total_inputs = len(mix_labels)
        audio_filter_parts.append(f"{''.join(mix_labels)}amix=inputs={total_inputs}:duration=first:normalize=0[aout]")
        filter_complex = f"[0:v]{vf}[vout];" + ";".join(audio_filter_parts)

        cmd.extend([
            "-filter_complex", filter_complex,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "fast",
            "-c:a", "aac", "-b:a", "192k", "-t", clip_dur_str,
            out_filename
        ])
        subprocess.run(cmd, check=True)

        file_metadata = {'name': out_filename, 'parents': [DST_FOLDER_ID]}
        media = MediaFileUpload(out_filename, mimetype='video/mp4', resumable=True)
        drive_service.files().create(body=file_metadata, media_body=media, fields='id').execute()
        os.remove(out_filename)
        for vf_mp3 in voice_files:
            if os.path.exists(vf_mp3):
                os.remove(vf_mp3)
        print(f"アップロード完了: {out_filename} ({clip_duration:.2f}秒)")

    save_used_place_ids(used_ids, history_file_id)

    # 処理済みの元動画はゴミ箱に入れず、03_投稿済みフォルダへ移動して保管する
    drive_service.files().update(
        fileId=target['id'],
        addParents=DONE_FOLDER_ID,
        removeParents=SRC_FOLDER_ID,
        fields='id, parents'
    ).execute()
    print(f"元動画を03_投稿済みフォルダへ移動しました: {target['name']}")

if __name__ == "__main__":
    main()
