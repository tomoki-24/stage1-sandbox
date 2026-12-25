# ===== 段 1 の試しの runner =====
# 網には出ない。決まった試しの記事を 3 本、JSON で標準出力に出すだけ。
import json
import sys

# ----- 試しの記事（中身は決まっている） -----
ARTICLES = [
    {"id": "t1", "title": "試しの記事 1", "body": "段 1 の試しの記事です。明日の天気は晴れの見込みです。"},
    {"id": "t2", "title": "試しの記事 2", "body": "段 1 の試しの記事です。駅前の図書館が、来月から開く時間を 1 時間早めます。"},
    {"id": "t3", "title": "試しの記事 3", "body": "段 1 の試しの記事です。町の公園で、週末に小さな市が開かれます。"},
]

# ----- 出す（どの環境でも UTF-8 のバイトで書く） -----
sys.stdout.buffer.write(json.dumps({"date": "2026-12-18", "articles": ARTICLES}, ensure_ascii=False).encode("utf-8") + b"\n")
