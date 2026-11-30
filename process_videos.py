import os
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
from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload

SRC_FOLDER_ID = '1dYPgbN1_L6fayIu2w2CG6TcUDjLbbEuh'  # 01_元動画
DST_FOLDER_ID = '1RgpI2oPZpjDPv4VkgCpV0eg8CUjzURlh'  # 02_投稿待ち
GOOGLE_API_KEY = os.environ['GOOGLE_API_KEY'].strip()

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

def fetch_spots_by_genre(query, genre):
    spots = []
    url = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": GOOGLE_API_KEY,
        "X-Goog-FieldMask": "places.displayName,places.rating,places.userRatingCount"
    }
    res = requests.post(url, headers=headers, json={"textQuery": query, "languageCode": "ja"})
    data = res.json()
    for p in data.get("places", []):
        rating = p.get("rating", 0)
        reviews = p.get("userRatingCount", 0)
        if rating >= 4.2 and reviews >= 15:
            # 店名は一切省略（...）せずフルネームで取得
            name = p.get("displayName", {}).get("text", "").replace("\r", "").replace("\n", " ").strip()
            spots.append({"name": name, "rating": rating, "genre": genre})
    return spots

def make_kansai_girl_content(spot, num_label):
    # 店名を最大3行まで自動折り返し（省略なし）
    wrapped_name = textwrap.wrap(f"「{spot['name']}」", width=22)
    if len(wrapped_name) > 3:
        wrapped_name = wrapped_name[:3]

    patterns = [
        (
            ["ここめっちゃ美味しくて", "ほんま優勝やねん♪"],
            f"{spot['genre']}、{num_label}軒目！星{spot['rating']}の、{spot['name']}。ここめっちゃ美味しくて、ほんま優勝やねん！"
        ),
        (
            ["プノンペン来たら", "絶対行ってほしいわぁ！"],
            f"{spot['genre']}、{num_label}軒目！星{spot['rating']}の、{spot['name']}。プノンペン来たら、絶対行ってほしいわぁ！"
        ),
        (
            ["ハズレなしで", "ほんま最高すぎるやんね！"],
            f"{spot['genre']}、{num_label}軒目！星{spot['rating']}の、{spot['name']}。ハズレなしで、ほんま最高すぎるやんね！"
        ),
        (
            ["現地でも大人気やから", "一回食べてみぃ♪"],
            f"{spot['genre']}、{num_label}軒目！星{spot['rating']}の、{spot['name']}。現地でも大人気やから、一回食べてみぃ！"
        ),
        (
            ["雰囲気も味もバツグンで", "推しのお店やで！"],
            f"{spot['genre']}、{num_label}軒目！星{spot['rating']}の、{spot['name']}。雰囲気も味もバツグンで、推しのお店やで！"
        )
    ]
    comment_lines, speech = random.choice(patterns)

    # 合計4〜5行のリストを作成（改行文字を一切含まない）
    lines = [f"【{spot['genre']}{num_label}】★{spot['rating']}"] + wrapped_name + comment_lines
    return lines[:5], speech

async def generate_voice(text, out_mp3):
    import os
    import subprocess
    raw_mp3 = out_mp3 + ".raw.mp3"

    try:
        communicate = edge_tts.Communicate(text, "ja-JP-AoiNeural")
        await communicate.save(raw_mp3)
    except Exception as e:
        print(f"edge-tts制限のためgTTSへ自動切替します: {e}")
        from gtts import gTTS
        tts = gTTS(text=text, lang="ja")
        tts.save(raw_mp3)

    # 音声スピードを2.0倍に変換して保存
    subprocess.run(
        ["ffmpeg", "-y", "-i", raw_mp3, "-filter:a", "atempo=2.0", "-vn", out_mp3],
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
    results = drive_service.files().list(q=query, fields="files(id, name)").execute()
    files = results.get('files', [])
    if not files:
        print("元動画フォルダに動画がありません。")
        return

    jp_spots = fetch_spots_by_genre("Japanese restaurant in Phnom Penh", "日本食")
    fr_spots = fetch_spots_by_genre("French restaurant in Phnom Penh", "フランス料理")
    kh_spots = fetch_spots_by_genre("Cambodian restaurant in Phnom Penh", "カンボジア料理")

    if len(jp_spots) < 2 or len(fr_spots) < 2 or len(kh_spots) < 2:
        print("各ジャンル2店舗以上の高評価店舗が取得できませんでした。")
        return

    target = files[0]
    input_path = "input.mp4"
    request = drive_service.files().get_media(fileId=target['id'])
    with open(input_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()

    orig_has_audio = has_audio_stream(input_path)
    duration = min(get_video_duration(input_path), 600.0)
    num_clips = math.floor(duration / 60)
    print(f"動画時間: {duration}秒 -> {num_clips}本の1分(60秒・6店舗音声付き)動画を作成します。")

    for i in range(num_clips):
        start_sec = i * 60
        selected_spots = [
            (jp_spots[(i * 2) % len(jp_spots)], "①"),
            (jp_spots[(i * 2 + 1) % len(jp_spots)], "②"),
            (fr_spots[(i * 2) % len(fr_spots)], "①"),
            (fr_spots[(i * 2 + 1) % len(fr_spots)], "②"),
            (kh_spots[(i * 2) % len(kh_spots)], "①"),
            (kh_spots[(i * 2 + 1) % len(kh_spots)], "②"),
        ]

        font = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
        drawtext_filters = []
        voice_files = []
        # 5行まで綺麗に収まるY座標
        y_positions = [165, 225, 285, 345, 405]

        for idx, (spot, num_label) in enumerate(selected_spots):
            lines, speech_text = make_kansai_girl_content(spot, num_label)
            voice_mp3 = f"voice_{idx}.mp3"

            asyncio.run(generate_voice(speech_text, voice_mp3))
            voice_files.append(voice_mp3)

            t_start = idx * 10
            t_end = (idx + 1) * 10

            for line_idx, line_text in enumerate(lines):
                line_file = f"cap_{idx}_{line_idx}.txt"
                with open(line_file, "w", encoding="utf-8") as cf:
                    cf.write(line_text.strip())
                drawtext_filters.append(
                    f"drawtext=fontfile={font}:textfile={line_file}:fontcolor=white:fontsize=36:"
                    f"x=(w-text_w)/2:y={y_positions[line_idx]}:enable='between(t,{t_start},{t_end})'"
                )

        out_filename = f"{i+1:02d}_プノンペングルメ6選_音声付.mp4"

        vf = (
            "scale=1080:1920:force_original_aspect_ratio=decrease,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,"
            "drawbox=x=0:y=130:w=1080:h=350:color=black@0.9:t=fill,"
            + ",".join(drawtext_filters)
        )

        cmd = ["ffmpeg", "-y", "-ss", str(start_sec), "-t", "60", "-i", input_path]
        for vf_mp3 in voice_files:
            cmd.extend(["-i", vf_mp3])

        audio_filter_parts = []
        mix_labels = []
        for idx in range(6):
            delay_ms = idx * 10000 + 300
            in_idx = idx + 1
            audio_filter_parts.append(f"[{in_idx}:a]adelay={delay_ms}|{delay_ms},volume=1.3[v{idx}]")
            mix_labels.append(f"[v{idx}]")

        if orig_has_audio:
            audio_filter_parts.append("[0:a]volume=0.25[base]")
            mix_labels.insert(0, "[base]")
        else:
            cmd.extend(["-f", "lavfi", "-t", "60", "-i", "anullsrc=r=44100:cl=stereo"])
            audio_filter_parts.append("[7:a]volume=1.0[base]")
            mix_labels.insert(0, "[base]")

        total_inputs = len(mix_labels)
        audio_filter_parts.append(f"{''.join(mix_labels)}amix=inputs={total_inputs}:duration=first:normalize=0[aout]")
        filter_complex = f"[0:v]{vf}[vout];" + ";".join(audio_filter_parts)

        cmd.extend([
            "-filter_complex", filter_complex,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "fast",
            "-c:a", "aac", "-b:a", "192k", "-t", "60",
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
        print(f"アップロード完了: {out_filename}")

    drive_service.files().update(fileId=target['id'], body={'trashed': True}).execute()

if __name__ == "__main__":
    main()
