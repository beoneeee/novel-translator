"""FastAPI: REST API + phục vụ giao diện web tĩnh."""
from __future__ import annotations

import json
import math
import re
import time
from contextlib import asynccontextmanager
from typing import Optional
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Query, Request, UploadFile, HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .chunker import chunk_items, split_paragraphs
from .config import CJK, DATA_DIR, DEFAULT_CHUNK_CHARS, LANGUAGES, STATIC_DIR
from .epub import EpubError, guess_number as epub_number, looks_like_chapter, read_epub, read_images, section_kind
from .importer import decode_bytes, guess_number, split_chapters
from .jobs import JobManager
from .models import (
    BulkText,
    Chapter,
    ChapterCreate,
    ChapterPatch,
    Character,
    GlossaryEntry,
    LearnRequest,
    ParagraphEdit,
    ReplaceRequest,
    SeriesConfig,
    LibraryState,
    ReaderAnnotation,
    TranslateRequest,
    WebImportRequest,
    WebImportPage,
    WebImportImageRequest,
    GraphBuildRequest,
    GraphEntity,
    GraphRelation,
    NewTermAccept,
    Bookmark,
    CorrectionReview,
    ArcsSave,
    ArcGuessRequest,
    ArcFetchRequest,
    CharacterMerge,
    CharacterDismiss,
    CharacterDescribe,
)
from . import characters as charlist
from .prompts import build_system_prompt
from .providers import ProviderError, get_provider, list_providers
from .storage import BadRequest, Conflict, NotFound, Store
from .new_terms import reconcile_pending
from .translator import (
    build_chunk_prompt,
    chunk_size,
    learn_from_reference,
    load_context,
    pending_items,
    refresh_term_warnings,
    REVIEW_FAILED,
    suggest_terms,
)

store = Store(DATA_DIR)
jobs = JobManager(store)
from .manga_api import router_for as manga_router
app_manga_router = manga_router(store,jobs)
def _warm_caches():
    """Nạp sẵn cache danh sách chương + văn bản dò từ mới ở luồng nền, để lần đầu mở bộ truyện
    sau khi bật server không phải đọc lại hàng trăm file chương (không chặn server khởi động)."""
    import threading
    from .new_terms import TranslatedHistory

    def warm():
        for s in store.list_series():
            try:
                store.list_chapters(s.id)
                TranslatedHistory(store, s.id)
                api_series_warnings(s.id, True)   # tab Cảnh báo mở ngay cả lần đầu
            except Exception:  # chỉ là tối ưu: lỗi ở đây không được ảnh hưởng tới app
                pass
    threading.Thread(target=warm, name="warm-caches", daemon=True).start()


@asynccontextmanager
async def _lifespan(_app):
    _warm_caches()
    yield


app = FastAPI(title="Novel Translator", version="0.1.0", lifespan=_lifespan)
app.include_router(app_manga_router)
from .reader_api import router_for as reader_router
app.include_router(reader_router(store,jobs))

# ---------- thiết bị khác (điện thoại...) chỉ được đọc ----------
# Máy tính chạy app (localhost) toàn quyền; thiết bị khác trong mạng chỉ đọc truyện.
# Ngoại lệ: lưu tiến độ đọc (đánh dấu, chỗ đọc dở) để đồng bộ giữa các máy.
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}
READING_PATH_RE = re.compile(r"^/api/series/[^/]+/reading$")
READER_ONLY_MSG = "Thiết bị này chỉ dùng để đọc; thêm, sửa, dịch làm trên máy tính."


def is_local(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host in LOCAL_HOSTS or host.startswith("::ffff:127.")


@app.middleware("http")
async def _reader_only(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS") and not is_local(request):
        if not (request.method == "PATCH" and READING_PATH_RE.match(request.url.path)):
            return JSONResponse({"detail": READER_ONLY_MSG}, status_code=403)
    return await call_next(request)


# ---------- xử lý lỗi ----------
@app.exception_handler(NotFound)
async def _nf(_: Request, e: NotFound):
    return JSONResponse({"detail": str(e)}, status_code=404)


@app.exception_handler(Conflict)
async def _cf(_: Request, e: Conflict):
    return JSONResponse({"detail": str(e)}, status_code=409)


@app.exception_handler(BadRequest)
async def _br(_: Request, e: BadRequest):
    return JSONResponse({"detail": str(e)}, status_code=400)


@app.exception_handler(ProviderError)
async def _pe(_: Request, e: ProviderError):
    return JSONResponse({"detail": f"Lỗi mô hình: {e}"}, status_code=502)


# ---------- meta ----------
@app.get("/api/meta")
def meta(request: Request):
    return {
        "reader_only": not is_local(request),
        "languages": LANGUAGES,
        "default_chunk_chars": DEFAULT_CHUNK_CHARS,
        "providers": list_providers(),
        "kinds": ["name", "place", "title", "skill", "item", "org", "other"],
    }


# ---------- series ----------
@app.get("/api/series")
def api_list_series():
    out = []
    for s in store.list_series():
        metas = store.list_chapters(s.id)
        d = s.model_dump()
        d["chapter_count"] = len(metas)
        d["translated_count"] = sum(1 for m in metas if m.status == "done")
        out.append(d)
    return out


@app.post("/api/series")
def api_create_series(cfg: SeriesConfig):
    if not cfg.title.strip():
        raise BadRequest("Cần nhập tên bộ truyện")
    cfg.id = ""
    cfg.cover = ''
    if cfg.volumes:raise BadRequest('Tạo bộ truyện, nhập chương rồi chia tập bằng tay.')
    if cfg.track_characters is None:   # bộ mới: bật danh sách nhân vật (bộ cũ để None = tắt)
        cfg.track_characters = True
    return store.create_series(cfg)


@app.get("/api/series/{sid}")
def api_get_series(sid: str):
    return store.get_series(sid)


@app.put("/api/series/{sid}")
def api_update_series(sid: str, cfg: SeriesConfig):
    old = store.get_series(sid)
    if cfg.content_type!=old.content_type:
        if store.list_chapters(sid):raise Conflict('Chỉ được đổi khu khi bộ truyện chưa có chương nào. Các chương cũ được giữ nguyên.')
        if jobs.active_for(sid):raise Conflict('Đợi tác vụ hiện tại hoàn tất trước khi đổi khu truyện.')
    cfg.id, cfg.created_at = old.id, old.created_at
    if 'description' not in cfg.model_fields_set:cfg.description=old.description
    cfg.cover = old.cover  # Cover is managed separately, so an old settings form cannot erase it.
    store.save_series(cfg)
    return store.get_series(sid)


@app.post('/api/series/{sid}/cover')
async def api_upload_cover(sid: str, file: UploadFile = File(...)):
    cfg = store.get_series(sid)
    data = await file.read(5 * 1024 * 1024 + 1)
    if not data or len(data) > 5 * 1024 * 1024:
        raise BadRequest('Chọn ảnh bìa không quá 5 MB.')
    if len(data) >= 33 and data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16] == b'IHDR':
        ext = 'png'
    elif len(data) >= 4 and data.startswith(b'\xff\xd8\xff'):
        ext = 'jpg'
    elif len(data) >= 20 and data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        ext = 'webp'
    elif len(data) >= 13 and data[:6] in (b'GIF87a', b'GIF89a'):
        ext = 'gif'
    else:
        raise BadRequest('Tệp không phải ảnh JPG, PNG, WebP hoặc GIF được hỗ trợ.')
    cfg.cover = store.save_image(sid, data, ext)
    store.save_series(cfg)
    return cfg


@app.delete('/api/series/{sid}/cover')
def api_remove_cover(sid: str):
    cfg = store.get_series(sid)
    cfg.cover = ''
    store.save_series(cfg)
    return cfg


@app.delete("/api/series/{sid}")
def api_delete_series(sid: str):
    if jobs.active_for(sid):
        raise Conflict("Đang có tác vụ dịch chạy cho bộ này")
    # không xóa hẳn: chuyển vào thùng rác, khôi phục được trong Store.TRASH_DAYS ngày
    return {"ok": True, "trash_id": store.delete_series(sid)}


@app.get("/api/trash")
def api_trash_list():
    return store.list_trash()


@app.post("/api/trash/{tid}/restore")
def api_trash_restore(tid: str):
    return store.restore_series(tid)


@app.delete("/api/trash/{tid}")
def api_trash_purge(tid: str):
    store.purge_trash(tid)
    return {"ok": True}


# ---------- glossary ----------
@app.get("/api/series/{sid}/glossary")
def api_glossary(sid: str):
    return store.get_glossary(sid)


@app.post("/api/series/{sid}/glossary")
def api_glossary_add(sid: str, entries: list[GlossaryEntry]):
    entries = [e for e in entries if e.source.strip() and e.target.strip()]
    for e in entries:
        e.source, e.target = e.source.strip(), e.target.strip()
    return store.add_glossary(sid, entries)


_SEP_RE = re.compile(r"\s*(?:=|→|->|\t)\s*")


@app.post("/api/series/{sid}/glossary/bulk")
def api_glossary_bulk(sid: str, body: BulkText):
    """Mỗi dòng: `gốc = dịch` hoặc `gốc = dịch | ghi chú`. Dòng bắt đầu bằng # bị bỏ qua."""
    entries, bad = [], []
    for n, line in enumerate(body.text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        note = ""
        if "|" in line:
            line, _, note = line.partition("|")
            note = note.strip()
        parts = _SEP_RE.split(line.strip(), maxsplit=1)
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            bad.append(n)
            continue
        entries.append(
            GlossaryEntry(
                source=parts[0].strip(),
                target=parts[1].strip(),
                kind=body.kind,
                note=note,
                locked=body.locked,
            )
        )
    items = store.add_glossary(sid, entries) if entries else store.get_glossary(sid)
    return {"added": len(entries), "bad_lines": bad, "items": items}


@app.put("/api/series/{sid}/glossary/{eid}")
def api_glossary_update(sid: str, eid: str, entry: GlossaryEntry):
    patch = entry.model_dump(exclude={"id"}, exclude_unset=True)
    old = next((g for g in store.get_glossary(sid) if g.id == eid), None)
    if old and (entry.target != old.target or entry.source != old.source):
        patch['variants'] = []
    return store.update_glossary(sid, eid, patch)


@app.get('/api/series/{sid}/corrections')
def api_corrections(sid: str):
    from .term_corrections import rule_issue
    glossary, cfg = store.get_glossary(sid), store.get_series(sid)
    return [{**r.model_dump(), 'blocked_reason': rule_issue(r, glossary, cfg.source_lang)}
            for r in store.get_corrections(sid)]


@app.post('/api/series/{sid}/corrections/review')
def api_corrections_review(sid: str, body: CorrectionReview, approve: bool = True):
    from .term_corrections import review_proposals, apply_saved_rules
    if jobs.active_for(sid):
        raise Conflict('Đợi tác vụ dịch hoàn tất trước khi duyệt quy tắc.')
    selected = review_proposals(store, sid, body.ids, approve)
    result = apply_saved_rules(store, sid, body.ids) if approve and body.apply else {'chapters': 0, 'paragraphs': 0}
    return {**result, 'reviewed': len(selected)}


@app.post('/api/series/{sid}/corrections/preview')
def api_corrections_preview(sid: str, body: CorrectionReview):
    from .term_corrections import preview_proposals
    return preview_proposals(store, sid, body.ids)


@app.post('/api/series/{sid}/corrections/apply')
def api_corrections_apply(sid: str):
    from .term_corrections import apply_saved_rules
    if jobs.active_for(sid):
        raise Conflict('Đợi tác vụ dịch hoàn tất trước khi áp dụng quy tắc.')
    return apply_saved_rules(store, sid)


@app.delete('/api/series/{sid}/corrections/{rid}')
def api_corrections_forget(sid: str, rid: str):
    if jobs.active_for(sid):
        raise Conflict('Đợi tác vụ dịch hoàn tất trước khi quên quy tắc.')
    items = store.get_corrections(sid)
    rule = next((r for r in items if r.id == rid), None)
    if rule is None:
        raise NotFound('Không có quy tắc này')
    for g in store.get_glossary(sid):
        if g.source == rule.source and g.target == rule.target:
            store.update_glossary(sid, g.id, {'variants': [v for v in g.variants if v != rule.variant]})
    rule.status = 'rejected'
    store.save_corrections(sid, items)
    return {'ok': True}


@app.delete("/api/series/{sid}/glossary/{eid}")
def api_glossary_delete(sid: str, eid: str):
    store.delete_glossary(sid, eid)
    return {"ok": True}


# ---------- characters ----------
@app.get("/api/series/{sid}/characters")
def api_characters(sid: str):
    return store.get_characters(sid)


@app.post("/api/series/{sid}/characters")
def api_character_add(sid: str, c: Character):
    if not c.name_src.strip():
        raise BadRequest("Cần nhập tên gốc của nhân vật")
    with charlist.lock:
        return store.add_character(sid, c)


@app.put("/api/series/{sid}/characters/{cid}")
def api_character_update(sid: str, cid: str, c: Character):
    with charlist.lock:
        data = c.model_dump(exclude={"id"})
        if "notes" not in c.model_fields_set:   # form sửa tay không gửi lịch sử mô tả: giữ nguyên, không xóa
            data.pop("notes")
        return store.update_character(sid, cid, data)


@app.delete("/api/series/{sid}/characters/{cid}")
def api_character_delete(sid: str, cid: str):
    with charlist.lock:
        store.delete_character(sid, cid)
    return {"ok": True}


@app.get("/api/series/{sid}/characters/overview")
def api_characters_overview(sid: str):
    """Danh sách nhân vật + số chương có mặt (đếm trên máy) + hạng Chính / Thường xuất hiện / Phụ + arc."""
    return charlist.overview(store, sid)


@app.post("/api/series/{sid}/characters/from-glossary")
def api_characters_from_glossary(sid: str):
    return {"added": charlist.from_glossary(store, sid)}


@app.post("/api/series/{sid}/characters/merge")
def api_characters_merge(sid: str, body: CharacterMerge):
    return charlist.merge(store, sid, body.keep, body.other)

@app.get("/api/series/{sid}/characters/duplicates")
def api_character_duplicates(sid: str):
    return charlist.duplicates(store,sid)

@app.post("/api/series/{sid}/characters/duplicates/dismiss")
def api_character_duplicate_dismiss(sid: str, body: CharacterDismiss):
    if body.a==body.b:raise BadRequest('Chọn hai nhân vật khác nhau')
    ids={c.id for c in store.get_characters(sid)}
    if body.a not in ids or body.b not in ids:raise BadRequest('Không tìm thấy hai nhân vật này')
    store.dismiss_character_pair(sid,body.a,body.b)
    return {'ok':True}


@app.post("/api/series/{sid}/characters/describe")
async def api_characters_describe(sid: str, body: CharacterDescribe):
    ids = body.ids
    if not ids:
        ids = [r["id"] for r in charlist.overview(store, sid)["characters"] if r["tier"] == "main"]
    return await charlist.describe(store, sid, ids)


@app.get("/api/series/{sid}/arcs")
def api_arcs(sid: str):
    return store.get_arcs(sid)


@app.put("/api/series/{sid}/arcs")
def api_arcs_save(sid: str, body: ArcsSave):
    for a in body.arcs:
        if a.start > a.end:
            raise BadRequest(f"Arc “{a.name}”: chương bắt đầu lớn hơn chương kết thúc")
    store.save_arcs(sid, body.arcs)
    return store.get_arcs(sid)


@app.post("/api/series/{sid}/arcs/guess")
async def api_arcs_guess(sid: str, body: ArcGuessRequest):
    """AI đề xuất arc (chưa lưu): từ tiêu đề + tóm tắt chương, kèm thông tin tham khảo nếu có."""
    return await charlist.guess_arcs(store, sid, body.reference)


@app.post("/api/series/{sid}/arcs/fetch")
async def api_arcs_fetch(sid: str, body: ArcFetchRequest):
    """Tải chữ từ một trang (wiki...) để người dùng xem lại rồi mới gửi AI chia arc."""
    store.get_series(sid)
    return await charlist.fetch_reference(body.url)


# ---------- chapters ----------
@app.post("/api/series/{sid}/web-import")
async def api_web_import(sid: str, body: WebImportRequest):
    from .web_import import chapter_url, SITE

    cfg = store.get_series(sid)
    chapter_url(body.url)
    if chapter_url(body.url).split('/')[2] == SITE and cfg.source_lang != "en":
        raise BadRequest("Nguồn Reigokai là tiếng Anh. Chọn ngôn ngữ gốc English cho bộ truyện trước khi nhập.")
    if body.numbering == "sequential" and body.start_number is None:
        raise BadRequest("Chế độ đánh số liên tục cần số chương bắt đầu.")
    if body.translate:
        _ensure_provider_ready(cfg)
    try:
        return jobs.start_web(sid, body).public()
    except RuntimeError as e:
        raise Conflict(str(e))


def _require_import_bridge(request: Request) -> str:
    # Extension host_permissions permits its own background page to call localhost.
    # An ordinary website cannot send this header cross-origin without CORS approval.
    if not is_local(request) or request.headers.get("x-novel-importer") != "1":
        raise BadRequest("Kết nối nhập chương chỉ dành cho tiện ích Chrome trên máy tính chạy app.")
    return request.headers.get("x-import-token", "")


@app.get("/api/web-import/bridge")
async def api_web_import_pending(request: Request):
    _require_import_bridge(request)
    return jobs.web_pending()


@app.post("/api/web-import/bridge/{job_id}/page")
async def api_web_import_page(job_id: str, request: Request, body: WebImportPage):
    token = _require_import_bridge(request)
    jobs.web_receive(job_id, token, body)
    return {"ok": True}


@app.post('/api/web-import/bridge/{job_id}/image')
async def api_web_import_image(job_id: str, request: Request, body: WebImportImageRequest):
    from .web_import import download_image
    token = _require_import_bridge(request)
    job, _ = jobs._web_session(job_id, token)
    from urllib.parse import urlsplit
    if (urlsplit(job.current_url).hostname or '').removeprefix('www.') in ('mangafire.to','atsu.moe'):
        raise BadRequest('MangaFire/atsu phải tải ảnh trong Chrome; server không tải thay cho hai nguồn này.')
    jobs.web_message(job_id, token, 'Máy tính đang tải ảnh minh họa của chương…')
    result = await download_image(body.url, job.current_url)
    jobs._web_session(job_id, token)
    return result


@app.post("/api/web-import/bridge/{job_id}/status")
async def api_web_import_status(job_id: str, request: Request, body: dict):
    token = _require_import_bridge(request)
    jobs.web_message(job_id, token, str(body.get("message", "")))
    return {"ok": True}


@app.post("/api/web-import/bridge/{job_id}/fail")
async def api_web_import_fail(job_id: str, request: Request, body: dict):
    token = _require_import_bridge(request)
    jobs.web_fail(job_id, token, str(body.get("message", "Không đọc được chương trong Chrome.")))
    return {"ok": True}


def _create_chapters(
    sid: str,
    text: str,
    *,
    number,
    title: str,
    split: bool,
    first_line_is_title: bool,
    translated: bool = False,
) -> list[Chapter]:
    if split:
        parts = split_chapters(text)
    else:
        paras = split_paragraphs(text)
        parts = [("", paras)] if paras else []
    if not parts:
        raise BadRequest("Văn bản trống")
    created: list[Chapter] = []
    for k, (t, paras) in enumerate(parts):
        t = t or (title if k == 0 else "")
        if first_line_is_title and not t and paras:
            t, paras = paras[0], paras[1:]
        if not paras:
            continue
        num = number if (number is not None and k == 0) else None
        if number is not None and k > 0:
            num = number + k
        created.append(store.create_chapter(sid, num, t, paras, translated=translated))
    return created


@app.get("/api/series/{sid}/chapters")
def api_chapters(sid: str):
    return store.list_chapters(sid)


# Kết quả kiểm tra cảnh báo của từng chương, nhớ theo (mtime, size) của file chương + toàn bộ thuật ngữ:
# chỉ chương vừa dịch/sửa hoặc khi thuật ngữ đổi mới phải tính lại. Mở tab Cảnh báo lần sau gần như tức thì.
_WARNING_CACHE: dict[str, tuple] = {}


@app.get("/api/series/{sid}/warnings")
def api_series_warnings(sid: str, include_candidates: bool = False):
    import hashlib
    from .context_review import pending_context, current_review
    cfg = store.get_series(sid)
    glossary = store.get_glossary(sid)
    lang = cfg.source_lang
    terms = hashlib.sha256(json.dumps([g.model_dump(mode="json") for g in glossary], ensure_ascii=False,
                                      sort_keys=True).encode()).hexdigest()
    result, candidates = [], []
    for meta in store.list_chapters(sid):
        path = store._chapter_path(sid, meta.id)
        try:
            st = path.stat()
            sig = (st.st_mtime_ns, st.st_size, terms, lang, include_candidates)
        except OSError:
            sig = None
        hit = _WARNING_CACHE.get(str(path))
        if sig and hit and hit[0] == sig:
            warning_row, candidate_row = hit[1]
        else:
            ch = store.get_chapter(sid, meta.id)
            failed = lambda ws: any(w.startswith(REVIEW_FAILED) for w in ws)
            had_failed = failed(ch.warnings)
            refresh_term_warnings(ch, glossary, lang)
            if had_failed and not failed(ch.warnings):
                # cảnh báo "chưa kiểm tra được" đã cũ (các đoạn đã được kiểm tra sau đó): dọn luôn trong file
                ch = store.update_chapter(sid, meta.id, lambda c: refresh_term_warnings(c, glossary, lang))
                try:
                    st = path.stat(); sig = (st.st_mtime_ns, st.st_size, terms, lang, include_candidates)
                except OSError:
                    sig = None
            warning_row = ({"id": ch.id, "number": ch.number, "title": ch.title_vi or ch.title_src,
                            "warnings": ch.warnings} if ch.warnings else None)
            candidate_row = None
            if include_candidates:
                pending = pending_context(ch, glossary, lang)
                if pending:
                    reviews = {i: current_review(ch, i, glossary, lang) for i in pending}
                    candidate_row = {'id': ch.id, 'number': ch.number, 'title': ch.title_vi or ch.title_src,
                        'paragraphs': pending, 'uncertain': sum(bool(r) for r in reviews.values()),
                        'notes': [{'paragraph': i, 'reason': r.reason} for i, r in reviews.items() if r]}
            if sig: _WARNING_CACHE[str(path)] = (sig, (warning_row, candidate_row))
        if warning_row: result.append(warning_row)
        if candidate_row: candidates.append(candidate_row)
    return {'chapters':result,'candidates':candidates} if include_candidates else result


@app.post("/api/series/{sid}/chapters/{cid}/warnings/dismiss")
def api_chapter_warnings_dismiss(sid: str, cid: str):
    """Bỏ các cảnh báo thông báo (đoạn chưa dịch, chưa kiểm tra được, tóm tắt lỗi…). Lỗi theo ngữ cảnh đã được AI
    xác nhận vẫn giữ, vì nó tính lại từ kết quả kiểm tra; muốn hết thì sửa đoạn đó hoặc cho AI đọc lại."""
    glossary = store.get_glossary(sid)
    lang = store.get_series(sid).source_lang

    def clear(c):
        c.warnings = []
        refresh_term_warnings(c, glossary, lang)

    ch = store.update_chapter(sid, cid, clear)
    return {"id": ch.id, "warnings": ch.warnings}


@app.post("/api/series/{sid}/chapters")
def api_chapter_create(sid: str, body: ChapterCreate):
    created = _create_chapters(
        sid,
        body.text,
        number=body.number,
        title=body.title,
        split=body.split,
        first_line_is_title=body.first_line_is_title,
        translated=body.translated,
    )
    return {"created": [c.id for c in created]}


@app.post("/api/series/{sid}/chapters/import")
async def api_chapter_import(
    sid: str,
    files: list[UploadFile] = File(...),
    split: bool = Form(False),
    first_line_is_title: bool = Form(False),
    translated: bool = Form(False),
):
    cfg = store.get_series(sid)
    created, skipped = [], []
    for f in sorted(files, key=lambda x: (guess_number(x.filename or "") or 0, x.filename or "")):
        data = await f.read()
        text = decode_bytes(data, "vi" if translated else cfg.source_lang)
        number = None if split else guess_number(f.filename or "")
        try:
            made = _create_chapters(
                sid,
                text,
                number=number,
                title="",
                split=split,
                first_line_is_title=first_line_is_title,
                translated=translated,
            )
            created += [c.id for c in made]
        except Conflict as e:
            if translated:
                # bản Việt có sẵn phải vào đúng số chương: trùng thì bỏ qua, không ghi đè, không tự đổi số
                skipped.append(f"{f.filename}: {e}, bỏ qua để không ghi đè")
                continue
            # trùng số chương theo tên file → để hệ thống tự đánh số tiếp theo
            made = _create_chapters(
                sid, text, number=None, title="", split=split, first_line_is_title=first_line_is_title
            )
            created += [c.id for c in made]
        except BadRequest as e:
            skipped.append(f"{f.filename}: {e}")
    return {"created": created, "skipped": skipped}




@app.get("/api/series/{sid}/images/{name}")
def api_image(sid: str, name: str):
    """Ảnh minh họa của bộ truyện (tên theo nội dung nên cho trình duyệt nhớ lâu)."""
    return FileResponse(store.image_path(sid, name), headers={"Cache-Control": "public, max-age=31536000, immutable"})

# ---------- nhập EPUB ----------
async def _read_epub_upload(file: UploadFile):
    data = await file.read()
    try:
        return read_epub(data)
    except EpubError as e:
        raise BadRequest(str(e))


@app.post("/api/series/{sid}/epub/preview")
async def api_epub_preview(sid: str, file: UploadFile = File(...)):
    """Đọc EPUB, trả danh sách các phần theo thứ tự đọc để người dùng chọn và đánh số trước khi nhập."""
    store.get_series(sid)
    secs = await _read_epub_upload(file)
    return {
        "sections": [
            {
                "index": i,
                "title": s.title,
                "paragraphs": len(s.paragraphs),
                "images": len(s.images),
                "chars": sum(len(p) for p in s.paragraphs),
                "preview": (s.paragraphs[0][:160] if s.paragraphs else ""),
                "number": epub_number(s.title),
                "suggested": looks_like_chapter(s),
                "kind": section_kind(s),
            }
            for i, s in enumerate(secs)
        ]
    }


@app.post("/api/series/{sid}/epub/import")
async def api_epub_import(
    sid: str,
    file: UploadFile = File(...),
    items: str = Form(...),          # JSON: [{"index": 3, "number": 12, "title": "..."}]
    translated: bool = Form(False),
):
    store.get_series(sid)
    try:
        sel = json.loads(items)
        assert isinstance(sel, list)
    except (ValueError, AssertionError):
        raise BadRequest("Danh sách phần cần nhập không hợp lệ")
    data = await file.read()
    try:
        secs = read_epub(data)
    except EpubError as e:
        raise BadRequest(str(e))
    # ảnh của các phần được chọn: lưu vào images/ rồi thay bằng {"img": tên tệp} đúng vị trí
    wanted: set[str] = set()
    for it in sel:
        try:
            wanted.update(secs[int(it["index"])].images)
        except (KeyError, TypeError, ValueError, IndexError):
            pass
    try:
        img_bytes = read_images(data, wanted)
    except EpubError as e:
        raise BadRequest(str(e))
    saved = {p: store.save_image(sid, b, p.rsplit(".", 1)[-1]) for p, b in img_bytes.items()}
    created, skipped = [], []
    for it in sel:
        try:
            i, num = int(it["index"]), round(float(it["number"]), 2)
        except (KeyError, TypeError, ValueError):
            raise BadRequest("Mỗi phần cần có số thứ tự và số chương")
        if not 0 <= i < len(secs):
            raise BadRequest("Phần được chọn không có trong file")
        s = secs[i]
        title = str(it.get("title", s.title) or "").strip()
        name = title or f"Phần {i + 1}"
        blocks = [v if k == "text" else {"img": saved[v]} for k, v in s.blocks if k == "text" or v in saved]
        if not blocks:
            skipped.append(f"{name}: không có nội dung")
            continue
        try:
            ch = store.create_chapter(sid, num, title, blocks, translated=translated)
            created.append(ch.id)
        except Conflict as e:
            skipped.append(f"{name}: {e}, bỏ qua để không ghi đè")
        except BadRequest as e:
            skipped.append(f"{name}: {e}")
    return {"created": created, "skipped": skipped}

@app.get("/api/series/{sid}/chapters/{cid}")
def api_chapter(sid: str, cid: str):
    ch = store.get_chapter(sid, cid)
    refresh_term_warnings(ch, store.get_glossary(sid), store.get_series(sid).source_lang)
    if ch.kind == "manga":   # chương dịch trước khi có bộ kiểm tra vẫn hiện cờ chính tả (chỉ tính khi đọc, không ghi)
        from .manga_quality import refresh_spelling, known_words
        refresh_spelling(ch, known_words(store.get_glossary(sid), store.get_characters(sid)))
        # Cảnh báo "khung lệch" cũ có thể do khung rác/khung ẩn (quy tắc cũ): tính lại theo quy tắc hiện tại, không ghi.
        from .manga import box_warning, BOX_WARNING
        for page in ch.pages:
            if BOX_WARNING in page.error:
                rest = page.error.replace(BOX_WARNING, '').strip()
                page.error = ' '.join(x for x in (box_warning(page.bubbles), rest) if x)
    return ch


@app.patch("/api/series/{sid}/chapters/{cid}")
def api_chapter_patch(sid: str, cid: str, body: ChapterPatch):
    if body.number is not None and float(body.number) != float(cid):
        raise BadRequest("Đổi số chương chưa được hỗ trợ")

    def fn(c: Chapter) -> None:
        if body.title_src is not None:
            c.title_src = body.title_src
        if body.title_vi is not None:
            c.title_vi = body.title_vi
        if body.summary is not None:
            c.summary = body.summary.strip()

    return store.update_chapter(sid, cid, fn)


@app.patch("/api/series/{sid}/chapters/{cid}/paragraphs/{idx}")
def api_paragraph_edit(sid: str, cid: str, idx: int, body: ParagraphEdit):
    """Sửa tay một đoạn dịch (idx 0 = tiêu đề). Để trống = đánh dấu chưa dịch để dịch lại."""

    def fn(c: Chapter) -> None:
        if idx == 0:
            c.title_vi = body.vi.strip()
            c.title_edited = bool(c.title_vi)
        elif 1 <= idx <= len(c.paragraphs):
            p = c.paragraphs[idx - 1]
            if p.img:
                raise BadRequest("Đây là ảnh minh họa, không có chữ để sửa")
            p.vi = body.vi.strip() or None
            p.edited = p.vi is not None
        else:
            raise BadRequest("Số đoạn không hợp lệ")
        c.status = "done" if not pending_items(c) else "partial"
        refresh_term_warnings(c, store.get_glossary(sid), store.get_series(sid).source_lang)

    return store.update_chapter(sid, cid, fn)


@app.delete("/api/series/{sid}/chapters/{cid}")
def api_chapter_delete(sid: str, cid: str):
    store.delete_chapter(sid, cid)
    return {"ok": True}


@app.post("/api/series/{sid}/chapters/delete")
def api_chapters_delete(sid: str, body: dict):
    """Xóa nhiều chương một lần. Từ chối khi bộ truyện đang có tác vụ chạy (tránh xóa chương đang dịch/quét)."""
    ids = body.get("ids")
    if not isinstance(ids, list) or not ids:
        raise BadRequest("Chưa chọn chương nào")
    if jobs.active_for(sid):
        raise Conflict("Bộ truyện đang có tác vụ dịch/quét chạy. Hãy đợi xong hoặc hủy trước khi xóa.")
    known = {m.id for m in store.list_chapters(sid)}
    deleted, missing = [], []
    for cid in ids:
        cid = str(cid)
        if cid in known:
            store.delete_chapter(sid, cid)
            deleted.append(cid)
        else:
            missing.append(cid)
    return {"deleted": deleted, "missing": missing}


@app.post("/api/series/{sid}/chapters/{cid}/suggest-terms")
async def api_suggest_terms(sid: str, cid: str):
    cfg = store.get_series(sid)
    _ensure_provider_ready(cfg)
    return {"suggestions": await suggest_terms(store, sid, cid)}


@app.post("/api/series/{sid}/learn")
async def api_learn(sid: str, body: LearnRequest):
    """Phân tích bản dịch mẫu của nhóm dịch → đề xuất văn phong, xưng hô, thuật ngữ, nhân vật (chưa lưu)."""
    cfg = store.get_series(sid)
    if body.vi_chapter_ids and not body.vi_text.strip():
        from .translator import learn_sample
        vi, src = learn_sample(store, sid, body.vi_chapter_ids)
        _ensure_provider_ready(cfg)
        result = await learn_from_reference(store, sid, vi, src)
        # cho người dùng biết mẫu thực sự đã gửi: bao nhiêu ký tự, có kèm bản gốc không
        result["sample"] = {"chapters": len(set(body.vi_chapter_ids)), "vi_chars": len(vi), "src_chars": len(src)}
        return result
    if not body.vi_text.strip():
        raise BadRequest("Cần dán bản dịch mẫu")
    _ensure_provider_ready(cfg)
    src = body.src_text
    if not src.strip() and body.chapter_id:
        ch = store.get_chapter(sid, body.chapter_id)
        src = "\n".join(([ch.title_src] if ch.title_src else []) + [p.src for p in ch.paragraphs])
    return await learn_from_reference(store, sid, body.vi_text, src)


@app.get("/api/series/{sid}/chapters/{cid}/prompt-preview")
def api_prompt_preview(sid: str, cid: str):
    """Xem chính xác prompt sẽ gửi cho mô hình (chunk đầu tiên) để chỉnh văn phong/thuật ngữ."""
    ch = store.get_chapter(sid, cid)
    ctx = load_context(store, sid, ch)
    items = pending_items(ch)
    if not items:  # đã dịch xong → xem như dịch lại từ đầu
        items = ([(0, ch.title_src)] if ch.title_src else []) + [
            (i, p.src) for i, p in enumerate(ch.paragraphs, start=1) if p.src
        ]
    chunks = chunk_items(items, chunk_size(ctx.cfg))
    first = chunks[0] if chunks else []
    return {
        "system": ctx.system,
        "user": build_chunk_prompt(ctx, first, []) if first else "",
        "chunk_count": len(chunks),
        "chunk_chars": chunk_size(ctx.cfg),
        "approx_input_chars": len(ctx.system) + sum(len(t) for _, t in first),
    }





# ---------- tiến độ đọc (đồng bộ giữa điện thoại và máy tính) ----------
@app.get("/api/desk/usage")
def desk_usage(request:Request,days:int=Query(30,ge=1,le=365)):
    if not is_local(request):raise HTTPException(403,READER_ONLY_MSG)
    from .usage_metrics import report
    return report(store.root,days)


@app.get("/api/desk/backups")
def desk_backups(request:Request):
    if not is_local(request):raise HTTPException(403,READER_ONLY_MSG)
    from . import library_vault as vault
    return {'snapshots':vault.index(store),'daily':vault.automatic(store),'busy':vault.LOCK.locked()}


@app.post("/api/desk/backups")
def desk_backup_action(body:dict,request:Request):
    if not is_local(request):raise HTTPException(403,READER_ONLY_MSG)
    from . import library_vault as vault
    from .storage import _atomic_write,_dump
    action=body.get('action')
    if action=='preference' and type(body.get('daily'))==bool:
        _atomic_write(vault.base(store)/'preferences.json',_dump({'daily':body['daily']}))
        return {'daily':body['daily']}
    if any(jobs.active_for(s.id) for s in store.list_series()):
        raise Conflict('Đợi tác vụ hiện tại kết thúc trước khi sao lưu hoặc phục hồi.')
    try:
        if action in ('create','daily'):
            return {'snapshot':vault.snapshot(store,auto=action=='daily')}
        if action=='restore':
            return vault.restore_copy(store,str(body.get('snapshot','')),str(body.get('series','')))
    except OSError as exc:
        raise BadRequest('Không đọc hoặc ghi được bản sao. Kiểm tra dung lượng và quyền truy cập.') from exc
    except ValueError as exc:
        raise BadRequest('Dữ liệu trong bản sao không hợp lệ.') from exc
    raise BadRequest('Thao tác sao lưu không hợp lệ.')


@app.get("/api/reading")
def api_reading_all():
    """Tiến độ đọc của mọi bộ (cho trang chủ)."""
    return {s.id: store.get_reading(s.id) for s in store.list_series()}


@app.get("/api/series/{sid}/reading")
def api_reading(sid: str):
    return store.get_reading(sid)


@app.patch("/api/series/{sid}/reading")
def api_reading_patch(sid: str, body: dict):
    """Cập nhật từng phần: {"bookmark": {...} | null, "last": {...}, "pos": {cid: đoạn}}.
    "last" chỉ ghi đè khi mới hơn (so theo trường "at") để hai máy không giành nhau."""
    def stamp(value):
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise BadRequest("Thời điểm đọc không hợp lệ")
        if not math.isfinite(value) or value < 0:
            raise BadRequest("Thời điểm đọc không hợp lệ")
        return value

    # Compare the time of the action, not the time an offline device finally reconnects.
    # One process lock covers read/modify/write across the API's worker threads.
    with store.reading_lock:
        r = store.get_reading(sid)
        received = time.time() * 1000
        if 'annotations' in body:
            changes=body['annotations']
            if not isinstance(changes,dict) or len(changes)>100:raise BadRequest('Mỗi lần gửi tối đa 100 ghi chú')
            for aid,patch in changes.items():
                if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',aid) or not isinstance(patch,dict):raise BadRequest('Ghi chú không hợp lệ')
                at=stamp(patch.get('updated_at',received));old=r.annotations.get(aid)
                if old and (at<old.updated_at or at==old.updated_at and old.deleted and not patch.get('deleted')):continue
                try:item=ReaderAnnotation(**{**(old.model_dump() if old else {}),**patch,'updated_at':at})
                except ValueError:raise BadRequest('Nội dung hoặc vị trí ghi chú không hợp lệ')
                if not item.deleted:store.get_chapter(sid,item.cid)
                r.annotations[aid]=item
            if len(r.annotations)>10000:raise BadRequest('Sổ tay đã đạt 10.000 mục')
        if 'library' in body:
            at=stamp(body.get('library_at',received))
            if not isinstance(body['library'],dict):raise BadRequest('Trạng thái thư viện không hợp lệ')
            if at>=r.library_at:
                try:r.library=LibraryState(**{**r.library.model_dump(),**body['library']})
                except ValueError:raise BadRequest('Trạng thái thư viện không hợp lệ')
                r.library_at=at
        if "bookmark" in body:
            at = stamp(body.get("bookmark_at", received))
            if at >= r.bookmark_at:
                b = body["bookmark"]
                if b is not None and (not isinstance(b, dict) or "cid" not in b):
                    raise BadRequest("Đánh dấu không hợp lệ")
                r.bookmark = None if b is None else Bookmark(cid=str(b["cid"]), para=int(b.get("para", 0)))
                r.bookmark_at = at
        if isinstance(body.get("last"), dict):
            new = body["last"]
            if not r.last or stamp(new.get("at", 0)) >= stamp(r.last.get("at", 0)):
                r.last = new
        if isinstance(body.get("pos"), dict):
            offsets = body.get("offsets", {})
            if not isinstance(offsets, dict):
                raise BadRequest("Vị trí đọc không hợp lệ")
            times = body.get("pos_at", {})
            if not isinstance(times, dict):
                raise BadRequest("Thời điểm đọc không hợp lệ")
            for cid, para in body["pos"].items():
                at = stamp(times.get(cid, received))
                if at >= r.pos_at.get(str(cid), 0):
                    offset = offsets.get(cid, 0)
                    if type(offset) is not int or not 0 <= offset <= 10000000:
                        raise BadRequest("Vị trí trong đoạn không hợp lệ")
                    r.offsets[str(cid)] = offset
                    r.pos[str(cid)] = int(para)
                    r.pos_at[str(cid)] = at
        store.save_reading(sid, r)
        return r

# ---------- từ mới xuất hiện lần đầu ----------
@app.get("/api/series/{sid}/new-terms")
def api_new_terms(sid: str):
    items = reconcile_pending(store, sid, store.get_new_terms(sid))
    order = {"pending": 0, "accepted": 1, "dismissed": 2}
    items.sort(key=lambda n: (order[n.status], float(n.first_ch or 0)))
    return items


def _find_new_term(sid: str, tid: str):
    items = store.get_new_terms(sid)
    n = next((x for x in items if x.id == tid), None)
    if not n:
        raise NotFound("Không có từ này")
    return items, n


@app.post("/api/series/{sid}/new-terms/{tid}/accept")
def api_new_term_accept(sid: str, tid: str, body: NewTermAccept):
    """Chốt cách dịch: thêm vào thuật ngữ (bắt buộc); nếu khác bản đã dùng thì sửa trong các chương đã dịch."""
    items, n = _find_new_term(sid, tid)
    target = body.target.strip()
    if not target:
        raise BadRequest("Cách dịch không được để trống")
    store.add_glossary(sid, [GlossaryEntry(source=n.source, target=target, kind=n.kind, note=n.note, locked=True)])
    replaced = 0
    if body.apply and n.used and n.used != target:
        for cid in n.chapters:
            try:
                ch = store.get_chapter(sid, cid)
            except NotFound:
                continue
            count = sum((p.vi or "").count(n.used) for p in ch.paragraphs) + (ch.title_vi or "").count(n.used)
            if not count:
                continue

            def fix(c, used=n.used):
                for p in c.paragraphs:
                    if p.vi and used in p.vi:
                        p.vi = p.vi.replace(used, target)
                if c.title_vi and used in c.title_vi:
                    c.title_vi = c.title_vi.replace(used, target)

            store.update_chapter(sid, cid, fix)
            replaced += count
    n.status = "accepted"
    n.used = n.used or target
    store.save_new_terms(sid, items)
    if n.kind == "name":
        charlist.rename_from_term(store, sid, n.source, target)
    return {"term": n, "replaced": replaced}


@app.post("/api/series/{sid}/replace")
def api_replace(sid: str, body: ReplaceRequest):
    """Tìm & thay thế trong bản dịch tiếng Việt của mọi chương. apply=False: chỉ đếm và trả ví dụ."""
    find = body.find.strip()
    if not find:
        raise BadRequest("Chưa nhập chữ cần tìm")
    if body.apply and jobs.active_for(sid):
        raise Conflict("Đang có tác vụ dịch chạy cho bộ này, đợi xong rồi thay")
    pat = re.escape(find)
    if body.whole_word:
        pat = r"(?<!\w)" + pat + r"(?!\w)"
    rx = re.compile(pat, 0 if body.match_case else re.IGNORECASE)
    out, total = [], 0
    for m in store.list_chapters(sid):
        ch = store.get_chapter(sid, m.id)
        texts = [ch.title_vi or ""] + [p.vi or "" for p in ch.paragraphs]
        count = sum(len(rx.findall(t)) for t in texts)
        if not count:
            continue
        hit = next(t for t in texts if rx.search(t))
        k = rx.search(hit)
        sample = ("…" if k.start() > 40 else "") + hit[max(0, k.start() - 40):k.end() + 40] + ("…" if k.end() + 40 < len(hit) else "")
        out.append({"id": m.id, "label": m.label, "count": count, "sample": sample})
        total += count
        if body.apply:
            def fix(c):
                if c.title_vi and rx.search(c.title_vi):
                    c.title_vi = rx.sub(lambda _: body.replace, c.title_vi)
                    c.title_edited = True
                for p in c.paragraphs:
                    if p.vi and rx.search(p.vi):
                        p.vi = rx.sub(lambda _: body.replace, p.vi)
                        p.edited = True   # giữ lại khi "Dịch lại từ đầu"

            store.update_chapter(sid, m.id, fix)
    return {"total": total, "chapters": out, "applied": body.apply}


@app.post("/api/series/{sid}/new-terms/{tid}/dismiss")
def api_new_term_dismiss(sid: str, tid: str):
    items, n = _find_new_term(sid, tid)
    n.status = "dismissed"
    store.save_new_terms(sid, items)
    return n

# ---------- đồ thị tri thức ----------
@app.get("/api/series/{sid}/graph")
def api_graph(sid: str):
    g = store.get_graph(sid)
    from .graph import translated_chapters

    done = [c.id for c in translated_chapters(store, sid)]
    return {**g.model_dump(), "translated_ids": done}


@app.post("/api/series/{sid}/graph/build")
async def api_graph_build(sid: str, body: GraphBuildRequest):  # async: tác vụ nền cần vòng lặp sự kiện
    cfg = store.get_series(sid)
    if jobs.active_for(sid):
        raise Conflict('Bộ truyện đang có tác vụ chạy. Đợi xong rồi quét Knowledge graph.')
    _ensure_provider_ready(cfg)
    from .graph import translated_chapters

    ids = [c.id for c in translated_chapters(store, sid, body.chapter_ids)]
    if not ids:
        raise BadRequest("Chưa có chương nào dịch xong để dựng đồ thị")
    if body.rebuild:
        g = store.get_graph(sid)
        # giữ mọi thứ đã sửa tay, kể cả nhân vật mà một quan hệ đã sửa tay đang trỏ tới
        rels = [r for r in g.relations if r.locked]
        keep_ids = {e.id for e in g.entities if e.locked} | {x for r in rels for x in (r.a, r.b)}
        g.entities = [e for e in g.entities if e.id in keep_ids]
        g.relations = rels
        g.built_through = []
        if not g.style_locked:
            g.style = ""
        store.save_graph(sid, g)
    try:
        job = jobs.start_graph(sid, ids)
    except RuntimeError as e:
        raise Conflict(str(e))
    return job.public()


def _graph_patch(obj, patch: dict, allowed: set[str]):
    for k, v in patch.items():
        if k in allowed:
            setattr(obj, k, v)
    obj.locked = True   # đã sửa tay → lần quét sau không ghi đè


@app.post("/api/series/{sid}/graph/entities")
def api_graph_entity_add(sid: str, body: GraphEntity):
    g = store.get_graph(sid)
    body.locked = True
    g.entities.append(body)
    store.save_graph(sid, g)
    return body


@app.patch("/api/series/{sid}/graph/entities/{eid}")
def api_graph_entity_edit(sid: str, eid: str, patch: dict):
    g = store.get_graph(sid)
    e = next((x for x in g.entities if x.id == eid), None)
    if not e:
        raise NotFound("Không có thực thể này")
    data = GraphEntity(**{**e.model_dump(), **{k: v for k, v in patch.items() if k != "id"}})
    _graph_patch(e, data.model_dump(), {"name_vi", "names_src", "aliases_vi", "kind", "description"})
    store.save_graph(sid, g)
    return e


@app.delete("/api/series/{sid}/graph/entities/{eid}")
def api_graph_entity_delete(sid: str, eid: str):
    g = store.get_graph(sid)
    g.entities = [x for x in g.entities if x.id != eid]
    g.relations = [r for r in g.relations if eid not in (r.a, r.b)]
    store.save_graph(sid, g)
    return {"ok": True}


@app.post("/api/series/{sid}/graph/relations")
def api_graph_relation_add(sid: str, body: GraphRelation):
    g = store.get_graph(sid)
    ids = {e.id for e in g.entities}
    if body.a not in ids or body.b not in ids or body.a == body.b:
        raise BadRequest("Chọn hai nhân vật khác nhau có trong đồ thị")
    if any({r.a, r.b} == {body.a, body.b} for r in g.relations):
        raise Conflict("Hai nhân vật này đã có quan hệ, hãy sửa quan hệ đó")
    body.locked = True
    g.relations.append(body)
    store.save_graph(sid, g)
    return body


@app.patch("/api/series/{sid}/graph/relations/{rid}")
def api_graph_relation_edit(sid: str, rid: str, patch: dict):
    g = store.get_graph(sid)
    r = next((x for x in g.relations if x.id == rid), None)
    if not r:
        raise NotFound("Không có quan hệ này")
    data = GraphRelation(**{**r.model_dump(), **{k: v for k, v in patch.items() if k not in ("id", "a", "b")}})
    _graph_patch(r, data.model_dump(), {"kind", "a_self", "a_calls_b", "b_self", "b_calls_a", "note"})
    store.save_graph(sid, g)
    return r


@app.delete("/api/series/{sid}/graph/relations/{rid}")
def api_graph_relation_delete(sid: str, rid: str):
    g = store.get_graph(sid)
    g.relations = [x for x in g.relations if x.id != rid]
    store.save_graph(sid, g)
    return {"ok": True}


@app.put("/api/series/{sid}/graph/style")
def api_graph_style(sid: str, body: dict):
    g = store.get_graph(sid)
    g.style = str(body.get("style", "")).strip()
    g.style_locked = bool(g.style)   # để trống = cho lần quét sau tự viết lại
    store.save_graph(sid, g)
    return {"style": g.style, "style_locked": g.style_locked}

# ---------- dịch ----------
def _ensure_provider_ready(cfg: SeriesConfig) -> None:
    p = get_provider(cfg.provider)
    if not p.configured():
        raise BadRequest(
            f"Provider '{p.label}' chưa được cấu hình. Thêm API key vào file .env rồi khởi động lại server."
        )
    if cfg.provider != "mock" and not cfg.model.strip():
        raise BadRequest("Bộ truyện chưa chọn model. Vào tab Cài đặt để nhập tên model.")


@app.get("/api/series/{sid}/translation-memory")
def api_memory(sid:str):
    from .translation_memory import preferences
    return preferences(store,sid)


@app.post("/api/series/{sid}/translation-memory")
def api_change_memory(sid:str,body:dict):
    from .translation_memory import change
    if jobs.active_for(sid):raise Conflict('Đợi tác vụ đang chạy kết thúc.')
    return change(store,sid,body)


@app.post("/api/series/{sid}/estimate-translation")
def api_translation_estimate(sid:str, body:TranslateRequest):
    from .translation_estimate import estimate
    return estimate(store,sid,body)


@app.post("/api/series/{sid}/chapters/{cid}/editor-review")
async def api_edit_review(sid:str,cid:str,body:dict):
    from .translation_editor import selected
    if jobs.active_for(sid):raise Conflict('Đợi tác vụ đang chạy kết thúc.')
    _ensure_provider_ready(store.get_series(sid))
    return await selected(store,sid,cid,body)


@app.get("/api/series/{sid}/translation-quality")
def api_translation_quality(sid: str):
    from .translation_review import scan
    return scan(store, sid)


@app.get("/api/series/{sid}/chapters/{cid}/comparison")
def api_translation_comparison(sid: str, cid: str):
    from .translation_review import inspect
    from .translation_draft import versions
    with store.chapter_lock:
        history=versions(store,sid,cid)
        return {**inspect(store, sid, cid), 'has_backup': bool(history),'versions':history}


@app.get("/api/series/{sid}/chapters/{cid}/translation-history/{version}")
def api_history_preview(sid: str, cid: str, version: str, request: Request):
    if not is_local(request):raise HTTPException(403,READER_ONLY_MSG)
    from .translation_draft import compare_history
    return compare_history(store,sid,cid,version)


@app.post("/api/series/{sid}/chapters/{cid}/suggest-translation")
async def api_translation_suggestions(sid: str, cid: str, body: dict):
    from .translation_review import suggest
    if jobs.active_for(sid):
        raise Conflict("Đợi tác vụ đang chạy kết thúc.")
    _ensure_provider_ready(store.get_series(sid))
    return await suggest(store, sid, cid, body)


@app.post("/api/series/{sid}/chapters/{cid}/approve-translation")
def api_approve_translation(sid: str, cid: str, body: dict):
    from .translation_review import approve
    if jobs.active_for(sid):
        raise Conflict("Đợi tác vụ đang chạy kết thúc.")
    return approve(store, sid, cid, body)


@app.post("/api/series/{sid}/chapters/{cid}/restore-translation")
def api_restore_translation(sid: str, cid: str, body: dict):
    from .translation_draft import restore
    if jobs.active_for(sid):
        raise Conflict("Đợi tác vụ đang chạy kết thúc.")
    restore(store, sid, cid, expected=body.get("revision") or "", version=body.get("version"))
    return {"ok": True}


@app.post("/api/series/{sid}/translate")
async def api_translate(sid: str, body: TranslateRequest):
    cfg = store.get_series(sid)
    if (body.repair_only or body.propose_only) and (body.force or not body.chapter_ids):
        raise BadRequest("Sửa thuật ngữ cần chọn chương và không dùng dịch lại từ đầu")
    _ensure_provider_ready(cfg)
    metas = store.list_chapters(sid)
    if body.chapter_ids:
        known = {m.id for m in metas}
        ids = [store.chapter_id(float(c)) for c in body.chapter_ids]
        missing = [c for c in ids if c not in known]
        if missing:
            raise NotFound(f"Không có chương: {', '.join(missing)}")
        ids = sorted(set(ids), key=float)
    else:
        if body.force:
            raise BadRequest("Dịch lại toàn bộ cần chỉ rõ danh sách chương")
        ids = [m.id for m in metas if m.status != "done"]
    if not ids:
        raise BadRequest("Không có chương nào cần dịch")
    try:
        job = jobs.start(sid, ids, body.force, body.keep_edited, repair_only=body.repair_only, propose_only=body.propose_only, polish=body.polish)
    except RuntimeError as e:
        raise Conflict(str(e))
    return job.public()


@app.get("/api/series/{sid}/job")
def api_active_job(sid: str):
    j = jobs.active_for(sid)
    return j.public() if j else None


@app.get("/api/jobs/{job_id}")
def api_job(job_id: str):
    j = jobs.get(job_id)
    if not j:
        raise NotFound("Không có tác vụ này")
    return j.public()


@app.post("/api/jobs/{job_id}/cancel")
def api_job_cancel(job_id: str):
    j = jobs.cancel(job_id)
    if not j:
        raise NotFound("Không có tác vụ này")
    return j.public()


# ---------- xuất ----------
@app.get("/api/series/{sid}/export")
def api_export(
    sid: str,
    start: Optional[int] = Query(None),
    end: Optional[int] = Query(None),
    mode: str = Query("vi", pattern="^(vi|bilingual)$"),
):
    cfg = store.get_series(sid)
    out: list[str] = []
    for m in store.list_chapters(sid):
        if (start is not None and m.number < start) or (end is not None and m.number > end):
            continue
        ch = store.get_chapter(sid, m.id)
        out.append(ch.label + "\n")
        for p in ch.paragraphs:
            if p.img:
                out.append("[Tranh minh họa]")
                continue
            if mode == "bilingual":
                out.append(p.src)
            out.append(p.vi if p.vi else (f"[CHƯA DỊCH] {p.src}" if mode == "vi" else ""))
            if mode == "bilingual":
                out.append("")
        out.append("\n")
    text = "\n\n".join(out) if mode == "vi" else "\n".join(out)
    fname = quote(f"{cfg.id}.txt")
    return PlainTextResponse(
        text,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )


# ---------- giao diện ----------
SHELL_FILES = ("index.html", "app.js", "offline.js", "notebook.js", "volumes.js", "style.css", "manifest.webmanifest",
               "ui-shell.js", "ui-shell.css", "workspace.css", "sw.js", "reader-tools.js", "reader-tools.css", "translation-review.js", "lettering.js", "manga.js", "manga.css", "mangadex.js", "manga-files.js")


@app.get('/novel-importer-extension.zip', include_in_schema=False)
@app.get('/api/web-import/extension.zip', include_in_schema=False)
def download_importer_extension():
    return FileResponse(STATIC_DIR / 'novel-importer-extension.zip', media_type='application/zip',
                        filename='novel-importer-extension.zip', headers={'Cache-Control': 'no-cache'})


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    """sw.js kèm phiên bản tính từ nội dung giao diện: sửa app.js / style.css là điện thoại đã cài PWA
    tự nhận bản mới ở lần mở sau, không cần nhớ tăng số phiên bản bằng tay."""
    import hashlib

    h = hashlib.sha256()
    for name in SHELL_FILES:
        h.update((STATIC_DIR / name).read_bytes())
    src = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    src = re.sub(r"const SHELL = '[^']*';", f"const SHELL = 'nt-shell-{h.hexdigest()[:12]}';", src, count=1)
    return PlainTextResponse(src, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


class _RevalidatedStatic(StaticFiles):
    """File giao diện luôn hỏi lại server (ETag → 304 rẻ): tránh trình duyệt ghép bản JS cũ và mới."""
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers.setdefault("Cache-Control", "no-cache")
        return response


app.mount("/", _RevalidatedStatic(directory=STATIC_DIR, html=True), name="static")
