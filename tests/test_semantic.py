import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path

root = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("semantic_index", root / "py/semantic_index.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class SemanticTests(unittest.TestCase):
    def test_active_catalog_aliases_and_dictionary_switch(self):
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)
            (data / "danbooru_tags.csv").write_text("tag,category,count,alias\n", encoding="utf-8")
            with sqlite3.connect(data / "wiki_links.sqlite3") as db:
                db.execute("CREATE TABLE wiki(tag TEXT PRIMARY KEY, targets BLOB, sources BLOB)")
                db.execute("CREATE TABLE overlaps(tag TEXT PRIMARY KEY, neighbors BLOB)")
            db.close()
            extra = data / "custom.csv"
            extra.write_text("aurora_project,42,8,polar_expedition\nexpedition_log,86,4,\n", encoding="utf-8")
            index = module.SemanticIndex(data)
            categories = {"42": {"site": "custom"}, "86": {"site": "custom"}}
            for query in ("aurora_project", "polar_expedition"):
                matched, rows = index.search(query, 20, [extra], categories)
                self.assertEqual(list(matched), ["aurora_project"])
                self.assertEqual([row["value"] for row in rows], ["expedition_log"])
            extra.write_text("aurora_project,42,8,\naurora_map,42,4,\n", encoding="utf-8")
            _, rows = index.search("aurora_project", 1, [extra], categories)
            self.assertEqual([row["value"] for row in rows], ["aurora_map"])
            self.assertEqual(index.search("polar_expedition", 20, [extra], categories), ({}, []))
            self.assertEqual(index.search("aurora_project", 20, [], categories), ({}, []))

    def test_character_identity_and_relationship_types(self):
        import json
        import zlib
        from contextlib import closing

        categories = {
            "0": {"categoryName": "General", "site": "danbooru"},
            "3": {"categoryName": "Copyright", "site": "danbooru"},
            "4": {"categoryName": "Character", "site": "danbooru"},
            "10": {"categoryName": "Copyright", "site": "e621"},
            "11": {"categoryName": "Character", "site": "e621"},
        }
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)
            (data / "danbooru_tags.csv").write_text(
                "tag,category,count,alias\nhero,4,10,hero_alias\ncollision,4,10,dan_alias\n", encoding="utf-8")
            extra = data / "custom.csv"
            extra.write_text(
                "hero_(summer),4,1,\npartner,4,30,\ncrossover,4,20,\ncastmate,4,50,\n"
                "stranger,4,99999,\nfrequent_peer,4,20,\nsleeves,0,100,\nhomonym,11,100,\ncollision,11,30,foreign_alias\n"
                "series,3,200,\nother_series,3,300,\nlocal_work,10,100,\n"
                "a_(local_work),11,23,\nb_(local_work),11,42,\n", encoding="utf-8")
            with closing(sqlite3.connect(data / "wiki_links.sqlite3")) as wiki, wiki:
                wiki.execute("CREATE TABLE wiki(tag TEXT PRIMARY KEY, targets BLOB, sources BLOB)")
                def page(name, forward, reverse):
                    wiki.execute("INSERT INTO wiki VALUES(?,?,?)", (name, *(
                        zlib.compress(json.dumps(dict.fromkeys(names, 76)).encode()) for names in (forward, reverse))))
                page("hero", ["partner", "sleeves", "homonym", "series"], ["crossover", "homonym"])
                page("sleeves", [], ["hero", "stranger"])
                page("homonym", ["partner"], [])
            with closing(sqlite3.connect(data / "character_links.sqlite3")) as graph, graph:
                graph.executescript("CREATE TABLE pages(name TEXT PRIMARY KEY, kind TEXT);"
                    "CREATE TABLE members(name TEXT, work TEXT); CREATE TABLE variants(name TEXT,other TEXT);")
                graph.executemany("INSERT INTO pages VALUES(?,?)", [
                    (name, "Character") for name in ("hero", "partner", "crossover", "homonym", "stranger")])
                graph.executemany("INSERT INTO pages VALUES(?,?)", [("sleeves", "General"), ("series", "Copyright")])
                graph.executemany("INSERT INTO members VALUES(?,?)",
                                  [("hero", "series"), ("castmate", "series"), ("crossover", "other_series")])
                graph.execute("INSERT INTO variants VALUES('hero','hero_(summer)')")
                graph.executescript("""
                    CREATE TABLE appearance(name TEXT,tag TEXT,facet TEXT);
                    CREATE TABLE trait_frequency(tag TEXT,n INTEGER);
                    CREATE TABLE equipment(name TEXT,tag TEXT);
                    CREATE TABLE associations(name TEXT,tag TEXT,hits INTEGER,total INTEGER,tag_total INTEGER,
                        category TEXT,rank REAL,distinctive INTEGER,relevant INTEGER);
                    CREATE TABLE character_pairs(name TEXT,peer TEXT,hits INTEGER,total INTEGER,strength REAL,qualified INTEGER);
                    INSERT INTO character_pairs VALUES('hero','frequent_peer',9,10,0.3,1),
                        ('hero','castmate',1,10,0.01,0),('hero','crossover',2,10,0.02,0);
                    CREATE TABLE estimates(name TEXT,tag TEXT,hits INTEGER,total INTEGER,
                                           solo_min INTEGER,solo INTEGER,score REAL);
                    INSERT INTO appearance VALUES('hero','sleeves','clothing'),
                       ('hero','pointy_ears','features'),('hero','twintails','hair'),
                       ('stranger','sleeves','clothing');
                    INSERT INTO trait_frequency VALUES('sleeves',2),('pointy_ears',2),('twintails',2);
                """)
            index = module.SemanticIndex(data)
            def result(tag):
                return [r["value"] for r in index.search(tag, 20, [extra], categories)[1]]
            self.assertEqual(result("hero"), [
                "hero_(summer)", "sleeves", "crossover", "partner", "series", "frequent_peer"])
            self.assertEqual(result("hero_alias"), result("hero"))
            self.assertEqual(result("stranger"), ["sleeves"])
            for query in ("homonym", "collision", "dan_alias", "foreign_alias"):
                self.assertEqual(result(query), [], query)
            self.assertEqual(result("a_(local_work)"), ["local_work"])
            with closing(sqlite3.connect(data / "character_links.sqlite3")) as graph, graph:
                graph.executemany("INSERT INTO appearance VALUES('stranger',?,?)",
                                  [("pointy_ears", "features"), ("twintails", "hair")])
            rows = index.search("hero", 20, [extra], categories)[1]
            self.assertEqual(rows[-1]["group"], "similar")
            self.assertEqual(rows[-1]["value"], "stranger")
            self.assertEqual(set(rows[-1]["evidence"]["traits"]), {"sleeves", "pointy_ears", "twintails"})
