"""Exercise the standalone routes and real tag database without starting ComfyUI."""
import asyncio
import importlib.util
import sys
import time
import types
import tempfile
from pathlib import Path

root = Path(__file__).parents[1]
package = types.ModuleType("yp_tagforge_test")
package.__path__ = [str(root / "py")]
sys.modules[package.__name__] = package

folder_paths = types.ModuleType("folder_paths")
folder_paths.get_filename_list = lambda _: []
test_user = tempfile.TemporaryDirectory()
folder_paths.get_user_directory = lambda: test_user.name
folder_paths.get_folder_paths = lambda _: []
sys.modules["folder_paths"] = folder_paths
routes = {}
utils = types.ModuleType(package.__name__ + ".utils")
class Endpoint:
    @classmethod
    def get(cls, name):
        return cls.post(name)
    @classmethod
    def post(cls, name):
        def register(fn):
            routes[name] = fn
            return fn
        return register
utils.Endpoint = Endpoint
sys.modules[utils.__name__] = utils

from yp_tagforge_test import endpoints, related
from yp_tagforge_test.tagdata_manager import TagDataManager as manager

class Request:
    def __init__(self, data): self.data = data
    async def json(self): return self.data

async def main():
    import json
    start = time.monotonic()
    print("Loading main tags...", flush=True)
    await endpoints.load_main(Request({"filename": "danbooru_e621_merged.csv"}))
    print("Loading extra tags...", flush=True)
    await endpoints.load_extra(Request({"filename": "extra-quality-tags.csv"}))
    print("Loading Russian translations...", flush=True)
    await endpoints.load_translate(Request({"filename": "Ru_translated.csv"}))
    print("Checking searches...", flush=True)
    alias = manager.conn.execute("SELECT translate FROM main_tags WHERE term='high_res' AND value='highres' AND site='danbooru'").fetchone()
    canonical = manager.conn.execute("SELECT translate FROM main_tags WHERE term='highres' AND value='highres' AND site='danbooru'").fetchone()
    assert alias and canonical and alias[0] == canonical[0] == "высокое разрешение"
    manager.apply_translate([["high_res", "stale alias label"]])
    alias = manager.conn.execute("SELECT translate FROM main_tags WHERE term='high_res' AND value='highres' AND site='danbooru'").fetchone()
    assert alias[0] == canonical[0], "alias dictionary rows must not override the canonical meaning"

    matches = manager.search("oversized", [])
    assert any(item["value"] == "oversized_clothes" and item["translate"] for item in matches)
    artists = manager.search("wlop", ["Artist"])
    assert artists and any(item["categoryName"] == "Artist" for item in artists)
    for query, expected in [("onbe", "on_bed"), ("onbed", "on_bed"), ("on bed", "on_bed"), ("blueeyes", "blue_eyes")]:
        found = manager.search(query, [])
        assert any(item["value"] == expected for item in found), (query, expected)
    assert any(item["value"] == "on_bed" for item in manager.search("onbe", ["General"]))
    manager.restrictAlias = True
    assert any(item["value"] == "blue_eyes" for item in manager.search("blueeyes", []))
    manager.restrictAlias = False
    result = await related.related(Request({"tag": "oversized_shirt"}))
    data = json.loads(result.text)
    assert data["results"][0]["value"] == "oversized_clothes"
    assert data["results"][0]["translate"].strip() == "одежда большого размера", "alias translations must not replace canonical Danbooru translations"
    assert data["translate"].strip() == "рубашка большого размера"
    assert round(data["results"][0]["similarity"] * 100, 2) == 31.81
    print("Standalone search, artists, Russian translations, related-tag route: passed", round(time.monotonic()-start, 2), "seconds")
    import tempfile
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as directory:
        dictionary = Path(directory) / "test.csv"
        dictionary.write_text("oversized_clothes,old\n", encoding="utf-8")
        with patch.object(endpoints.paths, "translate_dir", Path(directory)):
            await endpoints.load_translate(Request({"filename": "test.csv"}))
            assert (await endpoints.load_main(Request({"filename": "absent.csv"}))).status == 400
            assert manager.main_filename == "danbooru_e621_merged.csv"
            assert (await endpoints.search(Request({"term": None}))).status == 400
            assert (await endpoints.save_translation(Request({"dictionary": "wrong.csv", "tag": "shirt", "translation": "x"}))).status == 409
            response = await endpoints.save_translation(Request({"dictionary": "test.csv", "tag": "oversized_clothes", "translation": "просторная одежда"}))
            assert response.status == 200
            assert any(row["value"] == "oversized_clothes" for row in manager.search("просторная", []))
            response = await related.related(Request({"tag": "oversized_shirt"}))
            assert json.loads(response.text)["results"][0]["translate"] == "просторная одежда"
            await endpoints.load_translate(Request({"filename": "test.csv"}))
            assert any(row["value"] == "oversized_clothes" for row in manager.search("просторная", []))
            assert dictionary.read_text(encoding="utf-8") == "oversized_clothes,old\n"
            await endpoints.load_main(Request({"filename": "danbooru.csv"}))
            assert any(row["value"] == "oversized_clothes" for row in manager.search("просторная", []))
            assert "просторная" in (await endpoints.export_translations(Request({}))).text
            await endpoints.load_translate(Request({"filename": "None"}))
            await endpoints.load_translate(Request({"filename": "test.csv"}))
            assert any(row["value"] == "oversized_clothes" for row in manager.search("просторная", []))
            restored = await endpoints.save_translation(Request({"dictionary": "test.csv", "tag": "oversized_clothes",
                                                                  "translation": "", "reset": True}))
            assert json.loads(restored.text)["translation"] == "old"
            manager.translate_filename = "None"
            response = await endpoints.save_translation(Request({"tag": "shirt", "translation": "x"}))
            assert response.status == 400
    print("Translation editing: immediate search, related results, reload and invalid dictionaries passed")
    manager.close()

# The restricted Windows test environment cannot create asyncio's loopback
# socketpair. Drive these in-memory route coroutines directly instead.
async def inline(function, *args):
    return function(*args)
worker_run = endpoints.catalog_worker.run
endpoints.catalog_worker.run = inline
related.asyncio.to_thread = inline
coroutine = main()
try:
    coroutine.send(None)
except StopIteration:
    pass
else:
    raise AssertionError("Unexpected external await in in-memory smoke test")

endpoints.catalog_worker.run = worker_run

async def check_worker():
    started = time.monotonic()
    task = asyncio.create_task(endpoints.load_main(Request({"filename": "danbooru.csv"})))
    await asyncio.sleep(0.01)
    assert not task.done(), "cold load should yield to the server loop"
    first_tick = time.monotonic() - started
    assert (await task).status == 200
    print(f"Cold main CSV load: {time.monotonic()-started:.2f} s; first event-loop tick: {first_tick:.3f} s")
    assert (await endpoints.search(Request({"term": "solo"}))).status == 200
    await worker_run(manager.close)

asyncio.run(check_worker())
test_user.cleanup()
