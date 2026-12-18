"""Compile conservative, source-labelled appearance evidence from local Danbooru data."""
import csv
from collections import Counter
import math
import re

from build_wiki_graph import LINK

# Positive vocabulary of physical features and garments. Modifiers must also
# describe appearance: actions such as grabbing_hair and lifted_skirt fail.
FACETS = {
    "hair": "hair bangs ahoge twintails ponytail braid braids sidelocks bob_cut hime_cut bun hair_bun hair_buns drill_hair hair_between_eyes hair_over_one_eye streaked_hair colored_inner_hair",
    "eyes": "eyes pupils heterochromia eyelashes eyebrows",
    "features": "freckles mole scar fangs horns ears tail wings antennae animal_ears pointy_ears",
    "accessories": "hairclip hair_ornament hair_ribbon hairband headband scrunchie glasses earrings necklace choker brooch bow ribbon hair_bow",
    "clothing": "dress shirt t-shirt turtleneck blouse coat jacket sweater hoodie vest uniform school_uniform serafuku skirt pants shorts sleeves gloves socks thighhighs pantyhose boots shoes sandals armor cape hat beret apron kimono yukata leotard swimsuit bodysuit necktie scarf cardigan overalls",
}
MODIFIERS = set("""black white red orange yellow green blue purple violet pink brown grey gray silver gold golden blonde blond aqua multicolored two-tone gradient colored light dark pale long short very medium straight curly wavy messy spiked braided side twin low high single double thick thin round narrow slit vertical mismatched animal cat fox wolf dog rabbit elf feathered large small pointed cropped puffy puff raglan detached wide sleeveless strapless off-shoulder collared hooded pleated frilled striped plaid checkered floral school sailor military maid gothic formal thigh knee ankle highleg fingerless elbow-length fur-trimmed""".split())
ROOTS = [(word, facet) for facet, words in FACETS.items() for word in words.split()]


def facet(tag):
    for root, family in ROOTS:
        if tag == root or (tag.endswith("_" + root) and
                           set(tag[:-len(root)-1].split("_")) <= MODIFIERS):
            return family


INSTRUCTION = re.compile(r"\b(?:tag(?:ging|ged)?|if|unless|should|do not|don't|never|without|instead of|does not|doesn't|not|cosplaying|cosplay of)\b", re.I)
DESCRIPTION = re.compile(r"\b(?:has|have|wears?|wearing|dressed|sports?|sporting|with|appearance|outfit|hair|eyes)\b", re.I)
OTHER_SUBJECT = re.compile(r"\b(?:her|his|their) (?:sister|brother|mother|father|friend|partner|companion|rival)\b", re.I)


def described_traits(name, body, traits, kinds):
    section = ""
    for line in body.splitlines():
        if heading := re.match(r"^h[1-6]\.\s*(.*)", line, re.I):
            section = heading[1].casefold()
            continue
        if section and not re.search(r"appearance|design|outfit|costume|clothing|attire", section):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            if INSTRUCTION.search(sentence) or OTHER_SUBJECT.search(sentence) or "!post" in sentence or "!asset" in sentence:
                continue
            if not section and not DESCRIPTION.search(sentence):
                continue
            links = {"_".join(v.casefold().split()) for v in LINK.findall(sentence)}
            if any(kinds.get(v) == "Character" and v != name for v in links):
                continue
            yield from links & traits.keys()


def compile_profiles(db, pages, kinds, tags_path, pairs_path, objects, equipment):
    traits = {name: family for name, kind in kinds.items()
              if kind == "General" and (family := facet(name))}
    confirmed = {(name, tag, traits[tag]) for name, _, body in pages if kinds.get(name) == "Character"
                 for tag in described_traits(name, body, traits, kinds)}
    with tags_path.open(encoding="utf-8-sig", newline="") as stream:
        counts = {r["tag"]: (r["category"], int(float(r["count"]))) for r in csv.DictReader(stream)}
    corpus_floor = max((n for _, n in counts.values()), default=1)
    characters = {t for t, (cat, n) in counts.items() if cat == "4" and n > 0}
    stat_traits = {t for t, (cat, _) in counts.items() if cat == "0" and facet(t)}
    pairs = Counter()
    peer_counts = Counter()
    associations = {}
    strongest_owner = Counter()
    solos = Counter()
    with pairs_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream)
        next(rows, None)
        for a, b, count, *_ in rows:
            if b in characters:
                a, b = b, a
            if a not in characters:
                continue
            hits = int(float(count))
            for actor, tag in ((a, b), (b, a)) if b in characters else ((a, b),):
                if tag == actor or tag not in counts:
                    continue
                cat, tag_total = counts[tag]
                total = counts[actor][1]
                if hits < 1 or hits > min(total, tag_total):
                    continue
                if tag in objects:
                    strongest_owner[tag] = max(strongest_owner[tag], hits / math.sqrt(total))
                expected = total * tag_total / corpus_floor
                rank = (hits - expected) / (total + tag_total - hits)
                relevant = hits >= 5 and hits >= 1.5 * expected and rank >= .006
                if relevant or (actor, tag) in equipment:
                    key = actor, tag
                    if key not in associations or hits > associations[key][0]:
                        distinctive = tag in objects and hits >= 8 and hits >= 4 * expected and hits / total >= .02 and (
                            hits / tag_total >= .12 or hits / total >= .25)
                        associations[key] = hits, total, tag_total, cat, rank, distinctive, relevant
            if b in characters and a != b:
                key = tuple(sorted((a, b)))
                peer_counts[key] = max(peer_counts[key], int(float(count)))
            elif b == "solo":
                solos[a] = max(solos[a], int(float(count)))
            elif b in stat_traits:
                pairs[a,b] = max(pairs[a,b], int(float(count)))

    estimates = []
    for (name, tag), hits in pairs.items():
        total = counts[name][1]
        if not 8 <= hits <= min(total, counts[tag][1]):
            continue
        rate = hits / total
        lift = rate * corpus_floor / counts[tag][1]
        solo = solos[name] if solos[name] <= total else 0
        lower = max(0, hits + solo - total)
        # Pair counts cannot recover a three-way intersection. Use its
        # guaranteed lower bound, and require stronger evidence otherwise.
        solo_rate = lower / solo if solo else 0
        if not ((lower >= 6 and solo_rate >= .25 and rate >= .35)
                or (rate >= .45 and lift >= 1.8) or (rate >= .25 and lift >= 4 and hits >= 20)):
            continue
        score = (rate + solo_rate * .6 + min(4, math.log2(max(1, lift))) * .08) * hits / (hits + 12)
        estimates.append((name, tag, hits, total, lower, solo, score))
    db.executescript("""
        CREATE TABLE appearance(name TEXT, tag TEXT, facet TEXT, PRIMARY KEY(name,tag)) WITHOUT ROWID;
        CREATE INDEX appearance_tag ON appearance(tag,name);
        CREATE TABLE trait_frequency(tag TEXT PRIMARY KEY,n INTEGER) WITHOUT ROWID;
        CREATE TABLE estimates(name TEXT,tag TEXT,hits INTEGER,total INTEGER,solo_min INTEGER,
                               solo INTEGER,score REAL,PRIMARY KEY(name,tag)) WITHOUT ROWID;
        CREATE TABLE character_pairs(name TEXT,peer TEXT,hits INTEGER,total INTEGER,
                                    strength REAL,qualified INTEGER,PRIMARY KEY(name,peer)) WITHOUT ROWID;
    """)
    db.executemany("INSERT INTO appearance VALUES(?,?,?)", sorted(confirmed))
    db.execute("INSERT INTO trait_frequency SELECT tag,count(*) FROM appearance GROUP BY tag")
    db.executemany("INSERT INTO estimates VALUES(?,?,?,?,?,?,?)", estimates)
    def character_pairs():
        for (a, b), hits in peer_counts.items():
            na, nb = counts[a][1], counts[b][1]
            if not 1 <= hits <= min(na, nb):
                continue
            # Shrink small samples and discount characters common across the corpus.
            strength = hits / math.sqrt(na * nb) * hits / (hits + 10)
            lift = hits * corpus_floor / (na * nb)
            for name, peer, total in ((a, b, na), (b, a, nb)):
                qualified = hits >= 8 and hits / total >= .03 and strength >= .04 and lift >= 3
                yield name, peer, hits, total, strength, qualified
    db.executemany("INSERT INTO character_pairs VALUES(?,?,?,?,?,?)", character_pairs())
    db.execute("""CREATE TABLE associations(name TEXT,tag TEXT,hits INTEGER,total INTEGER,
               tag_total INTEGER,category TEXT,rank REAL,distinctive INTEGER,relevant INTEGER,
               PRIMARY KEY(name,tag)) WITHOUT ROWID""")
    def association_rows():
        for (actor, tag), (hits, total, tag_total, cat, rank, distinctive, relevant) in associations.items():
            # A common co-star may share many posts with the item's actual user.
            attributed = distinctive and hits / math.sqrt(total) >= .6 * strongest_owner[tag]
            yield actor, tag, hits, total, tag_total, cat, rank, attributed, relevant
    db.executemany("INSERT INTO associations VALUES(?,?,?,?,?,?,?,?,?)", association_rows())
