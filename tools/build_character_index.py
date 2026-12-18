"""Extract typed Danbooru character evidence from the same wiki snapshot as build_wiki_graph."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sqlite3

from build_wiki_graph import LINK
from character_profiles import compile_profiles
from character_objects import object_types, equipment_links


def targets(text):
    return {"_".join(target.casefold().split()) for target in LINK.findall(text)}


def qualified_variant(name, base):
    # A linked base name may already contain the work qualifier. Costumes
    # often insert their own qualifier before it rather than appending one.
    stem, *parts = name.split("_(")
    root, *base_parts = base.split("_(")
    return stem == root and set(base_parts) < set(parts)


def pages(source):
    with source.open(encoding="utf-8") as lines:
        for line in lines:
            page = json.loads(line)
            if not page.get("is_deleted"):
                yield page["title"].casefold(), page["category_name"], page["body"].strip()


def build(source, destination):
    kinds = {name: kind for name, kind, body in pages(source)
             if not re.match(r"(?:an? )?ambiguous tag\b", body, re.I)}
    members = defaultdict(set)
    variants = set()
    for name, _, body in pages(source):
        intro = body.splitlines()[0] if body else ""
        cast = re.fullmatch(r"list_of_(.+)_characters", name)
        if cast:
            works = {t for t in targets(intro) if kinds.get(t) == "Copyright"}
            if kinds.get(cast[1]) == "Copyright":
                works = {cast[1]}
            if len(works) == 1:
                for line in body.splitlines():
                    bullet = re.match(r"^\s*\*+\s*", line)
                    subject = LINK.match(line, bullet.end()) if bullet else None
                    if subject:
                        tag = "_".join(subject[1].casefold().split())
                        if kinds.get(tag) == "Character":
                            members[tag].update(works)
        if kinds.get(name) != "Character":
            continue
        qualifier = re.search(r"_\(([^()]+)\)$", name)
        if qualifier and kinds.get(qualifier[1]) == "Copyright":
            members[name].add(qualifier[1])
        for link in LINK.finditer(intro):
            target = "_".join(link[1].casefold().split())
            before = intro[:link.start()].lower()
            possessive = intro[link.end():].startswith(("'s", "’s"))
            if kinds.get(target) == "Copyright" and (possessive or re.search(
                    r"\b(?:of|from|in)\s+(?:(?:the|game|series|anime|manga|film)\s+)*$", before)):
                members[name].add(target)
            if kinds.get(target) == "Character" and (qualified_variant(name, target)
                    or re.search(r"\b(?:incarnation|version|costume|form|outfit) of\s+(?:the\s+)?$", before)):
                variants.add((name, target))
    with sqlite3.connect(destination) as db:
        db.executescript("""
            CREATE TABLE pages(name TEXT PRIMARY KEY, kind TEXT) WITHOUT ROWID;
            CREATE TABLE members(name TEXT, work TEXT, PRIMARY KEY(name,work)) WITHOUT ROWID;
            CREATE INDEX cast_members ON members(work,name);
            CREATE TABLE variants(name TEXT, other TEXT, PRIMARY KEY(name,other)) WITHOUT ROWID;
        """)
        db.executemany("INSERT INTO pages VALUES(?,?)", kinds.items())
        db.executemany("INSERT INTO members VALUES(?,?)",
                       ((name, work) for name, works in members.items() for work in works))
        db.executemany("INSERT INTO variants VALUES(?,?)", variants | {(b, a) for a, b in variants})
        objects = object_types(pages(source))
        equipment = equipment_links(pages(source), kinds, objects)
        db.execute("CREATE TABLE equipment(name TEXT,tag TEXT,PRIMARY KEY(name,tag)) WITHOUT ROWID")
        db.executemany("INSERT INTO equipment VALUES(?,?)", sorted(equipment))
        compile_profiles(db, pages(source), kinds, destination.parent / "danbooru_tags.csv",
                         destination.parent / "danbooru_tags_cooccurrence.csv", objects, equipment)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    build(args.source, args.destination)
