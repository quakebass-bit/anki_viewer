import http.server
import json
import mimetypes
import os
import re
import sqlite3
import tempfile
import urllib.parse
import zipfile

PORT = 8080
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DECKS_DIR = os.path.join(BASE_DIR, "decks")
os.makedirs(DECKS_DIR, exist_ok=True)

# Кэш распакованных колод в памяти: {deck_name: {"cards": [...], "media_map": {...}}}
DECK_CACHE = {}

SOUND_RE = re.compile(r"\[sound:([^\]]+)\]")


def extract_sound(text):
    m = SOUND_RE.search(text or "")
    return m.group(1) if m else ""


def strip_sound(text):
    return SOUND_RE.sub("", text or "").strip()


def load_deck(deck_name):
    if deck_name in DECK_CACHE:
        return DECK_CACHE[deck_name]

    apkg_path = os.path.join(DECKS_DIR, deck_name)
    if not os.path.isfile(apkg_path):
        return None

    cards = []
    media_map = {}

    with zipfile.ZipFile(apkg_path, "r") as zf:
        names = zf.namelist()
        if "media" in names:
            raw_media = json.loads(zf.read("media").decode("utf-8"))
            # Переворачиваем: реальное_имя -> имя_в_архиве ("0", "1"...)
            media_map = {v: k for k, v in raw_media.items()}

        db_name = "collection.anki21" if "collection.anki21" in names else "collection.anki2"
        with tempfile.NamedTemporaryFile(delete=False, suffix=".sqlite") as tmp:
            tmp.write(zf.read(db_name))
            tmp_path = tmp.name

    try:
        conn = sqlite3.connect(tmp_path)
        cur = conn.cursor()
        cur.execute("SELECT flds FROM notes")
        for (flds_raw,) in cur.fetchall():
            f = flds_raw.split("\x1f")
            # Под твою структуру из make.py (7 полей) с защитой от других колод
            if len(f) >= 7:
                cards.append({
                    "audio": extract_sound(f[0]),
                    "video": extract_sound(f[1]),
                    "target_en": strip_sound(f[2]),
                    "target_ru": strip_sound(f[3]),
                    "english": strip_sound(f[4]),
                    "translation": strip_sound(f[5]),
                    "note": strip_sound(f[6]),
                })
            else:
                cards.append({
                    "audio": extract_sound(f[0]) if len(f) > 0 else "",
                    "video": "",
                    "target_en": strip_sound(f[1]) if len(f) > 1 else "",
                    "target_ru": strip_sound(f[0]) if len(f) > 0 else "",
                    "english": "",
                    "translation": "",
                    "note": "",
                })
        conn.close()
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    data = {"cards": cards, "media_map": media_map}
    DECK_CACHE[deck_name] = data
    return data


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Anki Листалка</title>
<style>
  :root {
    --bg: #121212;
    --card: #1e1e1e;
    --border: #333;
    --text: #eaeaea;
    --muted: #999;
    --green: #2e7d32;
    --green-bg: #1b3b1e;
    --red: #c62828;
    --blue: #1565c0;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    padding: 14px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    display: flex;
    flex-direction: column;
    align-items: center;
    min-height: 100vh;
  }
  .container {
    width: 100%;
    max-width: 560px;
  }
  .topbar {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 12px;
  }
  select, button {
    background: var(--card);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 10px 14px;
    font-size: 15px;
    cursor: pointer;
  }
  select { flex: 1; min-width: 180px; }
  button:active { transform: scale(0.97); }
  .controls-row {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 14px;
    font-size: 14px;
    color: var(--muted);
  }
  .toggle-label {
    display: flex;
    align-items: center;
    gap: 6px;
    cursor: pointer;
    user-select: none;
    color: var(--text);
  }
  .toggle-label input { width: 18px; height: 18px; accent-color: #4caf50; }
  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 24px 18px;
    text-align: center;
    min-height: 260px;
    display: flex;
    flex-direction: column;
    justify-content: center;
    cursor: pointer;
  }
  .prompt-label { font-size: 13px; color: var(--muted); margin-bottom: 8px; }
  .target-ru { font-size: 24px; font-weight: bold; margin-bottom: 16px; }
  .target-en {
    display: inline-block;
    padding: 8px 16px;
    border-radius: 10px;
    background: var(--green-bg);
    color: #a5d6a7;
    font-size: 24px;
    font-weight: bold;
    margin-bottom: 8px;
  }
  .context-box {
    margin-top: 14px;
    padding: 12px;
    border-radius: 10px;
    background: rgba(255,255,255,0.05);
  }
  .english { font-size: 17px; font-weight: bold; }
  .translation { margin-top: 6px; font-size: 15px; color: #bbb; }
  .note { margin-top: 12px; font-size: 14px; color: var(--muted); font-style: italic; }
  .media-box { margin-top: 14px; }
  audio, video { width: 100%; border-radius: 10px; margin-top: 8px; outline: none; }
  video { max-height: 280px; background: #000; }
  .btn-play {
    background: var(--blue);
    border: none;
    color: #fff;
    padding: 10px 20px;
    font-size: 16px;
    border-radius: 10px;
    margin-top: 4px;
  }
  .actions {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
    margin-top: 14px;
  }
  .btn-show {
    grid-column: span 2;
    background: #333;
    border: none;
    padding: 14px;
    font-size: 17px;
    font-weight: bold;
  }
  .btn-no { background: var(--red); border: none; padding: 14px; font-size: 17px; font-weight: bold; }
  .btn-yes { background: var(--green); border: none; padding: 14px; font-size: 17px; font-weight: bold; }
  .hidden { display: none !important; }
  .done-box { padding: 30px 10px; }
  .done-box h2 { margin-top: 0; color: #81c784; }
</style>
</head>
<body>
<div class="container">
  <div class="topbar">
    <select id="deckSelect"></select>
    <button onclick="document.getElementById('fileInput').click()" title="Открыть .apkg с устройства">📂 Открыть</button>
    <input type="file" id="fileInput" accept=".apkg" class="hidden" onchange="uploadFile(this.files[0])">
    <button onclick="shuffleDeck()" title="Перемешать">🔀</button>
    <button onclick="resetDeck()" title="Начать заново">🔄</button>
  </div>

  <div class="controls-row">
    <span id="counter">Карточек: 0</span>
    <label class="toggle-label">
      <input type="checkbox" id="autoplayToggle">
      Автозвук
    </label>
  </div>

  <div id="cardBox" class="card" onclick="onCardClick(event)">
    <div id="emptyState">Положи файлы .apkg в папку <b>decks</b> и обнови страницу.</div>

    <div id="frontSide" class="hidden">
      <div class="prompt-label">Услышь в аудио:</div>
      <div id="frontTargetRu" class="target-ru"></div>
      <div class="media-box" onclick="event.stopPropagation()">
        <button class="btn-play" onclick="playAudio()">🔊 Проиграть звук</button>
      </div>
    </div>

    <div id="backSide" class="hidden">
      <div id="backTargetEn" class="target-en"></div>
      <div id="backTargetRu" style="font-size:18px; font-weight:bold; color:#ccc;"></div>
      <div class="context-box">
        <div id="backEnglish" class="english"></div>
        <div id="backTranslation" class="translation"></div>
      </div>
      <div id="backNote" class="note"></div>
      <div class="media-box" onclick="event.stopPropagation()">
        <button class="btn-play" onclick="playAudio()">🔊 Аудио ещё раз</button>
        <video id="videoPlayer" controls playsinline preload="metadata" class="hidden"></video>
      </div>
    </div>

    <div id="doneState" class="done-box hidden">
      <h2>Колода пройдена! 🎉</h2>
      <p style="color:#aaa;">Все карточки угаданы.</p>
      <button class="btn-play" onclick="resetDeck(); event.stopPropagation();">Пройти заново</button>
    </div>
  </div>

  <div id="actionsShow" class="actions hidden">
    <button class="btn-show" onclick="showAnswer()">Показать ответ (Пробел)</button>
  </div>

  <div id="actionsRate" class="actions hidden">
    <button class="btn-no" onclick="answer(false)">❌ Не угадал (←)</button>
    <button class="btn-yes" onclick="answer(true)">✅ Угадал (→)</button>
  </div>
</div>

<audio id="audioPlayer"></audio>

<script>
let currentDeck = "";
let allCards = [];
let queue = [];
let isFlipped = false;

const deckSelect = document.getElementById("deckSelect");
const autoplayToggle = document.getElementById("autoplayToggle");
const audioPlayer = document.getElementById("audioPlayer");
const videoPlayer = document.getElementById("videoPlayer");

autoplayToggle.checked = localStorage.getItem("anki_autoplay") !== "false";
autoplayToggle.addEventListener("change", () => {
  localStorage.setItem("anki_autoplay", autoplayToggle.checked);
});

async function init(selectName = "") {
  const res = await fetch("/api/decks");
  const decks = await res.json();
  deckSelect.innerHTML = "";
  if (!decks.length) {
    document.getElementById("emptyState").classList.remove("hidden");
    return;
  }
  decks.forEach(d => {
    const opt = document.createElement("option");
    opt.value = d;
    opt.textContent = d.replace(/\.apkg$/i, "");
    deckSelect.appendChild(opt);
  });
  deckSelect.onchange = () => loadDeck(deckSelect.value);
  const target = (selectName && decks.includes(selectName)) ? selectName : decks[0];
  deckSelect.value = target;
  loadDeck(target);
}

async function loadDeck(name) {
  currentDeck = name;
  const res = await fetch("/api/deck/" + encodeURIComponent(name));
  allCards = await res.json();
  resetDeck();
}

function resetDeck() {
  queue = [...allCards];
  renderCard();
}

function shuffleDeck() {
  for (let i = queue.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [queue[i], queue[j]] = [queue[j], queue[i]];
  }
  renderCard();
}

function stopMedia() {
  audioPlayer.pause();
  audioPlayer.currentTime = 0;
  videoPlayer.pause();
  videoPlayer.currentTime = 0;
}

function mediaUrl(filename) {
  return "/media/" + encodeURIComponent(currentDeck) + "/" + encodeURIComponent(filename);
}

function playAudio() {
  if (!queue.length || !queue[0].audio) return;
  audioPlayer.currentTime = 0;
  audioPlayer.play().catch(() => {});
}

function renderCard() {
  stopMedia();
  isFlipped = false;

  document.getElementById("emptyState").classList.add("hidden");
  document.getElementById("frontSide").classList.add("hidden");
  document.getElementById("backSide").classList.add("hidden");
  document.getElementById("doneState").classList.add("hidden");
  document.getElementById("actionsShow").classList.add("hidden");
  document.getElementById("actionsRate").classList.add("hidden");

  document.getElementById("counter").textContent = `Осталось: ${queue.length} / ${allCards.length}`;

  if (!queue.length) {
    if (allCards.length) document.getElementById("doneState").classList.remove("hidden");
    return;
  }

  const card = queue[0];
  document.getElementById("frontTargetRu").textContent = card.target_ru;
  document.getElementById("frontSide").classList.remove("hidden");
  document.getElementById("actionsShow").classList.remove("hidden");

  if (card.audio) {
    audioPlayer.src = mediaUrl(card.audio);
    if (autoplayToggle.checked) {
      audioPlayer.play().catch(() => {});
    }
  } else {
    audioPlayer.removeAttribute("src");
  }
}

function showAnswer() {
  if (!queue.length || isFlipped) return;
  isFlipped = true;
  const card = queue[0];

  document.getElementById("frontSide").classList.add("hidden");
  document.getElementById("backSide").classList.remove("hidden");
  document.getElementById("actionsShow").classList.add("hidden");
  document.getElementById("actionsRate").classList.remove("hidden");

  document.getElementById("backTargetEn").textContent = card.target_en;
  document.getElementById("backTargetRu").textContent = card.target_ru;
  document.getElementById("backEnglish").textContent = card.english;
  document.getElementById("backTranslation").textContent = card.translation;
  document.getElementById("backNote").textContent = card.note;

  if (card.video) {
    videoPlayer.src = mediaUrl(card.video);
    videoPlayer.classList.remove("hidden");
  } else {
    videoPlayer.removeAttribute("src");
    videoPlayer.classList.add("hidden");
  }
}

function onCardClick(e) {
  if (e.target.closest("button, video, audio")) return;
  if (!isFlipped && queue.length) showAnswer();
}

function answer(guessed) {
  if (!queue.length) return;
  const card = queue.shift();
  if (!guessed) {
    queue.push(card); // Не угадал — уходит в конец стопки
  }
  renderCard();
}

document.addEventListener("keydown", (e) => {
  if (e.target.tagName === "SELECT") return;
  if (e.code === "Space") {
    e.preventDefault();
    if (!isFlipped) showAnswer();
    else playAudio();
  } else if (e.code === "ArrowRight" && isFlipped) {
    answer(true);
  } else if (e.code === "ArrowLeft" && isFlipped) {
    answer(false);
  } else if (e.code === "KeyR") {
    playAudio();
  }
});

async function uploadFile(file) {
  if (!file) return;
  if (!file.name.toLowerCase().endsWith(".apkg")) {
    alert("Выбери файл с расширением .apkg");
    return;
  }
  const counter = document.getElementById("counter");
  counter.textContent = "Загрузка...";
  try {
    const res = await fetch("/api/upload/" + encodeURIComponent(file.name), {
      method: "POST",
      body: file
    });
    if (!res.ok) throw new Error("Ошибка загрузки");
    const data = await res.json();
    await init(data.name);
  } catch (err) {
    alert("Не удалось загрузить файл: " + err.message);
    counter.textContent = "Ошибка";
  }
  document.getElementById("fileInput").value = "";
}

window.addEventListener("dragover", (e) => {
  e.preventDefault();
  document.getElementById("cardBox").style.borderColor = "#4caf50";
});
window.addEventListener("dragleave", (e) => {
  if (e.target === document.documentElement || e.target === document.body) {
    document.getElementById("cardBox").style.borderColor = "";
  }
});
window.addEventListener("drop", (e) => {
  e.preventDefault();
  document.getElementById("cardBox").style.borderColor = "";
  if (e.dataTransfer.files.length) {
    uploadFile(e.dataTransfer.files[0]);
  }
});

init();
</script>
</body>
</html>
"""


class AnkiHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # Не засоряем консоль

    def send_json(self, data, status=200):
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/":
            raw = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/decks":
            decks = sorted(f for f in os.listdir(DECKS_DIR) if f.lower().endswith(".apkg"))
            self.send_json(decks)
            return

        if path.startswith("/api/deck/"):
            deck_name = urllib.parse.unquote(path[len("/api/deck/"):])
            data = load_deck(deck_name)
            if not data:
                self.send_error(404, "Deck not found")
                return
            self.send_json(data["cards"])
            return

        if path.startswith("/media/"):
            parts = path[len("/media/"):].split("/", 1)
            if len(parts) != 2:
                self.send_error(400)
                return
            deck_name = urllib.parse.unquote(parts[0])
            filename = urllib.parse.unquote(parts[1])
            data = load_deck(deck_name)
            if not data or filename not in data["media_map"]:
                self.send_error(404, "Media not found")
                return

            zip_entry = data["media_map"][filename]
            apkg_path = os.path.join(DECKS_DIR, deck_name)
            with zipfile.ZipFile(apkg_path, "r") as zf:
                file_bytes = zf.read(zip_entry)

            ctype, _ = mimetypes.guess_type(filename)
            if not ctype:
                ctype = "application/octet-stream"

            total = len(file_bytes)
            range_header = self.headers.get("Range")
            if range_header and range_header.startswith("bytes="):
                r = range_header.replace("bytes=", "").split("-")
                start = int(r[0]) if r[0] else 0
                end = int(r[1]) if len(r) > 1 and r[1] else total - 1
                end = min(end, total - 1)
                chunk = file_bytes[start : end + 1]
                self.send_response(206)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
            else:
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(total))
                self.end_headers()
                self.wfile.write(file_bytes)
            return

        self.send_error(404)


    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/upload/"):
            filename = os.path.basename(urllib.parse.unquote(path[len("/api/upload/"):]))
            if not filename.lower().endswith(".apkg"):
                self.send_error(400, "Only .apkg allowed")
                return

            length = int(self.headers.get("Content-Length", 0))
            save_path = os.path.join(DECKS_DIR, filename)
            remaining = length
            with open(save_path, "wb") as f:
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)

            DECK_CACHE.pop(filename, None)
            self.send_json({"ok": True, "name": filename})
            return

        self.send_error(404)


if __name__ == "__main__":
    server = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), AnkiHandler)
    print(f"Anki Листалка запущена: http://127.0.0.1:{PORT}")
    print(f"Папка для .apkg: {DECKS_DIR}")
    print("Для остановки нажми Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.")