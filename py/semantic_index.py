"""Offline related-tag retrieval over the selected dictionaries and wiki graph."""
from collections import defaultdict
from contextlib import closing
import csv
import hashlib
from heapq import nlargest
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import zlib
from tempfile import NamedTemporaryFile
from threading import Lock


def keywords(name):
    for word in re.findall(r"[^\W_]+", name.casefold()):
        if word in {"a", "an", "the", "of", "on", "in", "to", "with", "and", "by", "at", "from"}:
            continue
        if word.isascii() and len(word) > 4:
            if word.endswith("ies"):
                word = word[:-3] + "y"
            elif word.endswith(("shes", "ches", "sses", "xes")):
                word = word[:-2]
            elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
                word = word[:-1]
        yield word


def features(name, aliases):
    weights = {}
    for value, strength in [(alias, 0.53) for alias in aliases] + [(name, 1.0)]:
        words = list(keywords(value))
        for index, word in enumerate(words):
            weight = strength if index == len(words) - 1 else strength * 0.83
            weights[word] = max(weight, weights.get(word, 0))
    return weights


class SemanticIndex:
    def __init__(self, data_dir):
        self.data = Path(data_dir)
        self.database = self.data / "semantic_catalog.sqlite3"
        self.lock = Lock()
        self.stamps = None

    def ensure(self, files):
        files = [self.data / "danbooru_tags.csv", *map(Path, files)]
        stats = [path.stat() for path in files]
        stamps = [(path, stat.st_mtime_ns, stat.st_size) for path, stat in zip(files, stats)]
        if stamps == self.stamps and self.database.is_file():
            return
        # Content hashes let an installed copy reuse a prebuilt catalog.
        hashes = []
        for path in files:
            with path.open("rb") as stream:
                digest = hashlib.sha256()
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
                hashes.append(digest.hexdigest())
        signature = json.dumps([3, hashes])
        if self.database.is_file():
            with closing(sqlite3.connect(self.database)) as db:
                try:
                    current = db.execute("SELECT signature FROM metadata").fetchone()
                except sqlite3.DatabaseError:
                    current = None
            if current == (signature,):
                self.stamps = stamps
                return
        with NamedTemporaryFile(dir=self.data, delete=False, suffix=".tmp") as tmp:
            path = Path(tmp.name)
        try:
            self.build(path, files, signature)
            os.replace(path, self.database)
            self.stamps = stamps
        finally:
            path.unlink(missing_ok=True)

    @staticmethod
    def build(path, files, signature):
        entries = {}
        origins = set()
        for index, file in enumerate(files):
            with file.open(encoding="utf-8-sig", newline="") as stream:
                rows = csv.reader(stream)
                if index == 0:
                    next(rows, None)
                for row in rows:
                    if len(row) < 4 or not row[0]:
                        continue
                    name, category, count, synonyms = row[:4]
                    label = count.strip().casefold() if count and not count.isdecimal() else ""
                    count = int(count) if count.isdecimal() else 0
                    aliases = entries[name][2] if name in entries else set()
                    source_aliases = [alias for alias in synonyms.split(",") if alias and alias != name]
                    origins.add((name, name, category))
                    origins.update((alias, name, category) for alias in source_aliases)
                    aliases.update(source_aliases)
                    entries[name] = category, count, aliases, label
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                PRAGMA journal_mode=OFF;
                CREATE TABLE metadata(signature TEXT);
                CREATE TABLE tags(id INTEGER PRIMARY KEY,name TEXT UNIQUE,category TEXT,n INTEGER);
                CREATE TABLE words(word TEXT,id INTEGER,w REAL);
                CREATE TABLE aliases(alias TEXT,id INTEGER);
                CREATE TABLE origins(term TEXT,name TEXT,category TEXT,
                    PRIMARY KEY(term,name,category)) WITHOUT ROWID;
                CREATE TABLE scopes(scope TEXT,name TEXT,category TEXT,
                    PRIMARY KEY(scope,name,category)) WITHOUT ROWID;
            """)
            db.executemany("INSERT INTO origins VALUES(?,?,?)", sorted(origins))
            scopes = {(m[1], name, category) for term, name, category in origins
                      if (m := re.search(r"_\(([^()]+)\)$", term))}
            db.executemany("INSERT INTO scopes VALUES(?,?,?)", sorted(scopes))
            db.execute("CREATE INDEX scopes_by_tag ON scopes(name,category)")
            for number, (name, (category, count, aliases, label)) in enumerate(entries.items()):
                db.execute("INSERT INTO tags VALUES(?,?,?,?)", (number, name, category, count))
                terms = features(name, aliases)
                if label:
                    terms["#" + label] = 1.0
                db.executemany("INSERT INTO words VALUES(?,?,?)",
                               ((word, number, weight) for word, weight in terms.items()))
                db.executemany("INSERT INTO aliases VALUES(?,?)", ((alias, number) for alias in aliases))
            db.executescript("""
                CREATE INDEX word_lookup ON words(word,id,w);
                CREATE INDEX source_words ON words(id);
                CREATE INDEX alias_lookup ON aliases(alias);
                CREATE TABLE frequency AS SELECT word,count(*) AS n FROM words GROUP BY word;
                CREATE UNIQUE INDEX word_frequency ON frequency(word);
            """)
            db.execute("INSERT INTO metadata VALUES(?)", (signature,))
            db.commit()

    @staticmethod
    def lexical(db, number):
        rows = db.execute("""
            SELECT w.word,w.w,f.n FROM words w JOIN frequency f USING(word)
            WHERE id=? ORDER BY w.w DESC,f.n LIMIT 24
        """, (number,)).fetchall()
        scores = defaultdict(float)
        narrowest = min((n for _, w, n in rows if w >= 0.8), default=1)
        for word, weight, frequency in rows:
            # Very broad single words carry less information in compound tags.
            rarity = min(1, ((1 + narrowest) / (1 + frequency)) ** 0.5)
            for name, strength in db.execute("""
                SELECT t.name,w.w FROM words w JOIN tags t USING(id) WHERE w.word=?
            """, (word,)):
                scores[name] += weight * strength * rarity
        return scores

    @staticmethod
    def thematic(wiki, name):
        def links(tag):
            row = wiki.execute("SELECT targets,sources FROM wiki WHERE tag=?", (tag,)).fetchone()
            return tuple(json.loads(zlib.decompress(blob)) for blob in row) if row else ({}, {})

        targets, sources = links(name)
        scores = {tag: weight * 0.40 for tag, weight in sources.items()}
        for tag, weight in targets.items():
            scores[tag] = max(scores.get(tag, 0), weight)
        # Shared narrow sections and definition links can connect tags that
        # share no words. Skip hubs whose neighbors have little in common.
        for anchor in sorted(targets, key=targets.get, reverse=True)[:48]:
            forward, reverse = links(anchor)
            if 1 < len(reverse) <= 160:
                for neighbor in reverse:
                    scores[neighbor] = max(scores.get(neighbor, 0), 55 - 3 * math.log2(len(reverse)))
            if len(forward) <= 32 and not anchor.startswith("#"):
                for neighbor, strength in forward.items():
                    scores[neighbor] = max(scores.get(neighbor, 0), strength * 0.36)
        return scores, targets

    def character_results(self, db, wiki, tag, sources, categories, limit):
        # A plain prompt contains no site identifier. Never pool homonyms, or
        # use an alias inherited from a different catalog row with the same name.
        identities = db.execute("SELECT name,category FROM origins WHERE term=? AND name=?",
                                (tag, tag)).fetchall()
        if not identities:
            identities = db.execute("SELECT name,category FROM origins WHERE term=?", (tag,)).fetchall()
        if len(identities) != 1 or len(sources) != 1 or identities[0] != sources[0][1:3]:
            return {}, []
        name, category = identities[0]
        site = categories[category]["site"]
        # Keep the strongest independently supported relationship for each tag.
        strengths = {}
        statistics = {}
        def remember(value, kind, score, group="relations", evidence=None):
            key = (value, kind)
            if key not in strengths or score > strengths[key][0]:
                strengths[key] = score, group, evidence

        # A dictionary qualifier is evidence of a shared work only if that
        # qualifier itself resolves to a copyright in the same source.
        for work, work_cat in db.execute("""
            SELECT s.scope,w.category FROM scopes s
            JOIN origins w ON w.term=s.scope AND w.name=s.scope
            WHERE s.name=? AND s.category=?
        """, (name, category)):
            meta = categories.get(work_cat, {})
            if meta.get("site") == site and meta.get("categoryName") == "Copyright":
                remember(work, "Copyright", 92, evidence={"source": "dictionaryScope"})

        if site == "danbooru":
            graph_path = (self.data / "character_links.sqlite3").resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(graph_path, uri=True)) as graph:
                if graph.execute("SELECT kind FROM pages WHERE name=?", (name,)).fetchone() == ("Character",):
                    self.character_wiki(graph, wiki, name, remember)
                self.character_appearance(graph, name, remember)
                # Collect eligible pairs before spending the main-group budget.
                # A pair remains available even if its main group is full.
                for value, hits, total, tag_total, cat, rank, distinctive, relevant in graph.execute("""
                    SELECT tag,hits,total,tag_total,category,rank,distinctive,relevant
                    FROM associations WHERE name=?
                """, (name,)):
                    meta = categories.get(cat, {})
                    if meta.get("site") != site:
                        continue
                    key = value, meta["categoryName"]
                    evidence = dict(source="association", hits=hits, total=total, tagTotal=tag_total)
                    statistics[key] = rank, evidence, relevant
                    if distinctive and key not in strengths:
                        remember(*key, 65 + 20 * rank, "objects", dict(evidence, source="objectStatistics"))
                for (value,) in graph.execute("SELECT tag FROM equipment WHERE name=?", (name,)):
                    key = value, "General"
                    # Preserve already recognized appearance/accessory traits.
                    if key in strengths and strengths[key][1] == "appearance":
                        continue
                    pair = statistics.get(key)
                    evidence = dict(pair[1], source="objectBoth") if pair else {"source": "objectWiki"}
                    remember(*key, 96 + (max(0, pair[0]) if pair else 0), "objects", evidence)
                for peer, hits, total, strength, qualified in graph.execute("""
                    SELECT peer,hits,total,strength,qualified FROM character_pairs WHERE name=?
                """, (name,)):
                    prior = strengths.get((peer, "Character"))
                    direct = prior and prior[1] == "relations"
                    if direct or qualified:
                        score = 97 + strength if direct else 65 + 22 * strength
                        remember(peer, "Character", score, "relations",
                                 dict(source="wikiAndPosts" if direct else "coappearance", hits=hits, total=total))

        names = sorted({value for value, _ in strengths.keys() | statistics.keys() if value != name})
        groups = {key: [] for key in ("variants", "appearance", "objects", "relations", "similar")}
        additional = []
        for offset in range(0, len(names), 500):
            batch = names[offset:offset+500]
            params = ",".join("?" for _ in batch)
            for value, cat, count in db.execute(f"SELECT name,category,n FROM tags WHERE name IN ({params})", batch):
                meta = categories.get(cat, {})
                entry = strengths.get((value, meta.get("categoryName")))
                pair = statistics.get((value, meta.get("categoryName")))
                if pair and pair[2] and meta.get("site") == site:
                    additional.append((100 * pair[0], count, value, cat, pair[1]))
                if entry and meta.get("site") == site:
                    score, group, evidence = entry
                    if pair and evidence and evidence["source"] in ("wiki", "wikiVariant", "wikiFranchise"):
                        evidence = dict(evidence, posts=pair[1])
                    groups[group].append((score, count, value, cat, evidence))
        # Share the one existing row budget. Empty groups surrender their
        # slots; appearances get more room than a large cast or costume list.
        relations = groups["relations"]
        works = nlargest(2, (r for r in relations if categories[r[3]]["categoryName"] == "Copyright"))
        peer_limit = math.ceil(limit / 4)
        peers = nlargest(peer_limit, (r for r in relations if categories[r[3]]["categoryName"] == "Character"))
        groups["relations"] = works + peers
        groups["variants"] = nlargest(math.ceil(limit / 4), groups["variants"])
        budgets = dict.fromkeys(groups, 0)
        order = ("appearance", "variants", "objects", "relations", "similar", "appearance", "relations", "appearance")
        while sum(budgets.values()) < min(limit, sum(map(len, groups.values()))):
            for group in order:
                if budgets[group] < len(groups[group]) and sum(budgets.values()) < limit:
                    budgets[group] += 1
        # Preserve space for the character's own attributes when a new
        # equipment group competes with a long cast or costume list.
        appearance_floor = min(limit // 2, len(groups["appearance"]))
        for donor in ("relations", "variants", "objects", "similar"):
            transfer = min(max(0, appearance_floor - budgets["appearance"]), max(0, budgets[donor] - 1))
            budgets[donor] -= transfer
            budgets["appearance"] += transfer
        selected = {}
        for group, rows in groups.items():
            ordered = nlargest(budgets[group], rows)
            if group == "relations" and ordered:
                works = [row for row in rows if categories[row[3]]["categoryName"] == "Copyright"]
                if works and max(works) not in ordered:
                    ordered[-1] = max(works)
            selected[group] = ordered
        used = {row[2] for rows in selected.values() for row in rows}
        remaining = limit - len(used)
        if remaining:
            selected["additional"] = []
            # Overflow characters still need statistical evidence. Leave room
            # for non-character associations in the supplementary section.
            extra_peers = 0
            for row in sorted(additional, reverse=True):
                _, _, value, cat, _ = row
                if value in used:
                    continue
                if categories[cat]["categoryName"] == "Character":
                    if extra_peers >= min(2, limit // 8):
                        continue
                    extra_peers += 1
                selected["additional"].append(row)
                used.add(value)
                if len(used) == limit:
                    break
        results = []
        for group, rows in selected.items():
            for score, count, value, cat, evidence in rows:
                results.append(dict(term=value, text=value, value=value, category=cat,
                                    categoryName=categories[cat]["categoryName"], site=site, postCount=str(count),
                                    sourceTag=name, similarity=min(1, score / 100), group=group, evidence=evidence))
        return {name: site}, results

    @staticmethod
    def character_wiki(graph, wiki, name, remember):
        for (variant,) in graph.execute("SELECT other FROM variants WHERE name=?", (name,)):
            remember(variant, "Character", 99, "variants", {"source": "wikiVariant"})
        for (work,) in graph.execute("SELECT work FROM members WHERE name=?", (name,)):
            remember(work, "Copyright", 92, evidence={"source": "wikiFranchise"})
        row = wiki.execute("SELECT targets,sources FROM wiki WHERE tag=?", (name,)).fetchone()
        if not row:
            return
        direct, backlinks = (json.loads(zlib.decompress(blob)) for blob in row)
        linked = list(direct.keys() | backlinks.keys())
        for offset in range(0, len(linked), 500):
            batch = linked[offset:offset+500]
            params = ",".join("?" for _ in batch)
            for value, kind in graph.execute(f"SELECT name,kind FROM pages WHERE name IN ({params})", batch):
                if kind == "Character":
                    remember(value, kind, 96 if value in direct and value in backlinks else 94,
                             "relations", {"source": "wikiLink"})
                elif value in direct and kind == "Copyright":
                    remember(value, kind, 88, evidence={"source": "wikiFranchise"})

    @staticmethod
    def character_appearance(graph, name, remember):
        for (tag,) in graph.execute("SELECT tag FROM appearance WHERE name=?", (name,)):
            remember(tag, "General", 99, "appearance", {"source": "wiki"})
        for tag, hits, total, lower, solo, rank in graph.execute("""
            SELECT tag,hits,total,solo_min,solo,score FROM estimates WHERE name=?
        """, (name,)):
            remember(tag, "General", 80 * rank / (1 + rank), "appearance",
                     dict(source="statistics", hits=hits, total=total, soloMinimum=lower, solo=solo))

        # Start with two uncommon, independently documented details. Check
        # the complete wiki profiles before accepting a visual resemblance.
        for peer, common, shared in graph.execute("""
            WITH candidates AS (
                SELECT p.name FROM appearance s JOIN trait_frequency f ON f.tag=s.tag
                JOIN appearance p ON p.tag=s.tag AND p.name<>s.name
                WHERE s.name=:name AND f.n<=100 GROUP BY p.name HAVING count(DISTINCT s.facet)>=2
            )
            SELECT p.name,count(*),group_concat(s.tag,'|')
            FROM candidates c JOIN appearance p ON p.name=c.name
            JOIN appearance s ON s.name=:name AND s.tag=p.tag
            GROUP BY p.name HAVING count(*)>=3 AND count(DISTINCT s.facet)>=2
        """, {"name": name}):
            size, = graph.execute("SELECT count(*) FROM appearance WHERE name IN (?,?)", (name, peer)).fetchone()
            similarity = common / (size - common)
            if similarity >= .5:
                remember(peer, "Character", 60 * similarity, "similar",
                         {"source": "sharedWiki", "traits": sorted(shared.split("|"))})

    def search(self, tag, limit, files, categories):
        with self.lock:
            self.ensure(files)
            with closing(sqlite3.connect(self.database)) as db, closing(sqlite3.connect(
                    (self.data / "wiki_links.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)) as wiki:
                sources = db.execute("SELECT * FROM tags WHERE name=?", (tag,)).fetchall()
                if not sources:
                    sources = db.execute("""
                        SELECT t.* FROM aliases a JOIN tags t USING(id) WHERE alias=? ORDER BY name
                    """, (tag,)).fetchall()
                if any(categories.get(cat, {}).get("categoryName") == "Character" for _, _, cat, _ in sources):
                    return self.character_results(db, wiki, tag, sources, categories, limit)
                matched = {name: categories.get(cat, {}).get("site") for _, name, cat, _ in sources}
                ranked = {}
                for number, name, category, _ in sources:
                    words = self.lexical(db, number)
                    themes, direct = self.thematic(wiki, name)
                    row = wiki.execute("SELECT neighbors FROM overlaps WHERE tag=?", (name,)).fetchone()
                    overlap = json.loads(zlib.decompress(row[0])) if row else {}
                    candidates = list((words.keys() | themes.keys()) - matched.keys())
                    for offset in range(0, len(candidates), 500):
                        batch = candidates[offset:offset+500]
                        params = ",".join("?" for _ in batch)
                        for value, cat, count in db.execute(
                                f"SELECT name,category,n FROM tags WHERE name IN ({params})", batch):
                            lexical = words.get(value, 0)
                            theme = themes.get(value, 0)
                            # An incidental mention in another category's page
                            # is weaker than an outgoing link in the definition.
                            same_category = (cat == category or
                                             categories.get(cat, {}).get("categoryName", cat) ==
                                             categories.get(category, {}).get("categoryName", category))
                            if not same_category and value not in direct:
                                theme *= 0.25
                                lexical *= 0.55
                            score = theme + 68 * lexical / (0.55 + lexical)
                            key = (score, same_category, overlap.get(value, 0), count, value)
                            if value not in ranked or key > ranked[value][0]:
                                ranked[value] = key, cat, name
                results = []
                for key, cat, source in nlargest(limit, ranked.values(), key=lambda row: row[0]):
                    score, _, _, count, name = key
                    info = categories.get(cat, {})
                    results.append(dict(term=name, text=name, value=name, category=cat,
                                        categoryName=info.get("categoryName"), site=info.get("site"),
                                        postCount=str(count), sourceTag=source, similarity=score / 166))
                return matched, results
