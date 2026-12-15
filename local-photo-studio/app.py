# -*- coding: utf-8 -*-
"""로컬 포토 스튜디오 — 백엔드

Windows 노트북에서 단독으로 돌면서, 데스크톱 PC의 WebUI Forge
(`.env` 의 FORGE_API_URL, 예: http://192.168.45.47:7860)로 사진을 만든다.

- 프롬프트 칩 카탈로그 / 프리셋 / 갤러리 / 참조 이미지를 보관한다(원래 미니앱과 같은 DB).
- 이미지는 DB에 넣지 않고 데이터 폴더의 파일로 두고 `api/image/<name>`으로 내보낸다.
- `POST /api/generate` 는 갤러리에 `generating` 줄을 먼저 만들고 바로 돌려준 뒤,
  대기열 워커(기본 1개, GENERATION_WORKERS)에서 번역 → Forge txt2img → 결과 저장 → `done`(또는 `error`) 로 마무리한다.
  화면은 갤러리를 3초마다 훑어(poll) 상태가 바뀌면 카드를 다시 그린다.

로컬 실행이라 예전 미니앱의 150KB 응답 상한은 필요 없어 10MB로 풀었고,
생성 결과(PNG)와 참조 사진 원본을 화질 그대로 보관한다.
"""

import base64
import io
import json
import os
import queue
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request, Response, send_file

import forge_client
import translator
from forge_client import ForgeError
from translator import TranslateError

BASE = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.join(BASE, "assets")
KST = timezone(timedelta(hours=9))
MAX_IMAGE_BYTES = 10_000_000       # api/image 가 그대로 내보내는 상한(로컬이라 넉넉히)
MAX_UPLOAD_BYTES = 25_000_000      # 입력 원본 상한(그 이상은 받지 않음)
IMG_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}\.(jpg|jpeg|png|webp)$")
GALLERY_PAGE = 40

# 갤러리 상단 상태 필터 5종. 이름과 DB 조건을 **한 곳**에 두어 화면(칩)·확인창·일괄 삭제가
# 같은 기준을 쓰게 합니다. '대기중'은 아직 워커가 시작하지 않은 pending 과 만드는 중인 generating 을 함께 봅니다.
GALLERY_FILTERS = {
    "all": {"label": "전체", "where": "", "params": ()},
    "fav": {"label": "즐겨찾기", "where": "favorite=1", "params": ()},
    "pending": {"label": "대기중", "where": "status IN ('pending','generating')", "params": ()},
    "error": {"label": "실패", "where": "status='error'", "params": ()},
    "blocked": {"label": "차단", "where": "status='blocked'", "params": ()},
}
GALLERY_FILTER_ORDER = ("all", "fav", "pending", "error", "blocked")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024     # 25MB 원본의 base64 여유


# ---------------------------------------------------------------- .env

def load_dotenv(path=None):
    """.env 를 읽어 환경변수로 올린다(python-dotenv 없이). 이미 있는 환경변수가 우선."""
    path = path or os.path.join(BASE, ".env")
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_dotenv()


# ---------------------------------------------------------------- 데이터 폴더

def _pick_data_dir():
    """DATA_DIR 환경변수 → 앱 폴더/data → 현재 작업 디렉터리 순으로 쓰기 가능한 곳을 고른다."""
    cands = []
    env = os.environ.get("DATA_DIR")
    if env:
        cands.append(env)
    cands.append(os.path.join(BASE, "data"))
    cands.append(os.getcwd())
    for c in cands:
        try:
            os.makedirs(c, exist_ok=True)
            probe = os.path.join(c, ".probe-%s" % uuid.uuid4().hex[:8])
            with open(probe, "w") as f:
                f.write("ok")
            os.remove(probe)
            return c
        except OSError:
            continue
    return BASE


DATA_DIR = _pick_data_dir()
FILES_DIR = os.path.join(DATA_DIR, "files")
DB_PATH = os.path.join(DATA_DIR, "studio.db")

try:
    os.makedirs(FILES_DIR, exist_ok=True)
except OSError:
    pass


def now_iso():
    return datetime.now(KST).strftime("%Y-%m-%dT%H:%M:%S+09:00")


# ---------------------------------------------------------------- 기본 카탈로그

# 칩 그룹의 순서는 곧 프롬프트 문장의 순서입니다. 이미지 모델(특히 앞단 단어 가중치)은
# 문장 앞쪽 단어를 더 강하게 반영하므로, 구도(샷) → 인물 → 포즈 → 의상 → 배경 → 표정/분위기
# → 시간/조명 → 질감/스타일 순으로 둡니다. (CATALOG_ORDER 와 같은 순서)
# 2026-12-16 통합본: 10개 그룹 · 그룹별 개수 합계 154개 (구도 12 / 인물 10 / 포즈 16 / 의상 22 /
# 색상 16 / 소재 14 / 배경 21 / 표정 15 / 조명 14 / 질감 14). 홈서버에서 직접 추가해 쓰던 칩까지
# 모두 기본값에 넣어 두어, 카탈로그를 초기화해도 쓰던 항목이 사라지지 않게 했습니다.
DEFAULT_CATALOG = [
    {"key": "shot", "label": "구도 · 샷", "hint": "프레임", "chips": [
        "클로즈업", "상반신(바스트)", "허리 위(웨이스트)", "무릎 위(니 샷)",
        "눈높이 전신", "4컷 콜라주", "밑에서 보는 전신 사진", "하이앵글(위에서)",
        "측면(프로필)", "어깨 너머(오버숄더)", "전신 뒤태", "거울 셀카 구도"]},
    {"key": "subject", "label": "대상 인물", "hint": "누구를", "chips": [
        {"text": "김비서 (기본)", "desc": "긴 흑갈색 웨이브 머리의 20대 중반 한국인 여성, 맑고 생기 있는 눈매와 자연스러운 매력"},
        {"text": "청순 단발", "desc": "어깨선 단발머리에 투명한 피부, 순수하고 부드러운 인상의 20대 초반 한국인 여성"},
        {"text": "커리어우먼", "desc": "세련된 로우번 또는 슬릭 생머리, 또렷한 이목구비와 도회적 아우라의 20대 후반 한국인 여성"},
        {"text": "발랄한 캐주얼 걸", "desc": "자연스러운 레이어드 헤어와 상큼한 눈웃음, 건강하고 활기찬 분위기의 20대 한국인 대학생 여성"},
        {"text": "서구적 느낌 여성", "desc": "입체적인 이목구비와 날렵한 인상, 도시적이고 세련된 분위기, 볼륨감있는 몸매와 맑고 밝은 피부를 가진 20대 한국인 여성"},
        {"text": "단아한 동양미", "desc": "차분한 긴 생머리와 고운 턱선, 단아하고 우아한 고전적 동양미를 지닌 한국 여성"},
        {"text": "k-pop 여자 아이돌", "desc": "20대 한국인 여자 아이돌, 자연스러운 스트레이트 헤어, 눈웃음, 귀엽고 건강하며 살짝 섹시한 분위기"},
        {"text": "스포티·피트니스 모델", "desc": "탄탄하게 다져진 몸매와 건강한 피부, 높게 묶은 포니테일, 운동으로 다진 자신감이 느껴지는 20대 중반 한국인 여성"},
        {"text": "고혹적 팜므파탈", "desc": "짙게 뜬 눈매와 붉은 입술, 잘록한 허리와 볼륨감 있는 실루엣, 치명적이고 관능적인 분위기의 20대 후반 한국인 여성"},
        {"text": "청순 글래머", "desc": "맑고 청순한 얼굴에 풍만한 볼륨감을 함께 지닌, 수수한 듯 은근한 매력의 20대 초중반 한국인 여성"}]},
    {"key": "pose", "label": "포즈 · 동작", "hint": "어떻게", "chips": [
        "자연스러운 정면", "살짝 돌린 시선", "뒤돌아보기", "앉아서 기대기",
        "걷는 스냅", "턱 괴고 웃기", "선베드 휴식", "기지개·스트레칭",
        "벽에 기대기", "침대에 눕기·엎드리기", "무릎 꿇고 앉기", "머리카락 쓸어넘기기",
        "다리 꼬고 앉기", "난간에 기대기", "물가 걸터앉기", "주머니에 손 넣기"]},
    {"key": "style", "label": "의상 스타일", "hint": "무엇을 입고", "chips": [
        "모닝 셔츠", "홈웨어·니트", "시스루 블라우스", "애슬레저·레깅스",
        "캐주얼 데일리", "오피스·블레이저", "원피스·드레스", "비치웨어",
        "흰색 비키니", "비키니", "누드", "수영복",
        "레쉬가드", "타이즈", "슬립·란제리", "크롭탑·숏팬츠",
        "오프숄더 니트", "미니스커트·블라우스", "트렌치코트", "가죽 자켓·스키니",
        "실내 가운·로브", "테니스 스커트"]},
    {"key": "color", "label": "의상 색상", "hint": "어떤 색", "chips": [
        "화이트", "블랙", "크림·베이지", "스카이블루",
        "핑크·파스텔", "버건디·레드", "네이비·데님", "올리브·카키",
        "크림슨", "보라색", "에메랄드·민트", "라벤더",
        "골드·샴페인", "실버·그레이", "코랄·오렌지", "체크·패턴"]},
    {"key": "material", "label": "소재 · 느낌", "hint": "촉감", "chips": [
        "하늘거리는 시스루", "포근한 니트", "바디 핏", "루즈·오버핏",
        "실크·새틴", "깊이 파인 라인", "얇은 반투명", "타이트한 가죽",
        "레이스·자수", "데님·코튼", "벨벳·스웨이드", "젖은 느낌(웻룩)",
        "광택감(레더·라텍스)", "트임·슬릿 디테일"]},
    {"key": "bg", "label": "배경 · 장소", "hint": "어디서", "chips": [
        "집·침실", "거실 소파", "카페 창가", "호텔 테라스",
        "해변·리조트", "야외 수영장", "도심 거리", "단색 스튜디오",
        "공원", "오솔길", "강변", "놀이공원",
        "호텔 스위트룸", "욕실·욕조", "노천탕·온천", "루프탑 바·라운지",
        "비 오는 창가", "서재·도서관", "요가·필라테스 스튜디오", "벚꽃길·정원",
        "네온사인 골목"]},
    {"key": "mood", "label": "표정 · 분위기", "hint": "표정", "chips": [
        "밝고 생기 있는 미소", "시크한 무드", "장난기 있는 미소", "나른·몽환적",
        "청순·자연스러움", "당당·섹시함", "차분한 집중", "행복한 표정",
        "호기심 많은 표정", "매혹적·유혹하는 시선", "수줍은 미소", "도발적·자신감",
        "편안한 휴식", "윙크", "아련한 눈빛"]},
    {"key": "light", "label": "조명 · 시간대", "hint": "빛", "chips": [
        "이른 새벽(블루아워)", "아침 자연광", "밝은 대낮", "오후 햇살",
        "노을(골든아워)", "흐린날 부드러운 자연광", "밤·야경", "실내 무드등",
        "소프트 스튜디오", "역광(림라이트)", "창문 빛·블라인드 그림자", "네온·컬러 조명",
        "촛불·벽난로 온기", "스포트라이트"]},
    {"key": "texture", "label": "질감 · 디테일", "hint": "마감", "chips": [
        "실사 스냅(필름)", "고화질 화보", "자연스러운 피부", "배경 흐림(아웃포커싱)",
        "하늘거리는 소재 강조", "자연스러운 고개 각도", "선명한 색감", "촉촉한 피부·물방울",
        "바람에 날리는 머리카락", "캔디드 스냅", "35mm 렌즈 감성", "웜톤 색감",
        "쿨톤 색감", "또렷한 눈빛(캐치라이트)"]},
]

PRESET_CATEGORIES = ["데일리 룩", "실내·홈", "휴양·수영장", "화보·무드", "내 프리셋"]

# 화면 칩 그룹과 프롬프트의 정렬 기준. 목록에 없는 그룹(사용자가 만든 것)은 뒤에 원래 순서대로 붙습니다.
CATALOG_ORDER = ["shot", "subject", "pose", "style", "color", "material",
                 "bg", "mood", "light", "texture"]

BUILTIN_REFS = [
    {"id": "none", "label": "참조 없음", "sub": "텍스트 전용", "url": None,
     "file": None, "builtin": True},
    {"id": "portrait", "label": "기준 초상화", "sub": "shakim_portrait_v3.png",
     "url": "assets/ref-portrait.jpg", "file": "shakim_portrait_v3.png", "builtin": True},
    {"id": "look-home-01", "label": "소파 스냅", "sub": "biseo_daily_home_1.png",
     "url": "assets/look-home-01.jpg", "file": "biseo_daily_home_1.png", "builtin": True},
    {"id": "look-morning-02", "label": "모닝 룩", "sub": "biseo_daily_morning_3.png",
     "url": "assets/look-morning-02.jpg", "file": "biseo_daily_morning_3.png", "builtin": True},
    {"id": "look-sheer-03", "label": "시스루 룩", "sub": "biseo_daily_seethrough_5.png",
     "url": "assets/look-sheer-03.jpg", "file": "biseo_daily_seethrough_5.png", "builtin": True},
    {"id": "look-pool-04", "label": "수영장", "sub": "biseo_pool_sit_2026-11-26.png",
     "url": "assets/look-pool-04.jpg", "file": "biseo_pool_sit_2026-11-26.png", "builtin": True},
    {"id": "look-beach-05", "label": "해변 전신", "sub": "biseo_beach_fullbody_1_2026-12-11.png",
     "url": "assets/look-beach-05.jpg", "file": "biseo_beach_fullbody_1_2026-12-11.png", "builtin": True},
]


def _catalog_from_defaults():
    out = []
    for gi, g in enumerate(DEFAULT_CATALOG):
        chips = []
        for i, item in enumerate(g["chips"]):
            cid = "%s-%02d" % (g["key"], i + 1)
            if isinstance(item, dict):
                chip = {"id": cid, "text": item["text"]}
                if item.get("desc"):
                    chip["desc"] = item["desc"]
                chips.append(chip)
            else:
                chips.append({"id": cid, "text": item})
        out.append({
            "key": g["key"], "label": g["label"], "hint": g["hint"], "order": gi,
            "chips": chips,
        })
    return out


DEFAULT_CATALOG_IDS = _catalog_from_defaults()


def _ids(catalog, key, texts):
    g = next((x for x in catalog if x["key"] == key), None)
    if not g:
        return []
    out = []
    for t in texts:
        hit = next((c["id"] for c in g["chips"] if c["text"] == t), None)
        if hit:
            out.append(hit)
    return out


def _ordered_groups(cat):
    """칩 그룹을 CATALOG_ORDER 순서로 정리한 새 리스트를 돌려줍니다(모르는 그룹은 뒤에)."""
    rank = {key: i for i, key in enumerate(CATALOG_ORDER)}
    tail = len(rank)
    indexed = list(enumerate(cat or []))
    indexed.sort(key=lambda pair: (rank.get((pair[1] or {}).get("key"), tail), pair[0]))
    out = []
    for new_order, (_orig, group) in enumerate(indexed):
        g = dict(group or {})
        g["order"] = new_order
        out.append(g)
    return out


def _same_group_order(a, b):
    return [g.get("key") for g in (a or [])] == [g.get("key") for g in (b or [])]


def assemble(options, catalog):
    """선택된 칩으로 최종 프롬프트 문장을 만든다(페이지의 buildPrompt와 같은 규칙).

    순서는 구도(샷) → 인물 묘사 → 포즈 → 의상 → 배경 → 표정/분위기 → 조명 → 질감/마감.
    인물 칩은 제목(text)이 아니라 상세 묘사(desc)를 넣습니다.
    끝에는 아무 문장도 덧붙이지 않습니다 — 칩 조합 그대로가 프롬프트입니다.
    """
    def texts(key):
        ids = options.get(key) or []
        g = next((x for x in catalog if x["key"] == key), None)
        if not g:
            return []
        wanted = set(ids)
        return [c["text"] for c in g["chips"] if c["id"] in wanted]

    def subject_text():
        ids = options.get("subject") or []
        g = next((x for x in catalog if x["key"] == "subject"), None)
        if not g:
            return ""
        wanted = set(ids)
        picked = [c for c in g["chips"] if c["id"] in wanted]
        if not picked:
            return ""
        # 칩 제목('김비서 (기본)' 같은 라벨)은 프롬프트에 의미가 없으므로 묘사(desc)만 씁니다.
        parts = [(c.get("desc") or "").strip() or c["text"] for c in picked]
        return " · ".join(parts)

    t = {k: " · ".join(texts(k)) for k in
         ("shot", "pose", "style", "color", "material", "bg", "mood", "light", "texture")}
    subj = subject_text()
    bits = []
    if t["shot"]:
        bits.append("구도는 %s." % t["shot"])
    bits.append("인물은 %s." % subj if subj else "김비서 화보.")
    if t["pose"]:
        bits.append("포즈는 %s." % t["pose"])
    outfit = [x for x in [t["style"], (t["color"] + " 컬러") if t["color"] else "",
                          (t["material"] + " 소재") if t["material"] else ""] if x]
    if outfit:
        bits.append("의상은 %s." % " · ".join(outfit))
    if t["bg"]:
        bits.append("배경은 %s." % t["bg"])
    if t["mood"]:
        bits.append("표정과 분위기는 %s." % t["mood"])
    if t["light"]:
        bits.append("조명은 %s." % t["light"])
    if t["texture"]:
        bits.append("질감과 마감은 %s." % t["texture"])
    return " ".join(bits)


# ---------------------------------------------------------------- DB

def db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:
        pass
    return conn


def init_db():
    conn = db()
    try:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS presets (
            id TEXT PRIMARY KEY, name TEXT, category TEXT, options TEXT,
            prompt TEXT, ref TEXT, sort INTEGER DEFAULT 0, saved INTEGER DEFAULT 1,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS gallery (
            id TEXT PRIMARY KEY, client_id TEXT, title TEXT, memo TEXT,
            status TEXT, favorite INTEGER DEFAULT 0, image TEXT, ref TEXT,
            options TEXT, prompt TEXT, english_prompt TEXT, mode TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS refs (
            id TEXT PRIMARY KEY, label TEXT, file TEXT,
            created_at TEXT);
        """)
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(gallery)").fetchall()]
        if "english_prompt" not in cols:
            conn.execute("ALTER TABLE gallery ADD COLUMN english_prompt TEXT")
        if "mode" not in cols:
            # mode: 't2i'(글로 새로 그리기) / 'i2i'(밑그림 변형). 갤러리 카드의 T2I·I2I 배지가 이 값을 씁니다.
            conn.execute("ALTER TABLE gallery ADD COLUMN mode TEXT")
            # 예전 줄은 제목·메모가 'img2img' 로 시작하는지로 생성 방식을 알아냅니다
            # (img2img 로 만든 카드는 제목이 'img2img · …', 메모가 'img2img (강도 …)' 였습니다).
            conn.execute(
                "UPDATE gallery SET mode=CASE WHEN lower(trim(coalesce(memo, ''))) LIKE 'img2img%' "
                "OR lower(trim(coalesce(title, ''))) LIKE 'img2img%' THEN 'i2i' ELSE 't2i' END "
                "WHERE mode IS NULL")
        pcols = [r["name"] for r in conn.execute("PRAGMA table_info(presets)").fetchall()]
        if "saved" not in pcols:
            # saved=1: 사용자가 '프리셋으로 저장'을 눌러 만든 프리셋, saved=0: 첫 실행에 넣어 둔 예시
            # 기존 DB는 모두 사용자가 보던 것이므로 1로 두고, 손대지 않은 예시만 바로 0으로 내립니다.
            conn.execute("ALTER TABLE presets ADD COLUMN saved INTEGER DEFAULT 1")
            conn.execute("UPDATE presets SET saved=1 WHERE saved IS NULL")
        conn.commit()
        utc_rows = conn.execute("SELECT id, created_at FROM gallery WHERE created_at LIKE '%Z'").fetchall()
        for ur in utc_rows:
            try:
                s = ur["created_at"].replace("Z", "+00:00")
                dt = datetime.fromisoformat(s).astimezone(KST)
                conn.execute("UPDATE gallery SET created_at=? WHERE id=?", (dt.isoformat(timespec="seconds"), ur["id"]))
            except Exception:
                pass
        conn.commit()
    finally:
        conn.close()


def jget(conn, key, default=None):
    row = conn.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["v"])
    except (TypeError, ValueError):
        return default


def jset(conn, key, value):
    conn.execute("INSERT INTO meta(k, v) VALUES(?, ?) "
                 "ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                 (key, json.dumps(value, ensure_ascii=False)))


def jloads(raw, default=None):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def catalog(conn):
    cat = jget(conn, "catalog")
    if not cat:
        cat = DEFAULT_CATALOG_IDS
        jset(conn, "catalog", cat)
        conn.commit()
    elif not any(g.get("key") == "subject" for g in cat):
        subj_group = next((g for g in DEFAULT_CATALOG_IDS if g["key"] == "subject"), None)
        if subj_group:
            cat = [subj_group] + cat
            jset(conn, "catalog", cat)
            conn.commit()
    else:
        # 기존 subject 그룹에 desc가 빠진 경우 기본 카탈로그로 보강
        sg = next((g for g in cat if g.get("key") == "subject"), None)
        def_sg = next((g for g in DEFAULT_CATALOG_IDS if g["key"] == "subject"), None)
        if sg and def_sg and any(not c.get("desc") for c in sg.get("chips", [])):
            # 기본 칩들만 교체/보강하고 사용자가 추가한 커스텀 칩은 유지
            custom = [c for c in sg["chips"] if not any(dc["id"] == c["id"] for dc in def_sg["chips"])]
            merged = def_sg["chips"] + custom
            # 순서는 기본 칩 → 사용자 칩. desc 가 비어 있던 기본 칩이 여기서 채워집니다.
            if merged != sg["chips"]:
                sg["chips"] = merged
                jset(conn, "catalog", cat)
                conn.commit()

    # 예전 DB는 칩 그룹 순서가 프롬프트에 불리한 순서(subject → bg → style …)로 저장되어 있습니다.
    # 읽어 올 때 CATALOG_ORDER 순서로 정리해 두고, 바뀌었을 때만 저장합니다.
    ordered = _ordered_groups(cat)
    if not _same_group_order(cat, ordered) or any(
            (a or {}).get("order") != (b or {}).get("order") for a, b in zip(cat, ordered)):
        cat = ordered
        jset(conn, "catalog", cat)
        conn.commit()
    return cat


# ---------------------------------------------------------------- 이미지

def shrink_jpeg(raw):
    """받은 이미지를 150KB 이하 JPEG로 만든다. Pillow가 없으면 원본 크기만 확인."""
    try:
        from PIL import Image
    except Exception:
        return raw if len(raw) <= MAX_IMAGE_BYTES else None
    try:
        im = Image.open(io.BytesIO(raw))
        im = im.convert("RGB")
    except Exception:
        return raw if len(raw) <= MAX_IMAGE_BYTES else None
    for width, q in ((760, 82), (720, 78), (660, 74), (600, 70), (520, 64), (440, 58)):
        work = im.copy()
        if work.width > width:
            work.thumbnail((width, 4000), Image.LANCZOS)
        buf = io.BytesIO()
        work.save(buf, "JPEG", quality=q, optimize=True, progressive=True)
        if buf.tell() <= MAX_IMAGE_BYTES:
            return buf.getvalue()
    buf = io.BytesIO()
    work.save(buf, "JPEG", quality=45, optimize=True, progressive=True)
    return buf.getvalue() if buf.tell() <= MAX_IMAGE_BYTES else None


def decode_data_url(data_url):
    if not data_url or not isinstance(data_url, str):
        return None
    s = data_url.strip()
    if s.startswith("data:"):
        comma = s.find(",")
        if comma < 0:
            return None
        head = s[:comma]
        if "base64" not in head:
            return None
        s = s[comma + 1:]
    try:
        raw = base64.b64decode(s, validate=False)
    except Exception:
        return None
    if len(raw) > MAX_UPLOAD_BYTES:
        return None
    return raw


def _image_ext(raw):
    """파일 앞부분을 보고 확장자를 고른다(알 수 없으면 None)."""
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if raw[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    return None


def _mimetype(raw):
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".webp": "image/webp",
    }.get(_image_ext(raw), "application/octet-stream")


def store_image(raw, prefix="img"):
    """이미지를 데이터 폴더에 보관하고 파일명을 돌려준다.

    업로드한 참조 사진은 ReActor 에 얼굴 원본으로 그대로 들어가므로 화질을 깎지 않습니다.
    (예전 미니앱은 한 번의 응답 192KB 제한 때문에 항상 150KB JPEG 로 줄였지만,
     로컬 실행에서는 그럴 이유가 없습니다.)
    알 수 없는 형식이거나 너무 크면 Pillow 로 JPEG 변환을 시도합니다.
    """
    if not raw:
        return None
    ext = _image_ext(raw)
    data = raw
    if ext is None or len(raw) > MAX_UPLOAD_BYTES:
        data = shrink_jpeg(raw)
        ext = ".jpg"
        if not data:
            return None
    name = "%s_%s%s" % (prefix, uuid.uuid4().hex[:10], ext)
    path = os.path.join(FILES_DIR, name)
    try:
        with open(path, "wb") as f:
            f.write(data)
    except OSError:
        return None
    return name


def delete_image_file(image):
    if not image or not isinstance(image, str):
        return
    if image.startswith("api/image/"):
        name = image.split("/")[-1]
        if IMG_NAME_RE.match(name):
            try:
                os.remove(os.path.join(FILES_DIR, name))
            except OSError:
                pass


# ---------------------------------------------------------------- 직렬화

def refs_list(conn):
    hidden = set(jget(conn, "hidden_builtin_refs", []) or [])
    labels = jget(conn, "custom_ref_labels", {}) or {}
    out = []
    for r in BUILTIN_REFS:
        if r["id"] in hidden:
            continue
        item = dict(r)
        if r["id"] in labels:
            item["label"] = labels[r["id"]]
        out.append(item)
    rows = conn.execute("SELECT * FROM refs ORDER BY created_at").fetchall()
    for r in rows:
        out.append({
            "id": r["id"], "label": r["label"], "sub": r["file"],
            "url": "api/image/%s" % r["file"], "file": r["file"],
            "builtin": False, "created_at": r["created_at"],
        })
    return out


def gallery_mode(row):
    """갤러리 줄의 생성 방식: 'i2i'(밑그림 변형) 또는 't2i'(글로 새로 그리기).

    mode 칼럼이 생기기 전에 저장된 줄은 제목·메모가 'img2img' 로 시작하는지로 판별합니다.
    """
    keys = row.keys()
    mode = (row["mode"] or "").strip().lower() if "mode" in keys else ""
    if mode in ("i2i", "t2i"):
        return mode
    memo = (row["memo"] or "").strip().lower()
    title = (row["title"] or "").strip().lower()
    if memo.startswith("img2img") or title.startswith("img2img"):
        return "i2i"
    return "t2i"


def gallery_json(row):
    return {
        "id": row["id"],
        "title": row["title"] or "",
        "mode": gallery_mode(row),
        "memo": row["memo"] or "",
        "status": row["status"] or "done",
        "favorite": bool(row["favorite"]),
        "image": row["image"],
        "ref": jloads(row["ref"]),
        "options": jloads(row["options"], {}) or {},
        "prompt": row["prompt"] or "",
        "english_prompt": row["english_prompt"] or "" if "english_prompt" in row.keys() else "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def gallery_filter_sql(key):
    """필터 이름 → (WHERE 절, 값 목록). 모르는 이름이면 None(부르는 쪽이 400 으로 거절)."""
    spec = GALLERY_FILTERS.get((key or "").strip().lower())
    if not spec:
        return None
    return spec["where"], spec["params"]


def gallery_counts(conn):
    """DB 기준 상태별 건수 — 갤러리는 40개씩 페이지로 보여 주므로 화면 목록만 세면 틀립니다.

    돌려주는 모양: {"all": 120, "fav": 3, "pending": 2, "error": 24, "blocked": 0}
    """
    out = {}
    for key in GALLERY_FILTER_ORDER:
        where, params = GALLERY_FILTERS[key]["where"], GALLERY_FILTERS[key]["params"]
        sql = "SELECT COUNT(*) c FROM gallery" + ((" WHERE " + where) if where else "")
        out[key] = conn.execute(sql, params).fetchone()["c"]
    return out


def gallery_total(conn):
    return conn.execute("SELECT COUNT(*) c FROM gallery").fetchone()["c"]


def preset_json(row):
    keys = row.keys()
    return {
        "id": row["id"],
        "name": row["name"] or "",
        "category": row["category"] or "내 프리셋",
        "options": jloads(row["options"], {}) or {},
        "prompt": row["prompt"] or "",
        "ref": jloads(row["ref"]),
        "saved": bool(row["saved"]) if "saved" in keys and row["saved"] is not None else True,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


# ---------------------------------------------------------------- 시드

def seed_preset_rows():
    """첫 실행 때 깔아 두는 예시 프리셋.

    사용자가 '현재 조합을 프리셋으로 저장'을 눌렀을 때만 프리셋 목록(saved=1)에 나타나고,
    예시는 saved=0 으로 두어 화면에서 '예시' 묶음으로만 보입니다.
    """
    cat = DEFAULT_CATALOG_IDS

    def opt(**kw):
        data = {}
        for key, texts in kw.items():
            ids = _ids(cat, key, texts)
            if ids:
                data[key] = ids
        return data

    return [
        ("p_01", "모닝 셔츠 데일리", "데일리 룩", opt(
            shot=["눈높이 전신"], pose=["기지개·스트레칭"], style=["모닝 셔츠"],
            color=["화이트"], material=["루즈·오버핏"], bg=["집·침실"],
            mood=["밝고 생기 있는 미소"], light=["아침 자연광"], texture=["실사 스냅(필름)"])),
        ("p_02", "카페 창가 시스루", "데일리 룩", opt(
            shot=["상반신(바스트)"], pose=["턱 괴고 웃기"], style=["시스루 블라우스"],
            color=["화이트"], material=["하늘거리는 시스루"], bg=["카페 창가"],
            mood=["청순·자연스러움"], light=["오후 햇살"], texture=["배경 흐림(아웃포커싱)"])),
        ("p_03", "홈웨어 소파 스냅", "실내·홈", opt(
            shot=["허리 위(웨이스트)"], pose=["앉아서 기대기"], style=["홈웨어·니트"],
            color=["크림·베이지"], material=["포근한 니트"], bg=["거실 소파"],
            mood=["나른·몽환적"], light=["실내 무드등"], texture=["자연스러운 피부"])),
        ("p_04", "리조트 수영장 선베드", "휴양·수영장", opt(
            shot=["무릎 위(니 샷)"], pose=["선베드 휴식"], style=["비치웨어"],
            color=["화이트"], material=["바디 핏"], bg=["야외 수영장"],
            mood=["당당·섹시함"], light=["오후 햇살"], texture=["고화질 화보"])),
        ("p_05", "해변 노을 전신", "휴양·수영장", opt(
            shot=["눈높이 전신"], pose=["걷는 스냅"], style=["원피스·드레스"],
            color=["크림·베이지"], material=["실크·새틴"], bg=["해변·리조트"],
            mood=["시크한 무드"], light=["노을(골든아워)"], texture=["실사 스냅(필름)"])),
        ("p_06", "호텔 테라스 골든아워", "화보·무드", opt(
            shot=["클로즈업"], pose=["살짝 돌린 시선"], style=["오피스·블레이저"],
            color=["버건디·레드"], material=["실크·새틴"], bg=["호텔 테라스"],
            mood=["차분한 집중"], light=["노을(골든아워)"], texture=["고화질 화보"])),
    ]


def hide_untouched_seed_presets(conn):
    """예시 프리셋 중 사용자가 이름·구성을 바꾸지 않은 것만 saved=0 으로 내립니다.

    (기존 DB에 이미 들어 있던 예시 6개를 목록에서 빼기 위한 마이그레이션. 지우지는 않습니다.)
    """
    for pid, name, _category, options in seed_preset_rows():
        conn.execute("UPDATE presets SET saved=0 WHERE id=? AND name=? AND options=?",
                     (pid, name, json.dumps(options, ensure_ascii=False)))
    conn.commit()


def seed(conn):
    if jget(conn, "seeded"):
        return
    cat = DEFAULT_CATALOG_IDS

    def opt(**kw):
        data = {}
        for key, texts in kw.items():
            ids = _ids(cat, key, texts)
            if ids:
                data[key] = ids
        return data

    ref = {"id": "portrait", "label": "기준 초상화", "file": "shakim_portrait_v3.png",
           "url": "assets/ref-portrait.jpg"}
    for i, (pid, name, category, options) in enumerate(seed_preset_rows()):
        stamp = now_iso()
        # 예시는 '저장된 프리셋'이 아니므로 saved=0. 이미 있는 줄은 건드리지 않습니다.
        conn.execute(
            "INSERT OR IGNORE INTO presets"
            "(id,name,category,options,prompt,ref,sort,created_at,updated_at,saved)"
            " VALUES(?,?,?,?,?,?,?,?,?,0)",
            (pid, name, category,
             json.dumps(options, ensure_ascii=False), assemble(options, cat),
             json.dumps(ref, ensure_ascii=False), i, stamp, stamp))

    gallery = [
        ("g_01", "홈웨어 소파 스냅", "assets/look-home-01.jpg", 1,
         "2026-12-11T17:42:00+09:00", opt(
             bg=["거실 소파"], style=["홈웨어·니트"], color=["크림·베이지"],
             material=["포근한 니트"], pose=["앉아서 기대기"], shot=["허리 위(웨이스트)"],
             mood=["나른·몽환적"], light=["실내 무드등"], texture=["자연스러운 피부"])),
        ("g_02", "모닝 셔츠 데일리", "assets/look-morning-02.jpg", 0,
         "2026-12-11T17:44:00+09:00", opt(
             bg=["집·침실"], style=["모닝 셔츠"], color=["화이트"], material=["루즈·오버핏"],
             pose=["기지개·스트레칭"], shot=["눈높이 전신"], mood=["밝고 생기 있는 미소"],
             light=["아침 자연광"], texture=["실사 스냅(필름)"])),
        ("g_03", "카페 창가 시스루", "assets/look-sheer-03.jpg", 1,
         "2026-12-11T17:48:00+09:00", opt(
             bg=["카페 창가"], style=["시스루 블라우스"], color=["화이트"],
             material=["하늘거리는 시스루"], pose=["턱 괴고 웃기"], shot=["상반신(바스트)"],
             mood=["청순·자연스러움"], light=["오후 햇살"], texture=["배경 흐림(아웃포커싱)"])),
        ("g_04", "리조트 수영장 선베드", "assets/look-pool-04.jpg", 0,
         "2026-11-26T20:55:00+09:00", opt(
             bg=["야외 수영장"], style=["비치웨어"], color=["화이트"],
             material=["바디 핏"], pose=["선베드 휴식"], shot=["무릎 위(니 샷)"],
             mood=["당당·섹시함"], light=["오후 햇살"], texture=["고화질 화보"])),
        ("g_05", "해변 노을 전신", "assets/look-beach-05.jpg", 0,
         "2026-12-11T05:33:00+09:00", opt(
             bg=["해변·리조트"], style=["원피스·드레스"], color=["크림·베이지"],
             material=["실크·새틴"], pose=["걷는 스냅"], shot=["눈높이 전신"],
             mood=["시크한 무드"], light=["노을(골든아워)"], texture=["실사 스냅(필름)"])),
    ]
    for gid, title, image, fav, created, options in gallery:
        conn.execute(
            "INSERT OR REPLACE INTO gallery(id,client_id,title,memo,status,favorite,image,ref,"
            "options,prompt,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (gid, "", title, "", "done", fav, image, json.dumps(ref, ensure_ascii=False),
             json.dumps(options, ensure_ascii=False), assemble(options, cat), created, created))

    jset(conn, "seeded", True)
    conn.commit()


init_db()


def migrate_presets_saved():
    """예전 DB의 예시 프리셋 6개를 '예시(saved=0)'로 내립니다. 사용자가 만든 것은 그대로 둡니다."""
    conn = db()
    try:
        hide_untouched_seed_presets(conn)
    except sqlite3.Error:
        pass
    finally:
        conn.close()


migrate_presets_saved()


def title_from_options(options, cat):
    """선택한 칩 이름을 앞에서 두 개만 붙여 갤러리 제목을 만든다."""
    labels = []
    for g in cat:
        ids = set((options or {}).get(g["key"]) or [])
        texts = [c["text"] for c in g["chips"] if c["id"] in ids]
        if texts:
            labels.append(texts[0])
    return " · ".join(labels[:2]) if labels else "새 요청"


# ---------------------------------------------------------------- 라우트

@app.get("/")
def index_page():
    path = os.path.join(BASE, "index.html")
    if not os.path.isfile(path):
        return jsonify(ok=False, error="index_not_found"), 404
    return send_file(path, mimetype="text/html", max_age=0)


@app.get("/assets/<name>")
def asset_file(name):
    """기본 참조 이미지·갤러리 씨앗 사진(assets/*.jpg)을 내보낸다."""
    if not IMG_NAME_RE.match(name or ""):
        return jsonify(ok=False, error="bad_name"), 404
    path = os.path.join(ASSETS_DIR, name)
    if not os.path.isfile(path):
        return jsonify(ok=False, error="not_found"), 404
    return send_file(path, max_age=3600)


@app.get("/api/load")
def api_load():
    conn = db()
    try:
        seed(conn)
        cat = catalog(conn)
        rows = conn.execute(
            "SELECT * FROM gallery ORDER BY created_at DESC LIMIT ?", (GALLERY_PAGE,)).fetchall()
        total = conn.execute("SELECT COUNT(*) c FROM gallery").fetchone()["c"]
        presets = conn.execute(
            "SELECT * FROM presets ORDER BY sort, created_at").fetchall()
        return jsonify(
            groups=cat,
            presets=[preset_json(r) for r in presets],
            gallery=[gallery_json(r) for r in rows],
            gallery_total=total,
            gallery_counts=gallery_counts(conn),
            gallery_page=GALLERY_PAGE,
            preset_categories=PRESET_CATEGORIES,
            refs=refs_list(conn),
        )
    finally:
        conn.close()


@app.get("/api/gallery")
def api_gallery():
    try:
        limit = min(max(int(request.args.get("limit", 20)), 1), 60)
    except (TypeError, ValueError):
        limit = 20
    before = request.args.get("before") or ""
    conn = db()
    try:
        if before:
            rows = conn.execute(
                "SELECT * FROM gallery WHERE created_at < ? ORDER BY created_at DESC LIMIT ?",
                (before, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM gallery ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        total = conn.execute("SELECT COUNT(*) c FROM gallery").fetchone()["c"]
        # gallery_counts — 3초 폴링으로도 필터 칩 숫자가 DB 기준으로 맞도록 함께 내려 줍니다.
        return jsonify(items=[gallery_json(r) for r in rows], total=total,
                       gallery_counts=gallery_counts(conn))
    finally:
        conn.close()


@app.post("/api/gallery")
def api_gallery_create():
    body = request.get_json(silent=True) or {}
    prompt = (body.get("prompt") or "")[:4000]
    options = body.get("options") or {}
    ref = body.get("ref")
    status = body.get("status") or "done"
    client_id = (body.get("client_id") or "")[:64]
    mode = (body.get("mode") or "t2i").strip().lower()
    if mode not in ("t2i", "i2i"):
        mode = "t2i"
    conn = db()
    try:
        cat = catalog(conn)
        now = now_iso()
        if status == "pending" and client_id:
            row = conn.execute(
                "SELECT id FROM gallery WHERE client_id=? AND status='pending' "
                "ORDER BY created_at DESC LIMIT 1", (client_id,)).fetchone()
            if row:
                conn.execute(
                    "UPDATE gallery SET options=?, prompt=?, ref=?, mode=?, updated_at=? WHERE id=?",
                    (json.dumps(options, ensure_ascii=False), prompt,
                     json.dumps(ref, ensure_ascii=False) if ref else None, mode, now, row["id"]))
                conn.commit()
                out = conn.execute("SELECT * FROM gallery WHERE id=?", (row["id"],)).fetchone()
                return jsonify(ok=True, item=gallery_json(out))

        gid = "g_" + uuid.uuid4().hex[:12]
        title = (body.get("title") or "").strip()[:80]
        if not title:
            labels = []
            for g in cat:
                ids = set(options.get(g["key"]) or [])
                texts = [c["text"] for c in g["chips"] if c["id"] in ids]
                if texts:
                    labels.append(texts[0])
            title = " · ".join(labels[:2]) if labels else "새 요청"
        image = None
        if body.get("image_b64"):
            raw = decode_data_url(body["image_b64"])
            if raw:
                name = store_image(raw, "g")
                if name:
                    image = "api/image/" + name
                    status = "done" if status == "pending" else status
        created = now
        conn.execute(
            "INSERT INTO gallery(id,client_id,title,memo,status,favorite,image,ref,options,prompt,"
            "created_at,updated_at,mode) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (gid, client_id, title, (body.get("memo") or "")[:1000], status,
             1 if body.get("favorite") else 0, image,
             json.dumps(ref, ensure_ascii=False) if ref else None,
             json.dumps(options, ensure_ascii=False), prompt, created, now, mode))
        conn.commit()
        row = conn.execute("SELECT * FROM gallery WHERE id=?", (gid,)).fetchone()
        return jsonify(ok=True, item=gallery_json(row))
    finally:
        conn.close()


@app.post("/api/gallery/<gid>")
def api_gallery_update(gid):
    body = request.get_json(silent=True) or {}
    conn = db()
    try:
        row = conn.execute("SELECT * FROM gallery WHERE id=?", (gid,)).fetchone()
        if not row:
            return jsonify(ok=False, error="not_found"), 404
        # 부분 수정(PATCH 성격) — body 에 온 키만 바꾸고, 오지 않은 키는 그대로 둡니다.
        # 수정 폼은 이제 제목·메모만 보내므로 status 는 손대지 않습니다(생성 대기·실패·차단 유지).
        sets, vals = [], []
        for field in ("title", "memo", "status"):
            if field in body and body[field] is not None:
                sets.append("%s=?" % field)
                vals.append(str(body[field])[:1000])
        if "favorite" in body:
            sets.append("favorite=?")
            vals.append(1 if body["favorite"] else 0)
        if "options" in body and body["options"] is not None:
            sets.append("options=?")
            vals.append(json.dumps(body["options"], ensure_ascii=False))
        if "prompt" in body and body["prompt"] is not None:
            sets.append("prompt=?")
            vals.append(str(body["prompt"])[:4000])
        if "english_prompt" in body and body["english_prompt"] is not None:
            sets.append("english_prompt=?")
            vals.append(str(body["english_prompt"])[:4000])
        if "ref" in body:
            sets.append("ref=?")
            vals.append(json.dumps(body["ref"], ensure_ascii=False) if body["ref"] else None)
        if body.get("image_b64"):
            raw = decode_data_url(body["image_b64"])
            name = store_image(raw, "g") if raw else None
            if not name:
                return jsonify(ok=False, error="bad_image"), 400
            delete_image_file(row["image"])
            sets.append("image=?")
            vals.append("api/image/" + name)
            if not body.get("status"):
                sets.append("status=?")
                vals.append("done")
        if not sets:
            return jsonify(ok=True, item=gallery_json(row))
        sets.append("updated_at=?")
        vals.append(now_iso())
        vals.append(gid)
        conn.execute("UPDATE gallery SET %s WHERE id=?" % ", ".join(sets), vals)
        conn.commit()
        out = conn.execute("SELECT * FROM gallery WHERE id=?", (gid,)).fetchone()
        return jsonify(ok=True, item=gallery_json(out))
    finally:
        conn.close()


@app.post("/api/gallery/<gid>/delete")
def api_gallery_delete(gid):
    conn = db()
    try:
        row = conn.execute("SELECT * FROM gallery WHERE id=?", (gid,)).fetchone()
        if not row:
            return jsonify(ok=False, error="not_found"), 404
        delete_image_file(row["image"])
        conn.execute("DELETE FROM gallery WHERE id=?", (gid,))
        conn.commit()
        return jsonify(ok=True, deleted=gid)
    finally:
        conn.close()


@app.post("/api/gallery/bulk-delete")
def api_gallery_bulk_delete():
    """선택된 상태 필터의 갤러리 줄을 **DB 기준으로** 모두 지우고, 그 줄들의 생성 이미지 파일도 정리합니다.

    JSON: {"filter": "all" | "fav" | "pending" | "error" | "blocked"}
    화면은 확인창에서 '현재 선택된 [실패] 24건'처럼 보여 주고 사용자가 확인한 뒤에만 이 API 를 부릅니다.
    지운 건수(deleted)와 지운 뒤의 상태별 건수(gallery_counts)를 돌려줍니다.
    """
    body = request.get_json(silent=True) or {}
    key = (body.get("filter") or "").strip().lower() if isinstance(body.get("filter"), str) else ""
    condition = gallery_filter_sql(key)
    if condition is None:
        return jsonify(ok=False, error="bad_filter",
                       message="filter 는 %s 중 하나여야 합니다." % ", ".join(GALLERY_FILTER_ORDER)), 400
    where, params = condition
    sql = "SELECT id, image FROM gallery" + ((" WHERE " + where) if where else "")
    conn = db()
    try:
        rows = conn.execute(sql, params).fetchall()
        gids = [r["id"] for r in rows]
        images = [r["image"] for r in rows]
        # 줄을 먼저 지우고 파일을 나중에 지웁니다. 반대 순서면 DB 오류 때 사진 없는 카드가 남습니다.
        if gids:
            conn.executemany("DELETE FROM gallery WHERE id=?", [(g,) for g in gids])
            conn.commit()
        for image in images:
            # delete_image_file 은 files/ 안의 생성 이미지만 지웁니다(assets/ 기본 그림은 그대로).
            delete_image_file(image)
        return jsonify(ok=True, filter=key, label=GALLERY_FILTERS[key]["label"], deleted=len(gids),
                       gallery_total=gallery_total(conn), gallery_counts=gallery_counts(conn))
    finally:
        conn.close()


@app.get("/api/presets")
def api_presets():
    conn = db()
    try:
        seed(conn)
        rows = conn.execute("SELECT * FROM presets ORDER BY sort, created_at").fetchall()
        items = [preset_json(r) for r in rows]
        # ?saved=1 이면 사용자가 저장한 것만, ?saved=0 이면 예시만 돌려줍니다.
        want = request.args.get("saved")
        if want in ("0", "1"):
            items = [p for p in items if p["saved"] == (want == "1")]
        return jsonify(items=items)
    finally:
        conn.close()


@app.post("/api/presets")
def api_presets_create():
    body = request.get_json(silent=True) or {}
    name = (body.get("name") or "").strip()[:60]
    if not name:
        return jsonify(ok=False, error="name_required"), 400
    category = body.get("category") if body.get("category") in PRESET_CATEGORIES else "내 프리셋"
    options = body.get("options") or {}
    conn = db()
    try:
        cat = catalog(conn)
        prompt = (body.get("prompt") or "").strip()[:4000] or assemble(options, cat)
        ref = body.get("ref")
        pid = "p_" + uuid.uuid4().hex[:10]
        now = now_iso()
        order = conn.execute("SELECT COALESCE(MAX(sort),0)+1 s FROM presets").fetchone()["s"]
        conn.execute(
            "INSERT INTO presets(id,name,category,options,prompt,ref,sort,created_at,updated_at,saved)"
            " VALUES(?,?,?,?,?,?,?,?,?,1)",
            (pid, name, category, json.dumps(options, ensure_ascii=False), prompt,
             json.dumps(ref, ensure_ascii=False) if ref else None, order, now, now))
        conn.commit()
        row = conn.execute("SELECT * FROM presets WHERE id=?", (pid,)).fetchone()
        return jsonify(ok=True, item=preset_json(row))
    finally:
        conn.close()


@app.post("/api/presets/<pid>")
def api_presets_update(pid):
    body = request.get_json(silent=True) or {}
    conn = db()
    try:
        row = conn.execute("SELECT * FROM presets WHERE id=?", (pid,)).fetchone()
        if not row:
            return jsonify(ok=False, error="not_found"), 404
        name = (body.get("name") or row["name"] or "").strip()[:60]
        category = body.get("category") or row["category"]
        if category not in PRESET_CATEGORIES:
            category = "내 프리셋"
        options = body.get("options")
        options = json.loads(row["options"]) if options is None and row["options"] else (options or {})
        prompt = body.get("prompt")
        if prompt is None:
            if "options" in body:
                prompt = assemble(options, catalog(conn))
            else:
                prompt = row["prompt"] or ""
        ref = body.get("ref", jloads(row["ref"]))
        conn.execute(
            "UPDATE presets SET name=?, category=?, options=?, prompt=?, ref=?, saved=1,"
            " updated_at=? WHERE id=?",
            (name, category, json.dumps(options, ensure_ascii=False), str(prompt)[:4000],
             json.dumps(ref, ensure_ascii=False) if ref else None, now_iso(), pid))
        conn.commit()
        out = conn.execute("SELECT * FROM presets WHERE id=?", (pid,)).fetchone()
        return jsonify(ok=True, item=preset_json(out))
    finally:
        conn.close()


@app.post("/api/presets/<pid>/delete")
def api_presets_delete(pid):
    conn = db()
    try:
        conn.execute("DELETE FROM presets WHERE id=?", (pid,))
        conn.commit()
        return jsonify(ok=True, deleted=pid)
    finally:
        conn.close()


@app.get("/api/chips")
def api_chips():
    conn = db()
    try:
        return jsonify(groups=catalog(conn))
    finally:
        conn.close()


@app.post("/api/chips")
def api_chips_save():
    body = request.get_json(silent=True) or {}
    groups = body.get("groups")
    if not isinstance(groups, list) or not groups:
        return jsonify(ok=False, error="bad_groups"), 400
    clean = []
    for gi, g in enumerate(groups[:12]):
        if not isinstance(g, dict):
            continue
        key = re.sub(r"[^a-z0-9_]", "", str(g.get("key") or "cat%d" % gi))[:20]
        chips = []
        for ci, c in enumerate((g.get("chips") or [])[:60]):
            if not isinstance(c, dict):
                continue
            text = str(c.get("text") or "").strip()[:40]
            if not text:
                continue
            cid = re.sub(r"[^A-Za-z0-9_-]", "", str(c.get("id") or ""))[:40] or \
                "%s-x%02d" % (key, ci + 1)
            item = {"id": cid, "text": text}
            desc = str(c.get("desc") or "").strip()[:300]
            if desc:
                item["desc"] = desc
            chips.append(item)
        if not chips:
            continue
        clean.append({"key": key, "label": str(g.get("label") or key)[:30],
                      "hint": str(g.get("hint") or "")[:20], "order": gi, "chips": chips})
    if not clean:
        return jsonify(ok=False, error="empty"), 400
    conn = db()
    try:
        jset(conn, "catalog", clean)
        conn.commit()
        return jsonify(ok=True, groups=clean)
    finally:
        conn.close()


# ---------------------------------------------------------------- 관리자 (/admin)
# 메인 화면(index.html)과 **별개 주소**로 두는 관리 페이지입니다. 평소 스튜디오 화면에는 관리자
# 버튼·탭이 전혀 나오지 않고, /admin 주소를 아는 사람만 들어와 카탈로그를 기본값으로 되돌립니다.

def _catalog_stats(cat):
    """카탈로그 그룹·칩 개수(그룹별 내역 포함)."""
    detail = []
    total = 0
    for g in cat or []:
        n = len(g.get("chips") or [])
        total += n
        detail.append({"key": g.get("key"), "label": g.get("label") or g.get("key"),
                       "hint": g.get("hint") or "", "chips": n})
    return {"groups": len(cat or []), "chips": total, "detail": detail}


def _chip_ids(cat):
    return {c.get("id") for g in (cat or []) for c in (g.get("chips") or []) if c.get("id")}


def _option_link_stats(conn, cat):
    """갤러리·프리셋에 저장된 옵션이 지금 카탈로그에 없는 칩 id 를 가리키는 줄 수.

    카탈로그를 새 기본값으로 바꾸면 예전 id(예: style-08)가 다른 칩을 가리키거나 사라집니다.
    그런 줄은 화면의 '옵션 불러오기'에서 그 칸만 비거나 다른 칩이 잡힙니다(저장된 프롬프트
    글자와 이미지는 그대로 남습니다). 초기화 전에 그 규모를 보여 주려고 세어 둡니다.
    """
    ids = _chip_ids(cat)
    out = {}
    for table in ("gallery", "presets"):
        rows = conn.execute("SELECT options FROM %s" % table).fetchall()
        broken = 0
        for r in rows:
            opts = jloads(r["options"], {}) or {}
            if any(cid not in ids for lst in opts.values() if isinstance(lst, list) for cid in lst):
                broken += 1
        out[table] = {"total": len(rows), "unlinked": broken}
    return out


def admin_summary(conn):
    """관리 화면이 보여 주는 현재 상태 한 묶음."""
    cat = catalog(conn)
    now_stats = _catalog_stats(cat)
    base_stats = _catalog_stats(DEFAULT_CATALOG_IDS)
    same = (_chip_ids(cat) == _chip_ids(DEFAULT_CATALOG_IDS)
            and [g.get("key") for g in cat] == [g.get("key") for g in DEFAULT_CATALOG_IDS])
    return {
        "catalog": {
            "groups": now_stats["groups"], "chips": now_stats["chips"],
            "detail": now_stats["detail"],
            "default_groups": base_stats["groups"], "default_chips": base_stats["chips"],
            "is_default": same,
        },
        "gallery": {"total": gallery_total(conn), "counts": gallery_counts(conn),
                    "page": GALLERY_PAGE},
        "presets": {"total": conn.execute("SELECT COUNT(*) c FROM presets").fetchone()["c"]},
        "refs": {"total": len(refs_list(conn))},
        "links": _option_link_stats(conn, cat),
        "queue": {"waiting": queue_waiting(), "workers": GENERATION_WORKERS,
                  "alive": len(alive_workers())},
        "data_dir": DATA_DIR, "db": DB_PATH, "now": now_iso(),
    }


@app.get("/admin")
def admin_page():
    path = os.path.join(BASE, "admin.html")
    if not os.path.isfile(path):
        return jsonify(ok=False, error="admin_not_found"), 404
    return send_file(path, mimetype="text/html", max_age=0)


@app.get("/api/admin/summary")
def api_admin_summary():
    conn = db()
    try:
        return jsonify(ok=True, **admin_summary(conn))
    finally:
        conn.close()


@app.post("/api/admin/catalog-reset")
def api_admin_catalog_reset():
    """DB 의 카탈로그를 DEFAULT_CATALOG 로 되돌린다(갤러리·프리셋·참조 이미지는 건드리지 않음).

    카탈로그는 별도 테이블이 아니라 meta 테이블의 'catalog' 키(JSON)에 들어 있습니다.
    그래서 이 키 하나만 새 기본값으로 바꾸면 되고, 갤러리 행은 하나도 지우지 않습니다.
    실수로 눌러도 바뀌지 않도록 본문에 confirm=true 를 요구합니다(화면은 체크 + 2단계 확인).
    """
    body = request.get_json(silent=True) or {}
    if body.get("confirm") is not True:
        return jsonify(ok=False, error="confirm_required"), 400
    conn = db()
    try:
        before = admin_summary(conn)
        # 기본값을 그대로 저장하면 나중에 DEFAULT_CATALOG 를 고칠 때 저장본까지 따라 바뀌지 않도록
        # JSON 으로 한 번 복사해 넣습니다.
        fresh = json.loads(json.dumps(DEFAULT_CATALOG_IDS, ensure_ascii=False))
        jset(conn, "catalog", fresh)
        conn.commit()
        after = admin_summary(conn)
        return jsonify(
            ok=True,
            groups_count=after["catalog"]["groups"],
            chips_count=after["catalog"]["chips"],
            before=before, after=after,
        )
    finally:
        conn.close()


@app.get("/api/refs")
def api_refs():
    conn = db()
    try:
        return jsonify(items=refs_list(conn))
    finally:
        conn.close()


@app.post("/api/refs")
def api_refs_add():
    body = request.get_json(silent=True) or {}
    raw = decode_data_url(body.get("data_url"))
    if not raw:
        return jsonify(ok=False, error="bad_image"), 400
    name = store_image(raw, "ref")
    if not name:
        return jsonify(ok=False, error="too_large"), 413
    label = (body.get("label") or "내 사진").strip()[:40] or "내 사진"
    rid = "r_" + uuid.uuid4().hex[:10]
    conn = db()
    try:
        conn.execute("INSERT INTO refs(id,label,file,created_at) VALUES(?,?,?,?)",
                     (rid, label, name, now_iso()))
        conn.commit()
        return jsonify(ok=True, item={
            "id": rid, "label": label, "sub": name,
            "url": "api/image/" + name, "file": name, "builtin": False})
    finally:
        conn.close()


@app.post("/api/refs/<rid>/rename")
def api_refs_rename(rid):
    body = request.get_json(silent=True) or {}
    label = (body.get("label") or "").strip()[:40]
    if not label:
        return jsonify(ok=False, error="empty_label"), 400
    conn = db()
    try:
        builtin_ids = {r["id"] for r in BUILTIN_REFS if r["id"] != "none"}
        if rid in builtin_ids:
            labels = dict(jget(conn, "custom_ref_labels", {}) or {})
            labels[rid] = label
            jset(conn, "custom_ref_labels", labels)
            conn.commit()
            return jsonify(ok=True, id=rid, label=label)
        row = conn.execute("SELECT * FROM refs WHERE id=?", (rid,)).fetchone()
        if not row:
            return jsonify(ok=False, error="not_found"), 404
        conn.execute("UPDATE refs SET label=? WHERE id=?", (label, rid))
        conn.commit()
        return jsonify(ok=True, id=rid, label=label)
    finally:
        conn.close()


@app.post("/api/refs/<rid>/delete")
def api_refs_delete(rid):
    conn = db()
    try:
        builtin_ids = {r["id"] for r in BUILTIN_REFS if r["id"] != "none"}
        if rid in builtin_ids:
            hidden = list(jget(conn, "hidden_builtin_refs", []) or [])
            if rid not in hidden:
                hidden.append(rid)
                jset(conn, "hidden_builtin_refs", hidden)
                conn.commit()
            return jsonify(ok=True, deleted=rid)
        row = conn.execute("SELECT * FROM refs WHERE id=?", (rid,)).fetchone()
        if not row:
            return jsonify(ok=False, error="not_found"), 404
        delete_image_file("api/image/" + row["file"])
        conn.execute("DELETE FROM refs WHERE id=?", (rid,))
        conn.commit()
        return jsonify(ok=True, deleted=rid)
    finally:
        conn.close()


@app.get("/api/image_b64/<name>")
def api_image_b64(name):
    if not IMG_NAME_RE.match(name or ""):
        return jsonify(ok=False, error="bad_name"), 404
    path = os.path.join(FILES_DIR, name)
    if not os.path.isfile(path):
        return jsonify(ok=False, error="not_found"), 404
    with open(path, "rb") as f:
        data = f.read()
    return jsonify(ok=True, b64=base64.b64encode(data).decode("ascii"))


@app.get("/api/image/<name>")
def api_image(name):
    if not IMG_NAME_RE.match(name or ""):
        return jsonify(ok=False, error="bad_name"), 404
    path = os.path.join(FILES_DIR, name)
    if not os.path.isfile(path):
        return jsonify(ok=False, error="not_found"), 404
    try:
        size = os.path.getsize(path)
    except OSError:
        return jsonify(ok=False, error="not_found"), 404
    if size <= MAX_IMAGE_BYTES:
        with open(path, "rb") as f:
            data = f.read()
        if request.args.get("b64") == "1":
            return jsonify(ok=True, b64=base64.b64encode(data).decode("ascii"))
        return Response(data, mimetype=_mimetype(data),
                        headers={"Cache-Control": "public, max-age=3600"})
    with open(path, "rb") as f:
        raw = f.read()
    smaller = shrink_jpeg(raw)
    if not smaller:
        return jsonify(ok=False, error="too_large"), 413
    try:
        with open(path, "wb") as f:
            f.write(smaller)
    except OSError:
        pass
    return Response(smaller, mimetype=_mimetype(smaller),
                    headers={"Cache-Control": "public, max-age=3600"})


# ---------------------------------------------------------------- 생성(Forge)
#
#   POST /api/generate  ──▶  갤러리에 'generating' 줄 생성 후 바로 응답
#                             └─ 대기열(단일 워커): 번역 → Forge txt2img → 파일 저장 → 'done'
#   화면은 GET /api/gallery 를 3초마다 훑어(poll) 상태가 바뀌면 카드를 다시 그린다.

DEFAULT_MODEL_TYPE = (os.environ.get("DEFAULT_MODEL_TYPE") or "sdxl").strip().lower()
if DEFAULT_MODEL_TYPE not in ("flux", "sdxl"):
    DEFAULT_MODEL_TYPE = "sdxl"

REACTOR_ENABLED = (os.environ.get("REACTOR_ENABLED") or "1").strip() not in ("0", "false", "False")
REACTOR_MODEL = (os.environ.get("REACTOR_MODEL") or "inswapper_128.onnx").strip()
REACTOR_SCRIPT_NAME = (os.environ.get("REACTOR_SCRIPT_NAME") or "reactor").strip()
try:
    REACTOR_RESTORE_VISIBILITY = float(os.environ.get("REACTOR_RESTORE_VISIBILITY") or 1.0)
except ValueError:
    REACTOR_RESTORE_VISIBILITY = 1.0

try:
    GENERATION_TIMEOUT = int(os.environ.get("FORGE_TIMEOUT") or 900)
except ValueError:
    GENERATION_TIMEOUT = 900
try:
    TRANSLATE_TIMEOUT = int(os.environ.get("TRANSLATE_TIMEOUT") or 90)
except ValueError:
    TRANSLATE_TIMEOUT = 90
try:
    STALE_JOB_MINUTES = int(os.environ.get("STALE_JOB_MINUTES") or 30)
except ValueError:
    STALE_JOB_MINUTES = 30

# Forge 로 일을 내보내는 워커 스레드 수. Forge 는 GPU 한 대로 한 장씩 만들기 때문에 기본은 1(직렬)입니다.
# Forge 를 여러 대 돌리거나 GPU 가 여러 장인 환경에서만 값을 올려 쓰세요(1~16).
GENERATION_WORKERS_MIN = 1
GENERATION_WORKERS_MAX = 16


def generation_workers(environ=None):
    """GENERATION_WORKERS 를 읽어 1~16 사이 정수로 맞춱니다(기본값 1, 잘못된 값도 1)."""
    raw = (environ if environ is not None else os.environ).get("GENERATION_WORKERS")
    text = str(raw).strip() if raw is not None else ""
    if not text:
        return GENERATION_WORKERS_MIN
    try:
        value = int(text)
    except (TypeError, ValueError):
        return GENERATION_WORKERS_MIN
    return max(GENERATION_WORKERS_MIN, min(GENERATION_WORKERS_MAX, value))


GENERATION_WORKERS = generation_workers()


def forge_api_url():
    return forge_client.api_url_from_env()


def resolve_ref_image(ref):
    """참조 이미지(ref)를 이 PC의 실제 파일 경로로 바꿉니다. ReActor 의 얼굴 원본으로 씁니다.

    - 기본 참조(portrait, look-*)  : 앱 폴더의 assets/*.jpg
    - 사용자가 올린 참조          : 데이터 폴더의 files/*.jpg|png
    - 'none'/없음                : None → ReActor 없이 텍스트만으로 생성
    """
    if not isinstance(ref, dict):
        return None
    rid = str(ref.get("id") or "").strip()
    if not rid or rid == "none":
        return None

    builtin = next((b for b in BUILTIN_REFS if b["id"] == rid), None)
    if builtin:
        url = builtin.get("url") or ""
        if url.startswith("assets/"):
            path = os.path.join(ASSETS_DIR, os.path.basename(url))
            if os.path.isfile(path):
                return path
        return None

    name = os.path.basename(str(ref.get("file") or ""))
    if not name:
        url = str(ref.get("url") or "")
        if url.startswith("api/image/"):
            name = os.path.basename(url)
    if name and IMG_NAME_RE.match(name):
        path = os.path.join(FILES_DIR, name)
        if os.path.isfile(path):
            return path
    return None


def gallery_image_path(image):
    """갤러리 줄의 image 값('api/image/<name>' 또는 'assets/<name>')을 실제 파일 경로로 바꿉니다."""
    if not image or not isinstance(image, str):
        return None
    value = image.strip().split("?")[0]
    name = os.path.basename(value)
    if not name or not IMG_NAME_RE.match(name):
        return None
    folder = ASSETS_DIR if value.startswith("assets/") else FILES_DIR
    path = os.path.join(folder, name)
    return path if os.path.isfile(path) else None


def image_pixel_size(raw):
    """이미지 바이트에서 (가로, 세로) 를 읽습니다. Pillow 가 없거나 못 읽으면 None."""
    try:
        from PIL import Image
    except Exception:
        return None
    try:
        with Image.open(io.BytesIO(raw)) as im:
            width, height = im.size
        return (int(width), int(height))
    except Exception:
        return None


def resolve_source_image(source, body=None):
    """img2img 밑그림을 (이미지 바이트, 화면·기록에 남길 이름) 으로 읽습니다.

    받는 방식(화면이 보내는 `source`):
      {kind:'upload', data_url:'data:image/png;base64,...', name:'내사진.png'}
      {kind:'gallery', id:'g_xxx'}          → 갤러리 사진(data/files 또는 assets)
      {kind:'ref',     id:'portrait'}       → 참조 이미지(기본 assets 또는 사용자가 올린 것)
      {kind:'file',    url:'api/image/x.png'}  → 이미지 이름을 직접 준 경우
    `source` 가 없고 body 에 image_b64 가 있으면 업로드로 취급합니다.
    """
    body = body or {}
    if not isinstance(source, dict):
        source = {}
    kind = str(source.get("kind") or "").strip().lower()
    label = str(source.get("label") or source.get("name") or "").strip()[:60]

    if not kind and (source.get("data_url") or body.get("image_b64")):
        kind = "upload"

    raw = None
    if kind == "upload":
        raw = decode_data_url(source.get("data_url") or body.get("image_b64"))
        label = label or "올린 밑그림"
        if not raw:
            return None, ""
        return raw, label

    path = None
    if kind == "gallery":
        gid = str(source.get("id") or "").strip()
        if gid:
            conn = db()
            try:
                row = conn.execute("SELECT title, image FROM gallery WHERE id=?", (gid,)).fetchone()
            finally:
                conn.close()
            if row:
                path = gallery_image_path(row["image"])
                label = label or str(row["title"] or "").strip()[:60]
    elif kind == "ref":
        rid = str(source.get("id") or "").strip()
        if rid and rid != "none":
            builtin = next((b for b in BUILTIN_REFS if b["id"] == rid), None)
            if builtin:
                url = builtin.get("url") or ""
                if url.startswith("assets/"):
                    path = os.path.join(ASSETS_DIR, os.path.basename(url))
                    if not os.path.isfile(path):
                        path = None
                label = label or builtin.get("label") or ""
            else:
                conn = db()
                try:
                    row = conn.execute("SELECT label, file FROM refs WHERE id=?", (rid,)).fetchone()
                finally:
                    conn.close()
                if row:
                    name = os.path.basename(str(row["file"] or ""))
                    if name and IMG_NAME_RE.match(name):
                        path = os.path.join(FILES_DIR, name)
                        if not os.path.isfile(path):
                            path = None
                    label = label or str(row["label"] or "")
    elif kind == "file":
        path = gallery_image_path(source.get("url") or source.get("file"))

    if not path:
        return None, ""
    try:
        if os.path.getsize(path) > MAX_UPLOAD_BYTES:
            return None, ""
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None, ""
    return raw, label


def _clamp_int(value, default, lo, hi):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _clamp_float(value, default, lo, hi, digits=2):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    if n != n:            # NaN
        return default
    return round(max(lo, min(hi, n)), digits)


GENERATION_COUNT_MAX = 8


def _clamp_strength(value, default=forge_client.DEFAULT_DENOISING_STRENGTH):
    """변형 강도(denoising strength)를 0.05 단위로 맞춰 0.05~0.95 안에 둡니다."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    if n != n:                       # NaN
        return default
    lo, hi, step = forge_client.STRENGTH_MIN, forge_client.STRENGTH_MAX, forge_client.STRENGTH_STEP
    steps = int(round(max(lo, min(hi, n)) / step))
    return round(max(lo, min(hi, steps * step)), 2)


def _img2img_settings(body):
    """img2img 요청 설정. 모델·번역기·ReActor·엔진 값은 스튜디오와 같은 규칙을 씁니다."""
    settings = _generation_settings(body)

    size = str(body.get("size") or "").strip().lower()
    size_auto = (size == "auto") or bool(body.get("auto_size"))
    if size and size != "auto" and "x" in size and not size_auto:
        w_txt, _, h_txt = size.partition("x")
        width = _clamp_int(w_txt, settings["width"], 256, 2048)
        height = _clamp_int(h_txt, settings["height"], 256, 2048)
        settings["width"] = width - (width % 8)
        settings["height"] = height - (height % 8)

    settings["size_auto"] = size_auto
    settings["denoising_strength"] = _clamp_strength(
        body.get("denoising_strength", body.get("strength")))
    return settings


def _generation_settings(body):
    """화면에서 보낸 생성 설정을 검증하고, 모델별 기본값을 채웁니다."""
    model_type = str(body.get("model_type") or "").strip().lower()
    if model_type not in ("flux", "sdxl"):
        model_type = DEFAULT_MODEL_TYPE
    preset = forge_client.PRESETS[model_type]

    provider = str(body.get("translator") or "").strip().lower()
    if provider not in ("nim", "gemini", "none"):
        provider = (os.environ.get("TRANSLATOR") or "").strip().lower()
    if provider not in ("nim", "gemini", "none"):
        provider = ("nim" if translator.has_key("nim")
                    else ("gemini" if translator.has_key("gemini") else "none"))

    # 'off' = 참조 이미지가 있어도 ReActor(얼굴 교체)를 끔 → alwayson_scripts 에 넣지 않음
    restore_face = str(body.get("restore_face") or "").strip()
    if restore_face not in ("None", "CodeFormer", "off"):
        restore_face = (os.environ.get("REACTOR_RESTORE_FACE") or "None").strip()
    if restore_face not in ("None", "CodeFormer", "off"):
        restore_face = "None"

    seed = body.get("seed", -1)
    try:
        seed = int(seed)
    except (TypeError, ValueError):
        seed = -1

    # 해상도는 8의 배수로 맞춥니다(SDXL·Flux 공통). 값이 없으면 모델 기본값.
    width = _clamp_int(body.get("width"), preset["width"], 256, 2048)
    height = _clamp_int(body.get("height"), preset["height"], 256, 2048)
    width -= width % 8
    height -= height % 8

    steps = _clamp_int(body.get("steps"), preset["steps"], 1, 150)
    cfg_scale = _clamp_float(body.get("cfg_scale"), preset["cfg_scale"], 0.0, 30.0)
    if model_type == "flux":
        distilled = _clamp_float(body.get("distilled_cfg_scale"),
                                 preset["distilled_cfg_scale"], 0.0, 30.0)
    else:
        distilled = None          # SDXL 에는 이 필드를 보내지 않습니다

    # negative: 키 자체가 없으면 모델 기본 네거티브, 빈 문자열이면 사용자가 지운 것(없이 생성)
    negative = body.get("negative")
    if not isinstance(negative, str):
        negative = preset["negative"] or ""
    negative = negative.strip()[:1000]

    count = _clamp_int(body.get("count"), 1, 1, GENERATION_COUNT_MAX)

    return {"model_type": model_type, "translator": provider,
            "restore_face": restore_face, "seed": seed,
            "width": width, "height": height, "steps": steps,
            "cfg_scale": cfg_scale, "distilled_cfg_scale": distilled,
            "negative": negative, "count": count}


def _set_gallery(gid, **fields):
    """갤러리 카드의 칼럼을 고칩니다. **고친 줄 수**를 돌려줍니다(0 = 그 사이 지워진 카드)."""
    if not fields:
        return 0
    sets = ["%s=?" % key for key in fields]
    vals = list(fields.values())
    sets.append("updated_at=?")
    vals.append(now_iso())
    vals.append(gid)
    conn = db()
    try:
        cur = conn.execute("UPDATE gallery SET %s WHERE id=?" % ", ".join(sets), vals)
        conn.commit()
        return max(cur.rowcount or 0, 0)
    finally:
        conn.close()


def _gallery_exists(gid):
    """그 갤러리 카드가 아직 DB 에 있는지. 일괄 삭제로 지운 카드는 만들지 않습니다."""
    conn = db()
    try:
        return conn.execute("SELECT 1 FROM gallery WHERE id=?", (gid,)).fetchone() is not None
    finally:
        conn.close()


def _live_gids(gids):
    """작업 목록에서 아직 DB 에 남아 있는 카드만 골라 돌려줍니다(모두 지웠으면 빈 목록 = 할 일 없음)."""
    keep = []
    conn = db()
    try:
        for gid in gids:
            if conn.execute("SELECT 1 FROM gallery WHERE id=?", (gid,)).fetchone() is not None:
                keep.append(gid)
    finally:
        conn.close()
    return keep


def _finish_gallery(gid, **fields):
    """결과를 카드에 적고, 카드가 그 사이 지워졌으면 방금 저장한 결과 이미지 파일을 지웁니다.

    그러지 않으면 files/ 에 아무 카드도 가리키지 않는 고아 파일이 쌓입니다.
    """
    if _set_gallery(gid, **fields):
        return True
    delete_image_file(fields.get("image"))
    return False


def _prepare_job(job):
    """Forge 확인·체크포인트 확인·번역·ReActor 준비를 **한 번만** 하고 재료를 돌려줍니다.

    여러 장을 요청해도 번역(크레딧)은 한 번만 쓰고, 같은 영문 프롬프트로 장수만큼 호출합니다.
    """
    api_url = forge_api_url()
    model_type = job["model_type"]

    # Forge 가 꺼져 있거나 모델이 없으면 번역(크레딧)보다 먼저 멈춥니다.
    forge_client.ensure_forge_ready(api_url)
    checkpoint = forge_client.resolve_checkpoint(api_url, forge_client.checkpoint_for(model_type))

    korean = (job.get("prompt") or "").strip()
    if job["translator"] == "none":
        english = korean
        provider_note = "번역 없이"
    else:
        english, provider_note = translator.translate(
            korean, model_type, job["translator"], timeout=TRANSLATE_TIMEOUT)
    english = (english or "").strip()
    if not english:
        raise RuntimeError("영문 프롬프트가 비었습니다. 프롬프트를 조금 더 자세히 써 보세요.")

    # 참조 이미지가 있으면 ReActor 를 alwayson_scripts 로 붙입니다.
    #   restore_face='off'  → 참조가 있어도 얼굴 교체를 끕니다(원본 얼굴 유지).
    reactor_args = None
    script_name = None
    skip_reactor = job.get("restore_face") == "off"
    ref_path = None
    if not skip_reactor and REACTOR_ENABLED:
        ref_path = resolve_ref_image(job.get("ref"))
    if ref_path:
        with open(ref_path, "rb") as f:
            source_b64 = base64.b64encode(f.read()).decode("ascii")
        script_name = forge_client.find_reactor_script(api_url) or REACTOR_SCRIPT_NAME
        reactor_args = forge_client.build_reactor_args(
            source_b64, job["restore_face"], REACTOR_RESTORE_VISIBILITY, REACTOR_MODEL)
        reactor_label = job["restore_face"]
    else:
        reactor_label = "없음(적용 안 함)" if skip_reactor else "없음"

    return {"api_url": api_url, "checkpoint": checkpoint, "english": english,
            "provider_note": provider_note, "reactor_args": reactor_args,
            "script_name": script_name, "reactor_label": reactor_label}


def _run_one(job, prep, index, total):
    """한 장을 만들고 (영문 프롬프트, 기록용 메모, 이미지 경로) 를 돌려줍니다."""
    seed = job.get("seed", -1)
    if seed is not None and seed >= 0:
        seed = seed + index          # 여러 장이면 시드를 1씩 올려 서로 다른 장을 만듭니다
    else:
        seed = -1                    # -1 = 매번 랜덤

    payload = forge_client.build_payload(
        prep["english"], job["model_type"], checkpoint=prep["checkpoint"], seed=seed,
        negative=job.get("negative"), steps=job.get("steps"),
        width=job.get("width"), height=job.get("height"),
        cfg=job.get("cfg_scale"), distilled_cfg=job.get("distilled_cfg_scale"),
        reactor_args=prep["reactor_args"], script_name=prep["script_name"])
    data = forge_client.txt2img(prep["api_url"], payload, GENERATION_TIMEOUT)

    images = data.get("images") or []
    if not images:
        raise RuntimeError("Forge가 이미지를 돌려주지 않았습니다(images 비어 있음).")
    raw = base64.b64decode(str(images[0]).split(",", 1)[-1])
    name = store_image(raw, "g")
    if not name:
        raise RuntimeError("생성된 이미지를 저장하지 못했습니다.")

    info = forge_client.parse_info(data)
    memo_bits = ["Flux.1" if job["model_type"] == "flux" else "SDXL", prep["provider_note"]]
    memo_bits.append("%dx%d · %d steps" % (job["width"], job["height"], job["steps"]))
    seed_used = info.get("seed")
    if seed_used is None:
        seed_used = seed
    if seed_used is not None and seed_used != -1:
        memo_bits.append("seed %s" % seed_used)
    memo_bits.append("ReActor %s" % prep["reactor_label"])
    if total > 1:
        memo_bits.append("%d/%d" % (index + 1, total))
    return prep["english"], " · ".join(memo_bits)[:500], "api/image/" + name


def _generation_job(job):
    """백그라운드 스레드 본체. 무슨 일이 있어도 갤러리 상태는 done/error 로 끝냅니다.

    gids 가 여러 개면 한 장씩 순서대로 만들고, 한 장이 실패해도 나머지는 계속 진행합니다.
    """
    gids = job.get("gids") or [job["gid"]]
    # 일괄 삭제로 이미 지워진 카드는 번역·Forge 호출(크레딧·GPU 시간)을 쓰지 않고 건너뜁니다.
    gids = _live_gids(gids)
    if not gids:
        return
    try:
        prep = _prepare_job(job)
    except (ForgeError, TranslateError) as exc:
        for gid in gids:
            _set_gallery(gid, status="error", memo=str(exc)[:500])
        return
    except Exception as exc:      # noqa: BLE001 — 어떤 오류든 카드에 이유를 남긴다
        for gid in gids:
            _set_gallery(gid, status="error", memo=("예상하지 못한 오류: %s" % exc)[:500])
        return

    total = len(gids)
    for i, gid in enumerate(gids):
        if not _gallery_exists(gid):      # 앞 장을 만드는 사이 지워졌으면 건너뜁니다
            continue
        try:
            english, memo, image = _run_one(job, prep, i, total)
        except (ForgeError, TranslateError) as exc:
            _set_gallery(gid, status="error", memo=str(exc)[:500])
            continue
        except Exception as exc:      # noqa: BLE001
            _set_gallery(gid, status="error", memo=("예상하지 못한 오류: %s" % exc)[:500])
            continue
        _finish_gallery(gid, status="done", image=image, english_prompt=english, memo=memo)


def _run_one_img2img(job, prep, index, total):
    """img2img 한 장을 만들고 (영문 프롬프트, 기록용 메모, 이미지 경로) 를 돌려줍니다."""
    seed = job.get("seed", -1)
    if seed is not None and seed >= 0:
        seed = seed + index          # 여러 장이면 시드를 1씩 올려 서로 다른 장을 만듭니다
    else:
        seed = -1                    # -1 = 매번 랜덤

    payload = forge_client.build_img2img_payload(
        prep["english"], job["model_type"], job["init_b64"], job["denoising_strength"],
        checkpoint=prep["checkpoint"], seed=seed, negative=job.get("negative"),
        steps=job.get("steps"), width=job.get("width"), height=job.get("height"),
        cfg=job.get("cfg_scale"), distilled_cfg=job.get("distilled_cfg_scale"),
        reactor_args=prep["reactor_args"], script_name=prep["script_name"])
    data = forge_client.img2img(prep["api_url"], payload, GENERATION_TIMEOUT)

    images = data.get("images") or []
    if not images:
        raise RuntimeError("Forge가 이미지를 돌려주지 않았습니다(images 비어 있음).")
    raw = base64.b64decode(str(images[0]).split(",", 1)[-1])
    name = store_image(raw, "g")
    if not name:
        raise RuntimeError("생성된 이미지를 저장하지 못했습니다.")

    info = forge_client.parse_info(data)
    memo_bits = ["img2img (강도 %.2f)" % job["denoising_strength"],
                 "Flux.1" if job["model_type"] == "flux" else "SDXL",
                 prep["provider_note"]]
    if job.get("size_auto"):
        memo_bits.append("밑그림 비율 자동")
    memo_bits.append("%dx%d · %d steps" % (job["width"], job["height"], job["steps"]))
    seed_used = info.get("seed")
    if seed_used is None:
        seed_used = seed
    if seed_used is not None and seed_used != -1:
        memo_bits.append("seed %s" % seed_used)
    memo_bits.append("ReActor %s" % prep["reactor_label"])
    if total > 1:
        memo_bits.append("%d/%d" % (index + 1, total))
    return prep["english"], " · ".join(memo_bits)[:500], "api/image/" + name


def _img2img_job(job):
    """img2img 백그라운드 스레드 본체. 번역·Forge 확인은 한 번만, 장수만큼 순서대로 만듭니다."""
    gids = job.get("gids") or [job["gid"]]
    gids = _live_gids(gids)           # 일괄 삭제로 지워진 카드는 건너뜁니다
    if not gids:
        return
    try:
        prep = _prepare_job(job)
    except (ForgeError, TranslateError) as exc:
        for gid in gids:
            _set_gallery(gid, status="error", memo=str(exc)[:500])
        return
    except Exception as exc:      # noqa: BLE001 — 어떤 오류든 카드에 이유를 남긴다
        for gid in gids:
            _set_gallery(gid, status="error", memo=("예상하지 못한 오류: %s" % exc)[:500])
        return

    total = len(gids)
    for i, gid in enumerate(gids):
        if not _gallery_exists(gid):      # 앞 장을 만드는 사이 지워졌으면 건너뜁니다
            continue
        try:
            english, memo, image = _run_one_img2img(job, prep, i, total)
        except (ForgeError, TranslateError) as exc:
            _set_gallery(gid, status="error", memo=str(exc)[:500])
            continue
        except Exception as exc:      # noqa: BLE001
            _set_gallery(gid, status="error", memo=("예상하지 못한 오류: %s" % exc)[:500])
            continue
        _finish_gallery(gid, status="done", image=image, english_prompt=english, memo=memo)


# ---------------------------------------------------------------- 생성 대기열(기본 단일 워커)
#
#   Forge 는 GPU 한 대로 **한 번에 한 장씩** 만듭니다. 그래서 /api/generate 와 /api/img2img 는
#   요청마다 스레드를 새로 띄우지 않고, 작업을 아래 **하나뿐인 대기열**에 넣고 바로 응답합니다.
#   상주 워커 스레드가 큐에서 작업을 하나씩 꺼내 _generation_job / _img2img_job 을 차례대로 실행합니다.
#
#   워커 수는 .env 의 GENERATION_WORKERS 로 정합니다(기본 1 = 하나씩 직렬 실행).
#   기본값 1 이면 Forge 에 요청이 겹치지 않습니다.
#
#   이래야 Forge 타임아웃(GENERATION_TIMEOUT)이 '대기열에 넣은 때'가 아니라
#   '실제로 Forge 에 요청을 보낸 때'부터 흐릅니다. 예전처럼 요청마다 스레드를 띄우면,
#   랜덤 배치로 20건을 연달아 보낼 때 뒤쪽 요청도 전송한 순간부터 900초를 세어
#   앞선 작업이 끝나기도 전에 한꺼번에 ReadTimeout 이 납니다.
#
#   t2i 와 i2i 는 같은 Forge(GPU 1대)를 쓰므로 큐도 하나를 같이 씁니다.

JOB_QUEUE = queue.Queue()
JOB_HANDLERS = {"t2i": _generation_job, "i2i": _img2img_job}
_worker_threads = []
_worker_lock = threading.Lock()


def queue_waiting():
    """아직 처리되지 않고 대기열에 남아 있는 작업 수(지금 돌고 있는 것 포함)."""
    return JOB_QUEUE.qsize()


def alive_workers():
    """지금 살아 있는 워커 스레드 목록."""
    return [t for t in _worker_threads if t.is_alive()]


def _touch_gallery(gids):
    """워커가 작업을 **실제로 시작할 때** 그 카드들의 updated_at 을 지금으로 올립니다.

    대기열에서 오래 기다린 카드가 '멈춘 작업'처럼 보이지 않게 하고, 이미 끝난 카드는 건드리지 않습니다.
    """
    stamp = now_iso()
    conn = db()
    try:
        for gid in gids:
            conn.execute(
                "UPDATE gallery SET updated_at=? WHERE id=? AND status IN ('generating','pending')",
                (stamp, gid))
        conn.commit()
    finally:
        conn.close()


def _run_queued_job(kind, job):
    """큐에서 꺼낸 작업 하나를 실행합니다.

    어떤 예외도 밖으로 던지지 않습니다 — 워커 루프가 죽으면 뒤에 쌓인 작업이 영영 시작되지 않기 때문입니다.
    """
    gids = list(job.get("gids") or [job.get("gid")])
    try:
        handler = JOB_HANDLERS.get(kind)
        if handler is None:
            raise RuntimeError("알 수 없는 작업 종류입니다: %s" % kind)
        _touch_gallery(gids)
        handler(job)
    except Exception as exc:          # noqa: BLE001 — 실패해도 카드에 이유를 남기고 다음 작업으로 넘어갑니다
        for gid in gids:
            try:
                _set_gallery(gid, status="error",
                             memo=("작업을 처리하지 못했습니다: %s" % exc)[:500])
            except Exception:          # noqa: BLE001 — DB 오류까지 막아 워커를 지킵니다
                pass


def _worker_loop():
    """상주 워커: 대기열에서 작업을 하나씩 꺼내 실행합니다(데몬 스레드, 기본 1개)."""
    while True:
        item = JOB_QUEUE.get()
        try:
            if item is None:          # 종료 신호(shutdown_workers 가 넣습니다)
                return
            kind, job = item
            _run_queued_job(kind, job)
        except Exception:             # noqa: BLE001 — 큐에 이상한 값이 들어와도 루프는 계속 돕니다
            pass
        finally:
            JOB_QUEUE.task_done()


def _ensure_worker():
    """워커 스레드가 GENERATION_WORKERS 수만큼 떠 있게 합니다(기본 1개). 여러 번 불러도 늘지 않습니다."""
    with _worker_lock:
        _worker_threads[:] = [t for t in _worker_threads if t.is_alive()]
        while len(_worker_threads) < GENERATION_WORKERS:
            thread = threading.Thread(target=_worker_loop,
                                      name="forge-worker-%d" % (len(_worker_threads) + 1),
                                      daemon=True)
            thread.start()
            _worker_threads.append(thread)
        return list(_worker_threads)


def shutdown_workers(timeout=2.0):
    """워커를 종료 신호로 멈춥니다(테스트·정리용). 대기열에 남은 작업은 처리되지 않습니다."""
    with _worker_lock:
        threads = [t for t in _worker_threads if t.is_alive()]
        for _t in threads:
            JOB_QUEUE.put(None)
        for thread in threads:
            thread.join(timeout)
        _worker_threads[:] = [t for t in _worker_threads if t.is_alive()]
    return len(threads)


def enqueue_job(kind, job):
    """작업을 대기열에 넣고 **바로** 돌아갑니다. 이 작업 앞에 남아 있는 작업 수를 돌려줍니다."""
    if kind not in JOB_HANDLERS:
        raise ValueError("알 수 없는 작업 종류입니다: %s" % kind)
    _ensure_worker()
    ahead = JOB_QUEUE.qsize()
    JOB_QUEUE.put((kind, job))
    return ahead


def reap_stale_jobs():
    """앱이 꺼진 사이 끝나지 못한 생성 줄을 'error' 로 정리합니다."""
    cutoff = (datetime.now(KST) - timedelta(minutes=STALE_JOB_MINUTES)).isoformat(timespec="seconds")
    conn = db()
    try:
        rows = conn.execute(
            "SELECT id, updated_at FROM gallery WHERE status IN ('generating','pending')").fetchall()
        for row in rows:
            if (row["updated_at"] or "") < cutoff:
                conn.execute(
                    "UPDATE gallery SET status='error', memo=?, updated_at=? WHERE id=?",
                    ("앱이 다시 시작되면서 생성이 중단되었습니다.", now_iso(), row["id"]))
        conn.commit()
    finally:
        conn.close()


@app.get("/api/status")
def api_status():
    """Forge 연결·ReActor·번역 키 상태를 화면 위에 한 줄로 보여 주기 위한 정보."""
    api_url = forge_api_url()
    out = {
        "forge_url": api_url,
        "forge_ok": False,
        "error": "",
        "queue": {"waiting": queue_waiting(),
                  "workers": GENERATION_WORKERS,
                  "alive": len(alive_workers())},
        "reactor": {"found": False, "name": None},
        "keys": {"nim": translator.has_key("nim"), "gemini": translator.has_key("gemini")},
        "models": {
            "flux": forge_client.checkpoint_for("flux"),
            "sdxl": forge_client.checkpoint_for("sdxl"),
        },
        "defaults": {
            "model_type": DEFAULT_MODEL_TYPE,
            "count": 1,
            "count_max": GENERATION_COUNT_MAX,
            "models": {
                key: {field: forge_client.PRESETS[key][field] for field in
                      ("steps", "cfg_scale", "distilled_cfg_scale", "width", "height", "negative")}
                for key in ("sdxl", "flux")
            },
        },
    }
    try:
        forge_client.ensure_forge_ready(api_url, timeout=5)
        out["forge_ok"] = True
        name = forge_client.find_reactor_script(api_url, timeout=5)
        out["reactor"] = {"found": bool(name), "name": name}
    except ForgeError as exc:
        out["error"] = str(exc)
    return jsonify(ok=True, **out)


@app.post("/api/generate")
def api_generate():
    """생성 요청. 갤러리에 'generating' 줄을 만들고 바로 돌려준 뒤 백그라운드에서 만듭니다.

    count(1~8)를 보내면 같은 프롬프트로 그만큼 카드를 만들고, 백그라운드에서 한 장씩 이어서 만듭니다.
    응답의 item 은 첫 장, items 는 전체 카드입니다.
    """
    body = request.get_json(silent=True) or {}
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    ref = body.get("ref") if isinstance(body.get("ref"), dict) else None
    client_id = (body.get("client_id") or "")[:64]
    settings = _generation_settings(body)
    count = settings["count"]

    conn = db()
    try:
        cat = catalog(conn)
        prompt = (body.get("prompt") or "").strip()[:4000] or assemble(options, cat)
        base_title = (body.get("title") or "").strip()[:80] or title_from_options(options, cat)
        memo = "%s · %s · ReActor %s" % (
            "Flux.1" if settings["model_type"] == "flux" else "SDXL",
            "번역 없이" if settings["translator"] == "none" else settings["translator"].upper(),
            "적용 안 함" if settings["restore_face"] == "off" else settings["restore_face"])
        if count > 1:
            memo += " · %d장 중 1" % count

        gids = []
        items = []
        base_dt = datetime.now(KST)
        for i in range(count):
            gid = "g_" + uuid.uuid4().hex[:12]
            title = base_title if count == 1 else "%s (%d/%d)" % (base_title, i + 1, count)
            # 같은 초에 몰리지 않도록 1초씩 앞당겨 둡니다(갤러리는 최신순=1번째 장이 맨 위).
            stamp = (base_dt - timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%S+09:00")
            conn.execute(
                "INSERT INTO gallery(id,client_id,title,memo,status,favorite,image,ref,"
                "options,prompt,created_at,updated_at,mode) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (gid, client_id, title, memo, "generating", 0, None,
                 json.dumps(ref, ensure_ascii=False) if ref else None,
                 json.dumps(options, ensure_ascii=False), prompt, stamp, stamp, "t2i"))
            gids.append(gid)
            items.append(gallery_json(conn.execute(
                "SELECT * FROM gallery WHERE id=?", (gid,)).fetchone()))
        conn.commit()
    finally:
        conn.close()

    job = {
        "gid": gids[0],
        "gids": gids,
        "prompt": prompt,
        "options": options,
        "ref": ref,
        "model_type": settings["model_type"],
        "translator": settings["translator"],
        "restore_face": settings["restore_face"],
        "seed": settings["seed"],
        "width": settings["width"],
        "height": settings["height"],
        "steps": settings["steps"],
        "cfg_scale": settings["cfg_scale"],
        "distilled_cfg_scale": settings["distilled_cfg_scale"],
        "negative": settings["negative"],
    }
    ahead = enqueue_job("t2i", job)
    return jsonify(ok=True, item=items[0], items=items, settings=settings,
                   queue={"ahead": ahead})


@app.post("/api/img2img")
def api_img2img_create():
    """img2img 생성 요청. /api/generate 와 같이 갤러리에 'generating' 줄을 만들고 바로 응답합니다.

    밑그림(source)은 업로드(base64)든, 갤러리 사진이든, 참조 이미지든 받습니다.
    2장 이상이면 번역·Forge 확인은 한 번만 하고 백그라운드에서 순차로 만듭니다.
    """
    body = request.get_json(silent=True) or {}
    settings = _img2img_settings(body)

    prompt = (body.get("prompt") or "").strip()[:4000]
    if not prompt:
        return jsonify(ok=False, error="prompt_required",
                       message="프롬프트를 먼저 적어 주세요. 밑그림에서 바꾸고 싶은 것을 설명하면 됩니다."), 400

    source = body.get("source") if isinstance(body.get("source"), dict) else {}
    raw, source_label = resolve_source_image(source, body)
    if not raw:
        return jsonify(
            ok=False, error="source_required",
            message="밑그림 이미지를 찾지 못했습니다. 새 이미지를 올리거나 참조 이미지에서 골라 주세요."), 400

    width, height = settings["width"], settings["height"]
    source_dims = image_pixel_size(raw)
    size_auto = bool(settings["size_auto"] and source_dims)
    if size_auto:
        width, height = forge_client.auto_img2img_size(source_dims[0], source_dims[1])
    # 밑그림 크기를 못 읽으면 모델 기본 해상도 그대로 둡니다.
    settings["width"], settings["height"], settings["size_auto"] = width, height, size_auto

    ref = body.get("ref") if isinstance(body.get("ref"), dict) else None
    client_id = (body.get("client_id") or "")[:64]
    count = settings["count"]
    strength = settings["denoising_strength"]

    title = (body.get("title") or "").strip()[:80]
    if not title:
        # 제목에 'img2img' 를 붙이지 않습니다. 생성 방식은 mode 칼럼(갤러리 카드의 I2I 배지)으로 보입니다.
        title = prompt[:40].strip() if prompt else "밑그림 변형"

    memo = "img2img (강도 %.2f) · %s · %s · ReActor %s" % (
        strength,
        "Flux.1" if settings["model_type"] == "flux" else "SDXL",
        "번역 없이" if settings["translator"] == "none" else settings["translator"].upper(),
        "적용 안 함" if settings["restore_face"] == "off" else settings["restore_face"])
    if source_label:
        memo += " · 밑그림 %s" % source_label
    if count > 1:
        memo += " · %d장 중 1" % count

    conn = db()
    try:
        gids = []
        items = []
        base_dt = datetime.now(KST)
        for i in range(count):
            gid = "g_" + uuid.uuid4().hex[:12]
            row_title = title if count == 1 else "%s (%d/%d)" % (title, i + 1, count)
            stamp = (base_dt - timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%S+09:00")
            conn.execute(
                "INSERT INTO gallery(id,client_id,title,memo,status,favorite,image,ref,"
                "options,prompt,created_at,updated_at,mode) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (gid, client_id, row_title, memo, "generating", 0, None,
                 json.dumps(ref, ensure_ascii=False) if ref else None,
                 json.dumps({}, ensure_ascii=False), prompt, stamp, stamp, "i2i"))
            gids.append(gid)
            items.append(gallery_json(conn.execute(
                "SELECT * FROM gallery WHERE id=?", (gid,)).fetchone()))
        conn.commit()
    finally:
        conn.close()

    job = {
        "gid": gids[0],
        "gids": gids,
        "prompt": prompt,
        "ref": ref,
        "init_b64": base64.b64encode(raw).decode("ascii"),
        "denoising_strength": strength,
        "size_auto": size_auto,
        "model_type": settings["model_type"],
        "translator": settings["translator"],
        "restore_face": settings["restore_face"],
        "seed": settings["seed"],
        "width": width,
        "height": height,
        "steps": settings["steps"],
        "cfg_scale": settings["cfg_scale"],
        "distilled_cfg_scale": settings["distilled_cfg_scale"],
        "negative": settings["negative"],
    }
    ahead = enqueue_job("i2i", job)
    return jsonify(ok=True, item=items[0], items=items, settings=settings,
                   queue={"ahead": ahead},
                   source={"label": source_label,
                           "width": source_dims[0] if source_dims else None,
                           "height": source_dims[1] if source_dims else None})


@app.get("/api/health")
def api_health():
    conn = db()
    try:
        counts = {
            "gallery": conn.execute("SELECT COUNT(*) c FROM gallery").fetchone()["c"],
            "presets": conn.execute("SELECT COUNT(*) c FROM presets").fetchone()["c"],
            "refs": conn.execute("SELECT COUNT(*) c FROM refs").fetchone()["c"],
        }
    finally:
        conn.close()
    return jsonify(ok=True, data_dir=DATA_DIR, counts=counts, now=now_iso())


@app.errorhandler(413)
def too_large(_e):
    return jsonify(ok=False, error="payload_too_large"), 413


if __name__ == "__main__":
    # 지난번에 꺼진 사이 'generating' 으로 남은 줄을 정리하고 시작합니다.
    reap_stale_jobs()
    try:
        port = int(os.environ.get("PORT") or 5000)
    except ValueError:
        port = 5000
    host = (os.environ.get("HOST") or "127.0.0.1").strip()
    print("[로컬 포토 스튜디오] Forge: %s" % forge_api_url())
    print("[로컬 포토 스튜디오] 화면: http://%s:%d/   데이터: %s" % (host, port, DATA_DIR))
    app.run(host=host, port=port, debug=False, threaded=True)
