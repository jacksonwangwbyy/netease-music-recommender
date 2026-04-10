#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
网易云音乐个性化推荐工具
实时查询用户歌单 → LLM分析口味 → 实时搜索验证推荐 → 输出报告
"""

import sys
import os
import re
import json
import time
import threading
import traceback
from datetime import datetime

import requests
from openai import OpenAI

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QTextEdit, QSpinBox, QComboBox,
    QFileDialog, QMessageBox, QProgressBar, QGroupBox, QFrame,
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QObject
from PyQt5.QtGui import QFont, QColor, QTextCursor, QPalette

# ─────────────────────────────────────────────────────────────────────────────
# 网易云 API 工具函数
# ─────────────────────────────────────────────────────────────────────────────
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://music.163.com",
}


def api_get(url, params=None, timeout=15):
    r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
    return r.json()


def api_post(url, data=None, timeout=10):
    r = requests.post(url, data=data, headers=HEADERS, timeout=timeout)
    return r.json()


def get_user_info(uid: int) -> dict:
    try:
        return api_get(f"https://music.163.com/api/user/detail/{uid}")
    except Exception:
        return {}


def get_user_playlists(uid: int) -> list:
    try:
        data = api_get(
            "https://music.163.com/api/user/playlist",
            params={"uid": uid, "limit": 1000, "offset": 0},
        )
        return data.get("playlist", [])
    except Exception:
        return []


def get_playlist_detail(playlist_id: int):
    """返回 (tracks, track_ids, name, total_count)"""
    try:
        data = api_get(
            "https://music.163.com/api/v3/playlist/detail",
            params={"id": playlist_id, "n": 1000, "s": 8},
        )
        if data.get("code") == 200:
            pl = data.get("playlist", {})
            return (
                pl.get("tracks", []),
                pl.get("trackIds", []),
                pl.get("name", ""),
                pl.get("trackCount", 0),
            )
    except Exception:
        pass
    return [], [], "", 0


def get_songs_by_ids(song_ids: list) -> list:
    if not song_ids:
        return []
    c = json.dumps([{"id": sid} for sid in song_ids])
    try:
        data = api_post(
            "https://music.163.com/api/v3/song/detail",
            data={"c": c},
        )
        return data.get("songs", [])
    except Exception:
        return []


def search_song_on_netease(song_name: str, artist: str):
    """在网易云搜索歌曲，返回最匹配的结果 dict 或 None"""
    query = f"{song_name} {artist}"
    try:
        data = api_post(
            "https://music.163.com/api/search/get",
            data={"s": query, "type": 1, "limit": 5, "offset": 0},
        )
        songs = data.get("result", {}).get("songs", [])
        for s in songs:
            s_artists = [a.get("name", "") for a in s.get("artists", [])]
            s_name = s.get("name", "")
            artist_match = any(
                artist.lower() in a.lower() or a.lower() in artist.lower()
                for a in s_artists
            )
            name_match = (
                song_name.lower() in s_name.lower()
                or s_name.lower() in song_name.lower()
            )
            if artist_match and name_match:
                return {
                    "id": s.get("id"),
                    "name": s_name,
                    "artists": s_artists,
                    "album": (s.get("album") or {}).get("name", ""),
                }
    except Exception:
        pass
    return None


# ─────────────────────────────────────────────────────────────────────────────
# 核心业务逻辑
# ─────────────────────────────────────────────────────────────────────────────

def collect_user_songs(uid: int, log_fn, stop_flag) -> tuple:
    """拉取用户所有歌单曲目，返回 (all_songs_list, playlist_meta)"""
    log_fn("正在获取用户歌单列表...")
    playlists = get_user_playlists(uid)
    if not playlists:
        raise RuntimeError("无法获取用户歌单，请检查用户ID是否正确或网络是否连通。")

    log_fn(f"发现 {len(playlists)} 个歌单，开始逐一获取曲目...")

    all_songs = {}
    playlist_meta = []

    for pl in playlists:
        if not stop_flag():
            break

        pl_id = pl.get("id")
        pl_name = pl.get("name", "未知歌单")
        pl_count = pl.get("trackCount", 0)
        log_fn(f"  ↳ 获取「{pl_name}」({pl_count} 首)...")

        tracks, track_ids, _, _ = get_playlist_detail(pl_id)

        def add_track(t, pl_name=pl_name):
            sid = t.get("id")
            if not sid:
                return
            artists = [a.get("name", "") for a in t.get("ar", t.get("artists", []))]
            album = t.get("al", t.get("album")) or {}
            all_songs[sid] = {
                "id": sid,
                "name": t.get("name", ""),
                "artists": artists,
                "album": album.get("name", ""),
                "playlist": pl_name,
            }

        for t in tracks:
            add_track(t)

        if track_ids and len(tracks) < len(track_ids):
            existing = {t.get("id") for t in tracks}
            missing = [x["id"] for x in track_ids if x["id"] not in existing]
            for i in range(0, len(missing), 100):
                if not stop_flag():
                    break
                for s in get_songs_by_ids(missing[i: i + 100]):
                    sid = s.get("id")
                    if not sid:
                        continue
                    artists = [a.get("name", "") for a in s.get("ar", [])]
                    album = s.get("al") or {}
                    all_songs[sid] = {
                        "id": sid,
                        "name": s.get("name", ""),
                        "artists": artists,
                        "album": album.get("name", ""),
                        "playlist": pl_name,
                    }
                time.sleep(0.3)

        playlist_meta.append({
            "id": pl_id,
            "name": pl_name,
            "count": pl_count,
            "is_own": pl.get("creator", {}).get("userId") == uid,
        })
        time.sleep(0.4)

    return list(all_songs.values()), playlist_meta


def build_taste_summary(songs: list, playlists: list) -> dict:
    artist_count = {}
    for s in songs:
        for a in s["artists"]:
            if a:
                artist_count[a] = artist_count.get(a, 0) + 1
    top_artists = sorted(artist_count.items(), key=lambda x: -x[1])[:40]
    pl_names = [p["name"] for p in playlists if p.get("is_own")]
    return {
        "total_songs": len(songs),
        "top_artists": top_artists,
        "playlist_names": pl_names,
    }


def ask_llm_for_recommendations(
    taste: dict, user_songs: list, api_key: str, log_fn, model: str
) -> list:
    client = OpenAI(api_key=api_key, base_url="https://api.openai.com/v1")

    existing_sample = "\n".join(
        f"{s['name']} - {', '.join(s['artists'])}" for s in user_songs[:300]
    )
    top_artists_str = "\n".join(
        f"  {a}: {c} 首" for a, c in taste["top_artists"][:25]
    )
    pl_names_str = "、".join(taste["playlist_names"]) or "（无）"

    prompt = f"""你是一位专业的音乐推荐专家。请根据以下用户的网易云音乐收藏数据，为他/她推荐 60 首他/她可能喜欢但**尚未收藏**的歌曲。

## 用户音乐数据

**收藏总量**：{taste['total_songs']} 首

**最常听的艺术家（按收藏数量排序）**：
{top_artists_str}

**用户自建歌单名称**：{pl_names_str}

**用户已收藏歌曲样本（前300首）**：
{existing_sample}

## 推荐要求

1. 推荐的歌曲必须是**真实存在**的歌曲，且在网易云音乐上可以搜索到。
2. 推荐的歌曲不能是上面"已收藏歌曲样本"中已有的歌曲。
3. 要基于用户的真实口味进行推荐，不要只推荐热门榜单歌曲，要有深度。
4. 推荐要覆盖用户喜欢的不同风格（华语流行、欧美流行、说唱、独立音乐等）。
5. 每首歌附上一句简短的推荐理由（30字以内，说明为什么适合这位用户）。
6. 如果用户有明显的某位艺术家偏好，可以推荐该艺术家的其他未收藏作品。
7. 也可以推荐风格相似的其他艺术家的作品。

## 输出格式

请严格按照以下 JSON 格式输出，不要有任何其他文字：

```json
[
  {{"song": "歌曲名", "artist": "艺术家名", "reason": "推荐理由"}},
  ...
]
```

请推荐 60 首歌曲。"""

    log_fn("正在调用 AI 分析音乐口味并生成推荐列表（约需 15-30 秒）...")

    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.7,
        max_tokens=4000,
    )
    content = response.choices[0].message.content.strip()

    json_match = re.search(r"\[.*\]", content, re.DOTALL)
    if json_match:
        recommendations = json.loads(json_match.group())
    else:
        recommendations = json.loads(content)

    log_fn(f"AI 生成了 {len(recommendations)} 条推荐候选。")
    return recommendations


def verify_on_netease(
    recommendations: list, user_song_ids: set, target: int, log_fn, stop_flag
) -> list:
    confirmed = []
    log_fn(f"\n开始在网易云音乐上实时验证 {len(recommendations)} 条推荐...")

    for i, rec in enumerate(recommendations):
        if not stop_flag() or len(confirmed) >= target:
            break

        song_name = rec.get("song", "").strip()
        artist = rec.get("artist", "").strip()
        reason = rec.get("reason", "")

        if not song_name or not artist:
            continue

        log_fn(f"  [{i+1}/{len(recommendations)}] 搜索：{song_name} - {artist}")
        result = search_song_on_netease(song_name, artist)

        if result and result["id"] not in user_song_ids:
            confirmed.append({
                "id": result["id"],
                "name": result["name"],
                "artists": result["artists"],
                "album": result["album"],
                "reason": reason,
                "url": f"https://music.163.com/#/song?id={result['id']}",
            })
            log_fn(f"    ✓ [{result['id']}] {result['name']} - {', '.join(result['artists'])}")
        elif not result:
            log_fn(f"    ✗ 未在网易云找到该歌曲")
        else:
            log_fn(f"    ✗ 已在用户收藏中，跳过")

        time.sleep(0.25)

    log_fn(f"\n验证完成，共确认 {len(confirmed)} 首可用推荐。")
    return confirmed


def generate_outputs(user_info: dict, taste: dict, confirmed: list, uid: int) -> tuple:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    nickname = (user_info.get("profile") or {}).get("nickname", str(uid))

    top_artists_table = "\n".join(
        f"| {a} | {c} 首 |" for a, c in taste["top_artists"][:15]
    )
    song_rows = "\n".join(
        f"| {i+1} | [{r['name']}]({r['url']}) | {', '.join(r['artists'])} | {r['album']} | {r['reason']} |"
        for i, r in enumerate(confirmed[:50])
    )
    txt_lines = [
        f"{r['name']} - {', '.join(r['artists'])}" for r in confirmed[:50]
    ]

    md = f"""# 网易云音乐个性化推荐报告

**用户**：{nickname}（ID: {uid}）  
**生成时间**：{now}  
**收藏总量**：{taste['total_songs']} 首

---

## 音乐口味分析

根据对你收藏的 **{taste['total_songs']} 首**歌曲的实时分析，你最常听的艺术家如下：

| 艺术家 | 收藏数量 |
| :--- | :--- |
{top_artists_table}

---

## 如何导入到网易云音乐

将同目录下的 `推荐歌单_导入.txt` 文件打开，复制全部文字。  
打开网易云音乐 App → 我的 → 创建的歌单右侧「···」→ **一键导入外部音乐** → 粘贴 → 匹配。

---

## 推荐歌单（共 {len(confirmed[:50])} 首）

| # | 歌曲 | 艺术家 | 专辑 | 推荐理由 |
| :--- | :--- | :--- | :--- | :--- |
{song_rows}

---

*本报告由「网易云音乐个性化推荐工具」生成，推荐结果基于实时 AI 分析。*
"""
    return md, "\n".join(txt_lines)


# ─────────────────────────────────────────────────────────────────────────────
# 后台工作线程
# ─────────────────────────────────────────────────────────────────────────────

class Worker(QObject):
    log_signal   = pyqtSignal(str, str)   # (message, level)
    done_signal  = pyqtSignal(str, str)   # (md_path, txt_path)
    error_signal = pyqtSignal(str)

    def __init__(self, uid, api_key, model, save_dir, target):
        super().__init__()
        self.uid = uid
        self.api_key = api_key
        self.model = model
        self.save_dir = save_dir
        self.target = target
        self._running = True

    def stop(self):
        self._running = False

    def _stop_flag(self):
        return self._running

    def _log(self, msg, level=""):
        self.log_signal.emit(msg, level)

    def run(self):
        try:
            self._log("=" * 55, "head")
            self._log("  网易云音乐个性化推荐工具 · 开始运行", "head")
            self._log("=" * 55, "head")

            # Step 1
            self._log(f"正在查询用户 ID: {self.uid} ...", "info")
            user_info = get_user_info(self.uid)
            nickname = (user_info.get("profile") or {}).get("nickname", str(self.uid))
            self._log(f"用户昵称：{nickname}", "ok")

            # Step 2
            songs, playlists = collect_user_songs(
                self.uid, self._log, self._stop_flag
            )
            self._log(f"共收集到 {len(songs)} 首歌曲。", "ok")
            if not self._running:
                return

            # Step 3
            self._log("正在统计音乐口味...", "info")
            taste = build_taste_summary(songs, playlists)
            top10 = "、".join(f"{a}({c})" for a, c in taste["top_artists"][:10])
            self._log(f"Top 10 艺术家：{top10}", "ok")
            if not self._running:
                return

            # Step 4
            recs = ask_llm_for_recommendations(
                taste, songs, self.api_key, self._log, self.model
            )
            if not recs:
                self.error_signal.emit("AI 未能生成推荐，请检查 API Key 或网络。")
                return
            if not self._running:
                return

            # Step 5
            user_ids = {s["id"] for s in songs}
            confirmed = verify_on_netease(
                recs, user_ids, self.target, self._log, self._stop_flag
            )
            if not confirmed:
                self.error_signal.emit("未能在网易云找到任何可用推荐歌曲。")
                return

            # Step 6
            self._log("正在生成报告文件...", "info")
            md_content, txt_content = generate_outputs(
                user_info, taste, confirmed, self.uid
            )

            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_nick = re.sub(r'[\\/:*?"<>|]', "_", nickname)
            md_path  = os.path.join(self.save_dir, f"推荐报告_{safe_nick}_{ts}.md")
            txt_path = os.path.join(self.save_dir, f"推荐歌单_导入_{safe_nick}_{ts}.txt")

            with open(md_path,  "w", encoding="utf-8") as f:
                f.write(md_content)
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write(txt_content)

            self._log(f"✅ 报告已保存：{md_path}", "ok")
            self._log(f"✅ 导入文件已保存：{txt_path}", "ok")
            self._log("=" * 55, "head")
            self._log(f"  完成！共推荐 {len(confirmed)} 首歌曲。", "head")
            self._log("=" * 55, "head")

            self.done_signal.emit(md_path, txt_path)

        except Exception as e:
            self.error_signal.emit(f"{e}\n\n{traceback.format_exc()}")


# ─────────────────────────────────────────────────────────────────────────────
# 主窗口
# ─────────────────────────────────────────────────────────────────────────────

STYLE = """
QMainWindow, QWidget#central {
    background-color: #f5f5f5;
}
QGroupBox {
    font-family: "Microsoft YaHei", "微软雅黑", sans-serif;
    font-size: 10pt;
    font-weight: bold;
    border: 1px solid #ddd;
    border-radius: 6px;
    margin-top: 8px;
    padding-top: 8px;
    background: #fff;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #444;
}
QLabel {
    font-family: "Microsoft YaHei", "微软雅黑", sans-serif;
    font-size: 10pt;
    color: #333;
}
QLineEdit, QSpinBox, QComboBox {
    font-family: "Microsoft YaHei", "微软雅黑", sans-serif;
    font-size: 10pt;
    border: 1px solid #ccc;
    border-radius: 4px;
    padding: 4px 8px;
    background: #fff;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border-color: #c62f2f;
}
QPushButton#startBtn {
    font-family: "Microsoft YaHei", "微软雅黑", sans-serif;
    font-size: 11pt;
    font-weight: bold;
    background-color: #c62f2f;
    color: white;
    border: none;
    border-radius: 6px;
    padding: 8px 28px;
}
QPushButton#startBtn:hover { background-color: #a82525; }
QPushButton#startBtn:disabled { background-color: #ccc; }
QPushButton#stopBtn {
    font-family: "Microsoft YaHei", "微软雅黑", sans-serif;
    font-size: 11pt;
    background-color: #777;
    color: white;
    border: none;
    border-radius: 6px;
    padding: 8px 18px;
}
QPushButton#stopBtn:hover { background-color: #555; }
QPushButton#stopBtn:disabled { background-color: #ccc; }
QPushButton#browseBtn {
    font-family: "Microsoft YaHei", "微软雅黑", sans-serif;
    font-size: 9pt;
    background-color: #e0e0e0;
    border: 1px solid #ccc;
    border-radius: 4px;
    padding: 4px 10px;
}
QPushButton#browseBtn:hover { background-color: #d0d0d0; }
QProgressBar {
    border: 1px solid #ddd;
    border-radius: 4px;
    background: #eee;
    height: 8px;
    text-align: center;
}
QProgressBar::chunk { background-color: #c62f2f; border-radius: 4px; }
QTextEdit {
    font-family: "Consolas", "Courier New", monospace;
    font-size: 9pt;
    background-color: #1e1e1e;
    color: #d4d4d4;
    border: none;
    border-radius: 4px;
}
"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("网易云音乐个性化推荐工具")
        self.setMinimumSize(820, 720)
        self._worker = None
        self._thread = None
        self._build_ui()
        self.setStyleSheet(STYLE)

    def _build_ui(self):
        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── 顶部标题栏 ──
        header = QWidget()
        header.setFixedHeight(72)
        header.setStyleSheet("background-color: #c62f2f;")
        h_lay = QVBoxLayout(header)
        h_lay.setAlignment(Qt.AlignCenter)
        t1 = QLabel("🎵  网易云音乐个性化推荐工具")
        t1.setStyleSheet("color: white; font-size: 16pt; font-weight: bold; font-family: '微软雅黑';")
        t1.setAlignment(Qt.AlignCenter)
        t2 = QLabel("实时分析你的音乐口味 · AI 智能推荐 · 一键导入网易云")
        t2.setStyleSheet("color: #ffcccc; font-size: 9pt; font-family: '微软雅黑';")
        t2.setAlignment(Qt.AlignCenter)
        h_lay.addWidget(t1)
        h_lay.addWidget(t2)
        root.addWidget(header)

        # ── 主内容区 ──
        content = QWidget()
        c_lay = QVBoxLayout(content)
        c_lay.setContentsMargins(16, 12, 16, 16)
        c_lay.setSpacing(10)
        root.addWidget(content)

        # 设置面板
        cfg_box = QGroupBox("  参数设置")
        cfg_lay = QVBoxLayout(cfg_box)
        cfg_lay.setSpacing(8)

        def field_row(label_text, widget, hint=""):
            row = QHBoxLayout()
            lbl = QLabel(label_text)
            lbl.setFixedWidth(130)
            row.addWidget(lbl)
            row.addWidget(widget)
            if hint:
                h = QLabel(hint)
                h.setStyleSheet("color: #999; font-size: 8pt;")
                row.addWidget(h)
            row.addStretch()
            return row

        self.uid_edit = QLineEdit()
        self.uid_edit.setPlaceholderText("例如：339685811")
        self.uid_edit.setFixedWidth(180)
        cfg_lay.addLayout(field_row(
            "网易云用户 ID：", self.uid_edit,
            "在网页版个人主页 URL 中获取，如 music.163.com/user/home?id=XXXXXXX"
        ))

        self.apikey_edit = QLineEdit()
        self.apikey_edit.setEchoMode(QLineEdit.Password)
        self.apikey_edit.setPlaceholderText("sk-...")
        self.apikey_edit.setFixedWidth(400)
        cfg_lay.addLayout(field_row("OpenAI API Key：", self.apikey_edit))

        # 模型 + 数量 同行
        model_row = QHBoxLayout()
        model_lbl = QLabel("AI 模型：")
        model_lbl.setFixedWidth(130)
        self.model_combo = QComboBox()
        self.model_combo.addItems(["gpt-4o-mini", "gpt-4o", "gpt-4-turbo", "gpt-3.5-turbo"])
        self.model_combo.setFixedWidth(160)
        count_lbl = QLabel("  推荐数量：")
        self.count_spin = QSpinBox()
        self.count_spin.setRange(10, 100)
        self.count_spin.setSingleStep(5)
        self.count_spin.setValue(50)
        self.count_spin.setFixedWidth(70)
        count_unit = QLabel(" 首")
        model_row.addWidget(model_lbl)
        model_row.addWidget(self.model_combo)
        model_row.addWidget(count_lbl)
        model_row.addWidget(self.count_spin)
        model_row.addWidget(count_unit)
        model_row.addStretch()
        cfg_lay.addLayout(model_row)

        # 保存目录
        dir_row = QHBoxLayout()
        dir_lbl = QLabel("保存目录：")
        dir_lbl.setFixedWidth(130)
        self.dir_edit = QLineEdit(os.path.expanduser("~/Desktop"))
        self.dir_edit.setFixedWidth(320)
        browse_btn = QPushButton("浏览...")
        browse_btn.setObjectName("browseBtn")
        browse_btn.clicked.connect(self._browse_dir)
        dir_row.addWidget(dir_lbl)
        dir_row.addWidget(self.dir_edit)
        dir_row.addWidget(browse_btn)
        dir_row.addStretch()
        cfg_lay.addLayout(dir_row)

        c_lay.addWidget(cfg_box)

        # 按钮区
        btn_row = QHBoxLayout()
        btn_row.setAlignment(Qt.AlignCenter)
        self.start_btn = QPushButton("▶   开始分析与推荐")
        self.start_btn.setObjectName("startBtn")
        self.start_btn.clicked.connect(self._start)
        self.stop_btn = QPushButton("■   停止")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop)
        btn_row.addWidget(self.start_btn)
        btn_row.addSpacing(16)
        btn_row.addWidget(self.stop_btn)
        c_lay.addLayout(btn_row)

        # 进度条
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        self.progress.setFixedHeight(8)
        c_lay.addWidget(self.progress)

        # 日志区
        log_box = QGroupBox("  运行日志")
        log_lay = QVBoxLayout(log_box)
        self.log_edit = QTextEdit()
        self.log_edit.setReadOnly(True)
        log_lay.addWidget(self.log_edit)
        c_lay.addWidget(log_box)

    # ── 辅助方法 ─────────────────────────────────────────────────────────────

    def _browse_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择保存目录")
        if d:
            self.dir_edit.setText(d)

    COLOR_MAP = {
        "ok":   "#4ec9b0",
        "warn": "#ce9178",
        "err":  "#f44747",
        "info": "#9cdcfe",
        "head": "#dcdcaa",
        "":     "#d4d4d4",
    }

    def _log(self, msg: str, level: str = ""):
        ts = datetime.now().strftime("%H:%M:%S")
        color = self.COLOR_MAP.get(level, "#d4d4d4")
        html = (
            f'<span style="color:#666;">[{ts}]</span> '
            f'<span style="color:{color};">{msg}</span><br>'
        )
        self.log_edit.moveCursor(QTextCursor.End)
        self.log_edit.insertHtml(html)
        self.log_edit.moveCursor(QTextCursor.End)

    def _set_running(self, running: bool):
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.progress.setVisible(running)

    # ── 任务控制 ─────────────────────────────────────────────────────────────

    def _start(self):
        uid_str  = self.uid_edit.text().strip()
        api_key  = self.apikey_edit.text().strip()
        model    = self.model_combo.currentText()
        save_dir = self.dir_edit.text().strip()
        target   = self.count_spin.value()

        if not uid_str or not uid_str.isdigit():
            QMessageBox.warning(self, "提示", "请输入有效的网易云用户 ID（纯数字）")
            return
        if not api_key:
            QMessageBox.warning(self, "提示", "请输入 OpenAI API Key")
            return
        if not os.path.isdir(save_dir):
            QMessageBox.warning(self, "提示", "保存目录不存在，请重新选择")
            return

        self._set_running(True)

        self._worker = Worker(int(uid_str), api_key, model, save_dir, target)
        self._thread = QThread()
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.log_signal.connect(self._log)
        self._worker.done_signal.connect(self._on_done)
        self._worker.error_signal.connect(self._on_error)
        self._worker.done_signal.connect(self._thread.quit)
        self._worker.error_signal.connect(self._thread.quit)
        self._thread.finished.connect(lambda: self._set_running(False))
        self._thread.start()

    def _stop(self):
        if self._worker:
            self._worker.stop()
        self._log("用户请求停止，将在当前步骤完成后退出...", "warn")

    def _on_done(self, md_path: str, txt_path: str):
        QMessageBox.information(
            self, "完成",
            f"推荐完成！\n\n"
            f"📄 报告：\n{md_path}\n\n"
            f"📋 导入文件：\n{txt_path}"
        )

    def _on_error(self, msg: str):
        self._log(f"❌ 发生错误：{msg}", "err")
        QMessageBox.critical(self, "错误", msg[:500])


# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei", 10))
    win = MainWindow()
    win.show()
    sys.exit(app.exec_())
