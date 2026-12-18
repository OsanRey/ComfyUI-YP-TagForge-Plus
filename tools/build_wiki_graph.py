"""Build the offline link graph from the Danbooru wiki JSONL snapshot.

Source: https://huggingface.co/datasets/kierarkia/danbooru-wiki-2026
Only normalized tag links and section memberships are retained.
"""
import argparse
from collections import defaultdict
import csv
import heapq
import json
from pathlib import Path
import re
import sqlite3
import zlib

LINK = re.compile(r"\[\[([^]|#]+)(?:[|#][^]]*)?\]\]")
HEADING = re.compile(r"^h[1-6]\.\s*(.*)", re.I)


def packed(value):
    return zlib.compress(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode(), 6)


def build(source, pairs, destination):
    outgoing = defaultdict(dict)
    incoming = defaultdict(dict)

    def edge(a, b, weight):
        if a != b and weight > outgoing[a].get(b, 0):
            outgoing[a][b] = weight
            incoming[b][a] = weight

    with source.open(encoding="utf-8") as pages:
        for line in pages:
            page = json.loads(line)
            if page.get("is_deleted"):
                continue
            title = page["title"].lower()
            group = title.startswith(("tag_group:", "list_of_"))
            if ":" in title and not group:
                continue
            section = ""
            for raw in page["body"].splitlines():
                line = raw.strip()
                heading = HEADING.match(line)
                if heading:
                    section = heading[1].casefold().strip()
                    continue
                if any(word in section for word in ("example", "gallery", "external", "reference")):
                    continue
                if not group and section and "see also" not in section and not line.startswith("*"):
                    continue
                for target in LINK.findall(line):
                    target = "_".join(target.casefold().split())
                    if ":" in target or not target or target.startswith("list_of_"):
                        continue
                    if group:
                        edge(target, "#" + title + "/" + section, 60)
                    else:
                        edge(title, target, 98 if "see also" in section else 76 if not section else 69)

    with sqlite3.connect(destination) as db:
        db.execute("CREATE TABLE wiki(tag TEXT PRIMARY KEY, targets BLOB, sources BLOB) WITHOUT ROWID")
        db.executemany("INSERT INTO wiki VALUES(?,?,?)", (
            (name, packed(outgoing.get(name, {})), packed(incoming.get(name, {})))
            for name in sorted(outgoing.keys() | incoming.keys())
        ))
        # Keep a bounded, bidirectional tie-breaker so even common tags need
        # just one lookup. No statistical neighbor can enter the candidate set.
        top = defaultdict(list)
        with pairs.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                a, b, count = row["tag_a"], row["tag_b"], int(float(row["count"]))
                for tag, neighbor in ((a, b), (b, a)):
                    heap = top[tag]
                    if len(heap) < 64:
                        heapq.heappush(heap, (count, neighbor))
                    elif count > heap[0][0]:
                        heapq.heapreplace(heap, (count, neighbor))
        db.execute("CREATE TABLE overlaps(tag TEXT PRIMARY KEY, neighbors BLOB) WITHOUT ROWID")
        db.executemany("INSERT INTO overlaps VALUES(?,?)", (
            (tag, packed({neighbor: n for n, neighbor in heap})) for tag, heap in sorted(top.items())
        ))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("pairs", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    build(args.source, args.pairs, args.destination)
