from .utils import Endpoint
from .tagdata_manager import TagDataManager
from .wildcards import WildcardLoader
from . import paths

from aiohttp import web
import csv
import io
import sqlite3
from . import catalog_worker, personal


# ===============================================
# エンドポイント
# ===============================================

# --- main タグファイルリストを取得 ---
@Endpoint.get("get_main_files")
async def get_main_files(req: web.Request):
    files = paths.tags_dir.glob("*.csv")
    filelist = [file.name for file in files if not file.stem.startswith("extra")]

    return web.json_response(filelist)

# --- extra タグファイルリストを取得 ---
@Endpoint.get("get_extra_files")
async def get_extra_files(req: web.Request):
    files = paths.tags_dir.glob("*.csv")
    filelist = [file.name for file in files if file.stem.startswith("extra")]

    return web.json_response(filelist)

# --- translate ファイルリストを取得 ---
@Endpoint.get("get_translate_files")
async def get_translate_files(req: web.Request):
    files = paths.translate_dir.glob("*.csv")
    filelist = [file.name for file in files]
    filelist = ["None"] + filelist
    
    return web.json_response(filelist)


# -----------------------------------------------
# On Change
# -----------------------------------------------

# --- Enable切り替え ---
@Endpoint.post("toggle_enable")
async def toggle_enble(req: web.Request):
    data = await req.json()
    value = data.get("value")

    await catalog_worker.run(TagDataManager.toggle_enable, value)

    return web.json_response({"status": "success"})


# --- Main CSV ---
@Endpoint.post("load_main")
async def load_main(req: web.Request):
    data = await req.json()
    filename = data.get("filename")

    try:
        await catalog_worker.run(TagDataManager.load_dictionary, "main", filename)
    except (ValueError, OSError, csv.Error, sqlite3.Error) as error:
        return web.json_response({"error": str(error)}, status=400)

    return web.json_response({"status": "success"})


# --- Extra CSV ---
@Endpoint.post("load_extra")
async def load_extra(req: web.Request):
    data = await req.json()
    filename = data.get("filename")

    try:
        await catalog_worker.run(TagDataManager.load_dictionary, "extra", filename)
    except (ValueError, OSError, csv.Error, sqlite3.Error) as error:
        return web.json_response({"error": str(error)}, status=400)

    return web.json_response({"status": "success"})


# --- Translate ---
@Endpoint.post("load_translate")
async def load_translate(req: web.Request):
    data = await req.json()
    filename = data.get("filename")

    try:
        await catalog_worker.run(TagDataManager.load_dictionary, "translate", filename)
    except (ValueError, OSError, csv.Error, sqlite3.Error) as error:
        return web.json_response({"error": str(error)}, status=400)

    return web.json_response({"status": "success"})


# --- Embeddings ---
@Endpoint.post("load_embeddings")
async def load_embeddings(req: web.Request):
    data = await req.json()
    value = data.get("value")
    
    def update():
        TagDataManager.enable_embeddings = value
        TagDataManager.load_embeddings()
    await catalog_worker.run(update)

    return web.json_response({"status": "success"})


# --- LoRA ---
@Endpoint.post("load_loras")
async def load_loras(req: web.Request):
    data = await req.json()
    value = data.get("value")

    def update():
        TagDataManager.enable_loras = value
        TagDataManager.load_loras()
    await catalog_worker.run(update)

    return web.json_response({"status": "success"})


# --- Wildcard ---
@Endpoint.post("load_wildcards")
async def load_wildcard(req: web.Request):
    data = await req.json()
    value = data.get("value")

    def update():
        TagDataManager.enable_wildcards = value
        TagDataManager.load_wildcards()
    await catalog_worker.run(update)

    return web.json_response({"status": "success"})


@Endpoint.get("tagcomplete/wildcards/list")
async def wildcard_list(req: web.Request):
    return web.json_response(await catalog_worker.run(WildcardLoader.get_wildcards_list))


@Endpoint.get("tagcomplete/wildcards/status")
async def wildcard_status(req: web.Request):
    status = await catalog_worker.run(WildcardLoader.get_status)
    return web.json_response({**status, "count": status["total_available"], "ready": True})


@Endpoint.post("tagcomplete/wildcards/refresh")
async def wildcard_refresh(req: web.Request):
    def refresh():
        WildcardLoader.refresh()
        if TagDataManager.enable and TagDataManager.enable_wildcards:
            TagDataManager.load_wildcards(refresh_loader=False)
        return WildcardLoader.get_status()
    return web.json_response({"status": "success", **await catalog_worker.run(refresh)})


# --- Suggestion Count設定 --- 
@Endpoint.post("set_suggestion_count")
async def set_suggestion_count(req: web.Request):
    data = await req.json()
    value = data.get("value")
    
    if type(value) is not int or not 0 <= value <= 200:
        return web.json_response({"error": "Invalid count"}, status=400)
    await catalog_worker.run(setattr, TagDataManager, "max_count", value)
    
    return web.json_response({"status": "success"})


# --- Restict Alias設定 ---
@Endpoint.post("set_restrict_alias")
async def set_restrict_alias(req: web.Request):
    data = await req.json()
    value = data.get("value")

    await catalog_worker.run(setattr, TagDataManager, "restrictAlias", value)
    
    return web.json_response({"status": "success"})


# --- 検索実行 ---
@Endpoint.post("search")
async def search(req: web.Request):
    data = await req.json()
    if not isinstance(data, dict):
        return web.json_response({"error": "Expected a search object"}, status=400)
    term = data.get("term")
    filters = data.get("filters")

    if not isinstance(term, str) or (filters is not None and
            (not isinstance(filters, list) or not all(isinstance(item, str) for item in filters))):
        return web.json_response({"error": "Invalid search term or filters"}, status=400)
    def search_catalog():
        results = TagDataManager.search(term, filters)
        for row in results:
            row["dictionary"] = TagDataManager.translate_filename
        return results
    results = await catalog_worker.run(search_catalog)

    return web.json_response(results)

@Endpoint.post("save_translation")
async def save_translation(req: web.Request):
    data = await req.json()
    tag, translation = data.get("tag"), data.get("translation")
    if (not isinstance(tag, str) or not 1 <= len(tag.strip()) <= 200
            or any(ord(char) < 32 for char in tag)
            or not isinstance(translation, str) or len(translation) > 2000
            or any(ord(char) < 32 for char in translation)):
        return web.json_response({"error": "Invalid tag or translation", "code": "invalid_translation"}, status=400)
    tag = tag.strip()
    def save():
        filename = TagDataManager.translate_filename
        if not filename or filename == "None":
            return web.json_response({"error": "Select a dictionary", "code": "translation_dictionary_required"}, status=400)
        if data.get("dictionary") != filename:
            return web.json_response({"error": "Dictionary changed", "code": "dictionary_changed"}, status=409)
        reset = data.get("reset") is True
        label = TagDataManager.base_translations.get(tag, "") if reset else translation.strip()
        personal.edit(filename, tag, None if reset else label)
        TagDataManager.translations[tag] = label
        if TagDataManager.conn:
            from .tagdata_manager import compact_tag
            with TagDataManager.conn:
                for table in TagDataManager.tables:
                    TagDataManager.conn.execute(
                        f"UPDATE {table}_tags SET translate=?, compactTranslate=? WHERE value=?",
                        (label, compact_tag(label), tag))
        return web.json_response({"tag": tag, "translation": label, "filename": filename})
    try:
        return await catalog_worker.run(save)
    except (OSError, sqlite3.Error) as error:
        return web.json_response({"error": str(error)}, status=503)


@Endpoint.get("dictionary_status")
async def dictionary_status(req):
    return await catalog_worker.run(lambda: web.json_response(TagDataManager.diagnostics))


@Endpoint.get("export_translations")
async def export_translations(req):
    def export():
        filename = TagDataManager.translate_filename
        if not filename or filename == "None":
            return web.json_response({"error": "Select a dictionary"}, status=400)
        stream = io.StringIO(newline="")
        csv.writer(stream).writerows(personal.overrides(filename).items())
        return web.Response(body=stream.getvalue().encode("utf-8-sig"), content_type="text/csv",
                            headers={"Content-Disposition": 'attachment; filename="tagforge-edits.csv"'})
    return await catalog_worker.run(export)
