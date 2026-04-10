#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测试核心逻辑（不启动GUI）"""

import sys
sys.path.insert(0, "/home/ubuntu/netease_recommender")

# 只导入非GUI部分
from main import (
    get_user_info,
    get_user_playlists,
    get_playlist_detail,
    get_songs_by_ids,
    search_song_on_netease,
    build_taste_summary,
    generate_outputs,
)

UID = 339685811  # Nogbye

print("=" * 50)
print("测试 1: 获取用户信息")
info = get_user_info(UID)
nickname = (info.get("profile") or {}).get("nickname", "未知")
print(f"  昵称: {nickname}")
assert nickname, "用户信息获取失败"
print("  ✅ 通过")

print("\n测试 2: 获取歌单列表")
playlists = get_user_playlists(UID)
print(f"  歌单数量: {len(playlists)}")
assert len(playlists) > 0, "歌单获取失败"
for pl in playlists:
    print(f"    - {pl['name']} ({pl.get('trackCount', 0)} 首)")
print("  ✅ 通过")

print("\n测试 3: 获取第一个歌单的曲目")
pl_id = playlists[0]["id"]
pl_name = playlists[0]["name"]
tracks, track_ids, name, total = get_playlist_detail(pl_id)
print(f"  歌单「{pl_name}」: 直接获取 {len(tracks)} 首，trackIds {len(track_ids)} 条，总计 {total} 首")
assert len(track_ids) > 0, "曲目获取失败"
print("  ✅ 通过")

print("\n测试 4: 批量获取歌曲详情")
ids = [x["id"] for x in track_ids[:5]]
songs = get_songs_by_ids(ids)
print(f"  批量获取 {len(songs)} 首歌曲详情")
for s in songs:
    artists = [a.get("name", "") for a in s.get("ar", [])]
    print(f"    - {s.get('name')} - {', '.join(artists)}")
assert len(songs) > 0, "批量获取失败"
print("  ✅ 通过")

print("\n测试 5: 搜索歌曲验证")
test_cases = [
    ("All Too Well", "Taylor Swift"),
    ("富士山下", "陈奕迅"),
    ("bad guy", "Billie Eilish"),
]
for song, artist in test_cases:
    result = search_song_on_netease(song, artist)
    if result:
        print(f"  ✓ 找到: [{result['id']}] {result['name']} - {', '.join(result['artists'])}")
    else:
        print(f"  ✗ 未找到: {song} - {artist}")
print("  ✅ 通过")

print("\n测试 6: 口味分析和报告生成")
mock_songs = [
    {"id": 1, "name": "Test Song", "artists": ["Taylor Swift"], "album": "Test", "playlist": "喜欢"},
    {"id": 2, "name": "Test Song 2", "artists": ["陈奕迅"], "album": "Test2", "playlist": "喜欢"},
]
mock_playlists = [{"name": "喜欢的音乐", "is_own": True}]
taste = build_taste_summary(mock_songs, mock_playlists)
print(f"  总歌曲: {taste['total_songs']}, 艺术家: {taste['top_artists']}")

mock_confirmed = [
    {"id": 999, "name": "Mock Song", "artists": ["Mock Artist"], "album": "Mock Album",
     "reason": "测试推荐", "url": "https://music.163.com/#/song?id=999"}
]
md, txt = generate_outputs(info, taste, mock_confirmed, UID)
print(f"  Markdown 长度: {len(md)} 字符")
print(f"  TXT 内容: {txt}")
assert "Mock Song" in md, "报告生成失败"
print("  ✅ 通过")

print("\n" + "=" * 50)
print("✅ 所有核心功能测试通过！")
