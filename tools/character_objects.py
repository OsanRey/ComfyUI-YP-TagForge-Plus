"""Extract physical object types and explicit equipment links from wiki prose."""
import re
from build_wiki_graph import LINK


NOUN = (r"weapon|instrument|device|compass|tool|artifact|artefact|accessory|jewelry|"
        r"jewellery|ornament|talisman|amulet|bag|bracelet|earring|necklace|brooch|"
        r"ring|watch|staff|wand|shield|sword|blade|polearm|spear|bow|firearm|gun|"
        r"pistol|rifle|hammer|axe|dagger|scythe|fan|charm|mask|book|flute|guitar")
DEFINITION = re.compile(r"(?:^|[.!?]\s+|\b(?:is|are|refers to)\s+)(?:an?|the)\s+"
                        r"(?:(?:[\w-]+)\s+){0,4}(?:" + NOUN + r")s?\b", re.I)
SUBTYPE = re.compile(r"^(?:" + NOUN + r")s?\s+(?:with|made|shaped|worn|used)\b", re.I)
OWNER = re.compile(r"(?:\b(?:wielded|carried|owned|used|worn) by|\bbelongs to|"
                   r"\b(?:weapon|instrument|accessory) of)\s*$", re.I)
EQUIPPED = re.compile(r"\b(?:wields?|wielder of|carries|carr(?:y|ying)|wears?|worn by|"
                      r"equipped with|obtained|armed with|fights using|signature (?:weapon|item)|"
                      r"uses?|weapon of|owned by|used by|belongs to)\b", re.I)
NON_ASSERTION = re.compile(r"\b(?:if|unless|tagged|should|never|not|without|see also)\b", re.I)


def object_types(entries):
    objects = set()
    for name, kind, body in entries:
        if kind != "General" or not body:
            continue
        lead = LINK.sub(lambda m: m[1].replace("_", " "), body.splitlines()[0])[:480]
        if not re.search(r"_(?:on|under|behind|between)_", name) and (DEFINITION.search(lead) or SUBTYPE.search(lead)):
            objects.add(name)
    return objects


def equipment_links(entries, kinds, objects):
    equipment = set()
    for name, kind, body in entries:
        reverse = name in objects
        if not (reverse or kind == "Character"):
            continue
        for line in body.splitlines():
            if line.startswith(("h4. See also", "h4. External links")):
                break
            for sentence in re.split(r"(?<=[.!?;])\s+", line):
                cue = EQUIPPED.search(sentence)
                if not cue or NON_ASSERTION.search(sentence):
                    continue
                links = [(m.start(), "_".join(m[1].casefold().split())) for m in LINK.finditer(sentence)]
                chars = {t for _, t in links if kinds.get(t) == "Character" and t != name}
                if reverse:
                    for pos, t in links:
                        if len(chars) == 1 and t in chars and OWNER.search(sentence[:pos]):
                            equipment.add((t, name))
                elif not chars:
                    equipment.update((name, t) for pos, t in links if pos >= cue.start() and t in objects)
    return equipment
