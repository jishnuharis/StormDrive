"""Listing, search, timeline and storage views."""

from __future__ import annotations

from collections import Counter
import asyncio
from datetime import datetime, timedelta
from aiohttp import web
from dbthread import db as _db
from archive import backup_ages, backup_health
from cards import _source_bytes
from config import IST, OWNER_ID
from paths import normalize_path
from timeline import bounds_for
from store import now_ist_iso

from web.common import (
    SEARCH_LIMIT,
    MAX_QUERY,
    SORTS,
    _file_json,
    _bad,
    _matches_filter,
    _smallest_first,
    log,
    _by_type,
    _last_changed,
    _page_args,
    _safe_path,
    _folder_payload,
    listing,
)
from web.context import Context


def register(app: web.Application, ctx: Context) -> None:
    bot, store = ctx.bot, ctx.store

    async def folder(request):
        path = _safe_path(request.query.get("path", "Root"))
        if path is None:
            return _bad("Bad folder.")
        sort = request.query.get("sort", "newest")
        if sort not in SORTS:
            sort = "newest"
        offset, limit, chosen = _page_args(request.query)
        # Database work runs in a thread so a large folder does not stall the event loop.
        payload = await asyncio.to_thread(
            _folder_payload, store, path, sort, chosen, offset, limit)
        return web.json_response(payload)

    async def folders(_request):
        return web.json_response({"folders": sorted(await _db(store.all_folder_paths))})

    async def search(request):
        args = request.query
        q = args.get("q", "").strip()[:MAX_QUERY]
        offset, limit, chosen = _page_args(args)
        scope = _safe_path(args.get("folder")) if args.get("folder") else None
        if args.get("folder") and scope is None:
            return _bad("That folder does not exist.", 404)

        def number(key):
            try:
                return max(0, min(int(args.get(key, "0")), 10**12))
            except ValueError:
                return 0

        days, low, high = min(number("days"), 36500), number("min"), number("max")
        fav, shared = args.get("fav") == "1", args.get("shared") == "1"
        dup = args.get("dup") == "1"
        if not (q or fav or shared or dup or days or low or high):
            return web.json_response({"files": [], "folders": [], "total": 0, "has_more": False})
        since = (datetime.now(IST) - timedelta(days=days)).isoformat() if days else None
        now = now_ist_iso()
        records = await _db(store.search, q, folder=scope, since=since)
        if dup:  # same Telegram content stored more than once, anywhere in the drive
            seen = Counter(r.get("file_unique_id") for r in await _db(store.all_files))
            records = [r for r in records if r.get("file_unique_id") and seen[r["file_unique_id"]] > 1]
        if fav:
            records = [r for r in records if r.get("favourite")]
        if shared:
            records = [r for r in records if r.get("share_token")
                       and (not r.get("share_expires_at") or r["share_expires_at"] > now)]
        if low or high:  # a file of unknown size cannot match a size filter
            records = [r for r in records if r.get("file_size") is not None
                       and r["file_size"] >= low and (not high or r["file_size"] <= high)]
        # filter first, then cap, so filtered results are not lost beyond the cap
        matching = [f for f in map(_file_json, records) if _matches_filter(f["type"], chosen)][:SEARCH_LIMIT]
        folders = []
        if q and not offset and chosen == "all" and not (fav or shared or dup or days or low or high):
            for p in sorted(await _db(store.all_folder_paths)):
                name = p.rsplit("/", 1)[-1]
                if p != "Root" and q.lower() in name.lower() and (not scope or p.startswith(scope + "/")):
                    folders.append({"name": name, "path": p, "count": await _db(store.tree_file_count, p)})
        sort = request.query.get("sort")
        if sort == "alpha":
            matching.sort(key=lambda f: f["name"].lower())
        elif sort == "size":
            matching.sort(key=lambda f: f["size"] or 0, reverse=True)
        elif sort == "smallest":
            matching = _smallest_first(matching)
        elif sort == "type":
            matching = _by_type(matching)
        elif sort == "modified":
            matching = _last_changed(matching)
        elif sort == "oldest":
            matching.sort(key=lambda f: str(f.get("stored_at")))
        page = matching[offset:offset + limit]
        return web.json_response({"files": page, "folders": folders[:20], "total": len(matching),
                                  "has_more": offset + limit < len(matching), "offset": offset})

    async def thumb(request):
        rec = await _db(store.get_file, int(request.match_info["id"]))
        if rec is None or rec.get("deleted_at"):
            return web.Response(status=404)
        data = await _source_bytes(bot, rec)
        if data is None:  # the app shows its own type icon
            return web.Response(status=404)
        return web.Response(body=data, content_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=3600"})

    async def home(_request):
        count, size = await _db(store.totals)
        return web.json_response({
            "count": count, "size": size, "folder_count": len(await _db(store.all_folder_paths) - {"Root"}),
            "pins": await _db(store.pins), "folders": await _db(store.recent_folders, 6), "files": listing(await _db(store.recent, 9))})

    async def recent(_request):
        try:
            limit = min(max(int(_request.query.get("limit", 60)), 1), 600)
        except ValueError:
            limit = 60
        found = await _db(store.recent, limit + 1)
        return web.json_response({"files": listing(found[:limit]), "has_more": len(found) > limit})

    async def saved(_request):
        return web.json_response({"pins": await _db(store.pins), "files": listing(await _db(store.favourites))})

    async def duplicates(_request):
        return web.json_response({"groups": [
            [{**_file_json(r), "folder": r["folder"]} for r in g] for g in (await _db(store.duplicate_groups))[:50]]})

    async def timeline(_request):
        now = datetime.now(IST)
        quick = []
        for key in ("t", "w"):
            title, start, end = bounds_for(key, now)
            quick.append({"key": key, "label": title, "count": len(await _db(store.stored_between, start, end))})
        months = [{"key": f"m:{month}", "label": datetime.strptime(month, "%Y-%m").strftime("%B %Y"),
                   "count": count} for month, count in (await _db(store.stored_months))[:24]]
        return web.json_response({"quick": quick, "months": months})

    async def timeline_files(request):
        bounds = bounds_for(request.query.get("key", ""), datetime.now(IST))
        if bounds is None:
            return _bad("Unknown period.", 404)
        title, start, end = bounds
        offset, limit, chosen = _page_args(request.query)
        matching = [_file_json(r) for r in await _db(store.stored_between, start, end)]
        matching = [f for f in matching if _matches_filter(f["type"], chosen)]
        if request.query.get("sort") == "oldest":
            matching.sort(key=lambda f: str(f.get("stored_at")))
        elif request.query.get("sort") == "alpha":
            matching.sort(key=lambda f: f["name"].lower())
        elif request.query.get("sort") == "size":
            matching.sort(key=lambda f: f["size"] or 0, reverse=True)
        elif request.query.get("sort") == "smallest":
            matching = _smallest_first(matching)
        elif request.query.get("sort") == "modified":
            matching = _last_changed(matching)
        elif request.query.get("sort") == "type":
            matching = _by_type(matching)
        page = matching[offset:offset + limit]
        return web.json_response({"title": title, "files": page, "total": len(matching),
                                  "has_more": offset + limit < len(matching), "offset": offset})

    async def storage(request):
        path = _safe_path(request.query.get("path", "Root"))
        if path is None:
            return _bad("Bad folder.")
        folders = []
        for name in await _db(store.list_subfolders, path):
            child = normalize_path(f"{path}/{name}")
            folders.append({"name": name, "path": child, "size": await _db(store.tree_size, child),
                            "count": await _db(store.tree_file_count, child)})
        folders.sort(key=lambda f: f["size"], reverse=True)
        types = sorted((await _db(store.type_sizes, path)).items(), key=lambda kv: kv[1], reverse=True)
        return web.json_response({
            "path": path, "size": await _db(store.tree_size, path), "count": await _db(store.tree_file_count, path),
            "types": [{"type": t, "size": size} for t, size in types], "folders": folders,
        })

    async def largest_folders(_request):
        sizes = [{"path": p, "size": await _db(store.tree_size, p)} for p in await _db(store.all_folder_paths) if p != "Root"]
        return web.json_response({"folders": sorted(sizes, key=lambda f: -f["size"])[:10]})

    async def me(_request):  # the guard has already checked that this is the owner
        return web.json_response({"owner": True})

    async def me_photo(_request):
        try:
            photos = await bot.get_user_profile_photos(OWNER_ID, limit=1)
            if not photos.photos:
                return web.Response(status=404)
            picture = await photos.photos[0][-1].get_file()  # the last size is the largest
            data = bytes(await picture.download_as_bytearray())
        except Exception:
            log.warning("Could not load the profile photo", exc_info=True)
            return web.Response(status=404)
        return web.Response(body=data, content_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=3600"})

    async def size_history_api(request):
        try:
            days = int(request.query.get("days", "30"))
        except ValueError:
            return _bad("Bad period.")
        days = min(365, max(1, days))
        rows = await _db(store.size_history, days)
        return web.json_response({"days": [{"day": d, "bytes": b} for d, b in rows]})

    async def activity(_request):
        return web.json_response({
            "opened": listing(await _db(store.recently_opened)), "ended": await _db(store.ended_shares), "expired": await _db(store.expired_shares),
            "backups": [{"status": s, "age": a} for s, a in zip(backup_health(), backup_ages())]})

    app.router.add_get("/api/me", me)
    app.router.add_get("/api/me/photo", me_photo)
    app.router.add_get("/api/folder", folder)
    app.router.add_get("/api/folders", folders)
    app.router.add_get("/api/search", search)
    app.router.add_get("/api/thumb/{id:\\d+}", thumb)
    app.router.add_get("/api/timeline", timeline)
    app.router.add_get("/api/timeline/files", timeline_files)
    app.router.add_get("/api/storage", storage)
    app.router.add_get("/api/activity", activity)
    app.router.add_get("/api/size-history", size_history_api)
    app.router.add_get("/api/largest-folders", largest_folders)
    app.router.add_get("/api/home", home)
    app.router.add_get("/api/recent", recent)
    app.router.add_get("/api/saved", saved)
    app.router.add_get("/api/duplicates", duplicates)
