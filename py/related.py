import asyncio
from . import catalog_worker
import sqlite3
from aiohttp import web
from .utils import Endpoint
from .paths import root_dir
from .related_index import RelatedIndex
from .semantic_index import SemanticIndex
from .tagdata_manager import TagDataManager

index = RelatedIndex(root_dir / "data")
semantic_index = SemanticIndex(root_dir / "data")


def semantic_files():
    return [sig[0] for kind in ("main", "extra")
            if (sig := TagDataManager.signatures.get(kind)) and sig[0]]


@Endpoint.post("related")
async def related(request):
    data = await request.json()
    tag = data.get("tag")
    if not isinstance(tag, str) or not 1 <= len(tag) <= 200:
        return web.json_response({"error": "Неверный тег"}, status=400)
    try:
        limit = max(1, min(100, int(data.get("limit", 20))))
    except (ValueError, TypeError):
        return web.json_response({"error": "Неверный лимит"}, status=400)
    mode = data.get("mode", "statistical")
    if mode not in ("statistical", "semantic"):
        return web.json_response({"error": "Неверный режим подбора"}, status=400)
    source_sites = {}
    try:
        if mode == "semantic":
            files = await catalog_worker.run(semantic_files)
            source_sites, results = await asyncio.to_thread(
                semantic_index.search, tag, limit, files, TagDataManager.category_map)
            matched_tags = list(source_sites)
        else:
            alias_groups = await catalog_worker.run(TagDataManager.related_alias_groups, tag)
            matched_tags, results = await asyncio.to_thread(index.search_with_sources, tag, limit, alias_groups)
    except (OSError, ValueError, sqlite3.Error) as error:
        return web.json_response({"error": f"База связанных тегов недоступна: {error}"}, status=503)
    def translate_results():
        translations = {}
        if TagDataManager.conn:
            values = [*(matched_tags or [tag]), *[item["value"] for item in results]]
            placeholders = ",".join("?" for _ in values)
            if mode == "semantic":
                translations = {value: TagDataManager.translations.get(value, "") for value in values}
            else:
                translations = dict(TagDataManager.conn.execute(
                    f"SELECT value,translate FROM main_tags WHERE value IN ({placeholders}) "
                    "AND term=value AND site='danbooru' AND translate<>''", values))
            for item in results:
                item["dictionary"] = TagDataManager.translate_filename
                item["translate"] = translations.get(item["value"], "")
        return translations
    translations = await catalog_worker.run(translate_results)
    matched_tag = matched_tags[0] if len(matched_tags) == 1 else tag
    return web.json_response({
        "tag": tag, "matchedTag": matched_tag, "matchedTags": matched_tags,
        **({"sourceSites": source_sites} if mode == "semantic" else {}),
        "translate": translations.get(matched_tag, ""), "results": results,
    })
