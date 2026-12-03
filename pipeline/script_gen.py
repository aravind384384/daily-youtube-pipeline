"""Picks a fresh topic and writes a fact-checked narration script with the LLM."""
import json
import random
import re

from . import config, llm

NICHE_GUIDE = {
    "space": (
        "Astronomy and space science: planets, moons, stars, black holes, galaxies, "
        "missions (JWST, Hubble, Voyager, Artemis, Mars rovers), cosmology. Use real "
        "numbers from NASA/ESA where you are confident."
    ),
    "nature": (
        "Living nature as a whole: plants, trees, fungi, forests, coral reefs, "
        "ecosystems and how living things depend on each other. Not single-animal facts "
        "(that's the animals/insects/birds subjects) and not rocks, weather or planets."
    ),
    "earth": (
        "Planet Earth itself: geology, volcanoes, earthquakes, mountains, caves, deserts, "
        "the physical ocean (currents, trenches, tides), weather and climate phenomena, "
        "Earth's deep history and strange natural places. Not living things (that's "
        "nature/animals) and not other planets (that's space). Pick little-known, "
        "surprising but well-established facts with real numbers."
    ),
    "biocentrism": (
        "Biocentrism and the big questions about consciousness, life and the universe. "
        "Biocentrism is a SPECULATIVE hypothesis proposed by Robert Lanza; always present "
        "it as an idea, not established fact, and fairly mention what mainstream physics "
        "and neuroscience say (observer effect, quantum measurement, fine-tuning, "
        "consciousness research). Thoughtful and curious, never preachy or misleading."
    ),
    "dinosaurs": (
        "Dinosaurs and prehistoric life: species, fossils, discoveries, extinction "
        "events, evolution of birds, the Mesozoic world. Say clearly when something "
        "is a scientific estimate or still debated."
    ),
    "animals": (
        "Unique, little-known facts about animals (mammals, reptiles, amphibians, fish, "
        "sea creatures). Focus on one specific species and an unusual ability, behaviour "
        "or body feature backed by real research. Avoid overused trivia (e.g. octopus has "
        "three hearts, cows have best friends, elephants never forget)."
    ),
    "insects": (
        "Unique, little-known facts about insects and other small invertebrates (spiders, "
        "centipedes...). Focus on one specific species and a surprising behaviour, "
        "survival trick or body part, backed by real research. Avoid overused trivia "
        "(e.g. ants can lift 50 times their weight, bees dance)."
    ),
    "birds": (
        "Unique, little-known facts about birds. Focus on one specific species and a "
        "surprising behaviour, skill, sense or record, backed by real research. Avoid "
        "overused trivia (e.g. owls turn their heads, hummingbirds fly backwards, crows "
        "are smart) unless you add a genuinely new angle."
    ),
}

def guide(niche):
    return NICHE_GUIDE.get(niche) or (
        f"Educational, accurate, curiosity-driven content about {niche}. Real facts, "
        "clear explanations, and say clearly when something is uncertain or debated.")


# Different angles keep the channel from looking mass-produced / repetitive.
ANGLES = [
    "a mind-blowing fact explained step by step",
    "a myth most people believe, and the real science",
    "a 'what would happen if...' thought experiment grounded in real science",
    "a recent or famous discovery and why it matters",
    "a comparison of scale that is hard to imagine",
    "a mystery scientists are still trying to solve",
    "a countdown of surprising facts",
    "the story of one specific object, creature or event",
]

VISUAL_RULES = (
    "The visuals must match what is being SAID in each segment, so viewers see what "
    "they hear. For each segment give 'visuals': a list of 3 short search phrases "
    "(1-3 words each) for free stock/NASA/Wikimedia libraries, ordered from most exact "
    "to most general. 1st = the exact subject named in that segment (e.g. 'Saturn', "
    "'Tyrannosaurus skeleton', 'Hubble Space Telescope', 'monarch butterfly'). "
    "2nd = a close visual match ('ringed planet', 'dinosaur fossil', 'telescope'). "
    "3rd = a broad but still related scene ('night sky', 'museum fossils', 'flowers'). "
    "Also give 'specific': true when the segment is about a named real object, "
    "species, place or spacecraft (real photos are better), else false. "
    "Never name a person, film, game or brand. Vary the subjects between segments."
)


def queued_topic(niche, history):
    """Next unused idea from topics.txt for this niche (or an 'any' idea)."""
    used = {str(h.get("topic", "")).strip().lower() for h in history}
    for n, idea in config.TOPIC_IDEAS:
        if n in (niche, "any") and idea.strip().lower() not in used:
            return idea
    return None


def pick_topic(kind, niche, history):
    angle = random.choice(ANGLES)
    idea = queued_topic(niche, history)
    if idea:
        print(f"[script] using your idea from topics.txt: {idea}")
        return {"topic": idea, "angle": angle, "from_file": True}
    # Every past title (all subjects), so similar subjects like nature/animals never overlap.
    recent = [h["title"] for h in history[-300:]] + [h.get("topic", "") for h in history[-300:]]
    recent = [t for t in dict.fromkeys(recent) if t]
    length = "a 45-60 second YouTube Short" if kind == "short" else "an 8-10 minute YouTube video"
    prompt = f"""You plan videos for an English educational YouTube channel.
Niche: {niche}. {guide(niche)}
Format: {length}. Angle: {angle}.
Already covered (do NOT repeat or closely paraphrase any of these):
{json.dumps(recent, ensure_ascii=False)}

Suggest ONE specific, curiosity-driven topic. It must be UNIQUE: a surprising,
little-known but true and checkable fact or story that most viewers have never heard,
not a common "top facts" item. Prefer one specific species, object or event.
Return JSON: {{"topic": "...", "angle": "{angle}", "why_interesting": "..."}}"""
    topic = llm.ask(prompt)
    if _too_similar(str(topic.get("topic", "")), recent):
        print(f"[script] '{topic.get('topic')}' is too close to an old video, asking again")
        topic = llm.ask(prompt + "\nYour first idea was too close to an old video. Pick a clearly different subject.")
    return topic


def _too_similar(topic, past):
    """True if the topic shares most of its key words with an earlier video."""
    def words(t):
        return {w for w in re.findall(r"[a-z]{4,}", t.lower())} - {
            "what", "would", "happen", "with", "that", "this", "your", "from", "have",
            "they", "their", "does", "really", "about", "when", "into", "than", "most"}
    tw = words(topic)
    if not tw:
        return False
    return any(len(tw & words(p)) / len(tw) >= 0.6 for p in past)


def write_script(kind, niche, topic):
    fmt = config.FORMATS[kind]
    lo, hi = fmt["words"]
    slo, shi = fmt["segments"]
    if kind == "short":
        style = (
            "Open with a hook in the first sentence that creates curiosity (no 'Hey guys', "
            "no 'In this video'). Short punchy sentences. End with a satisfying payoff "
            "or a question that invites comments. No calls to subscribe."
        )
    else:
        style = (
            "Structure: a strong hook in the first 15 seconds, a brief promise of what the "
            "viewer will learn, then 4-6 clear chapters that build on each other, with "
            "concrete examples, numbers and analogies, and a memorable conclusion. "
            "Conversational, warm, documentary tone. Mention a call to subscribe only "
            "once, near the end, in one short sentence."
        )
    prompt = f"""Write an original narration script for {'a YouTube Short' if kind == 'short' else 'a long YouTube video'}.
Niche: {niche}. {guide(niche)}
Topic: {topic['topic']}
Angle: {topic.get('angle', '')}

Rules:
- Total narration {lo}-{hi} words, split into {slo}-{shi} segments of roughly equal length.
- {style}
- Accurate and specific. If unsure of a number, leave it out. No made-up quotes or studies.
- Plain spoken English. No emojis, no stage directions, no markdown in the narration.
- {VISUAL_RULES}

Return JSON exactly like:
{{
  "title": "catchy but honest title, max 70 characters, no clickbait lies",
  "description": "2-3 sentence YouTube description",
  "tags": ["8-12 relevant tags"],
  "hashtags": ["#3", "#relevant", "#hashtags"],
  "thumbnail_text": "2-4 punchy words",
  "segments": [{{"text": "narration...", "visuals": ["exact subject", "close match", "broad scene"], "specific": true}}]
}}"""
    script = llm.ask(prompt)
    return fact_check(script, niche)


def extend(script, niche, extra_words):
    """Make a too-short Short longer by about extra_words, keeping it accurate."""
    prompt = f"""This YouTube Short script is too short. Add about {extra_words} more words of
genuinely interesting, accurate detail (not filler, not repetition) so it flows naturally,
keeping the hook at the start and the payoff at the end. You may add new segments or
lengthen existing ones. Keep the same JSON structure, including each segment's
'visuals' and 'specific'. Return only the JSON.

{json.dumps(script, ensure_ascii=False)}"""
    try:
        longer = llm.ask(prompt)
        if len(" ".join(s.get("text", "") for s in longer.get("segments", [])).split()) > \
                len(" ".join(s["text"] for s in script["segments"]).split()):
            return longer
    except Exception as e:  # noqa: BLE001
        print(f"[script] lengthening failed: {e}")
    return script


def fact_check(script, niche):
    prompt = f"""You are a careful science fact-checker for a {niche} education channel.
Check every claim in this video script. Fix anything wrong, exaggerated or unverifiable
by rewriting that sentence to be accurate (keep the same tone and roughly the same length).
Speculative ideas must be clearly framed as ideas. Also fix any spelling or grammar mistakes in the title,
description and narration, and make sure the title only promises what the video shows. Keep the JSON structure identical
and keep each segment's 'visuals' and 'specific'. Return only the corrected JSON.

{json.dumps(script, ensure_ascii=False)}"""
    try:
        checked = llm.ask(prompt)
        if checked.get("segments") and len(checked["segments"]) >= len(script["segments"]) // 2:
            return checked
    except Exception as e:  # noqa: BLE001
        print(f"[script] fact-check pass failed, keeping draft: {e}")
    return script


def validate(script):
    segs = [s for s in script.get("segments", []) if str(s.get("text", "")).strip()]
    if len(segs) < 3:
        raise ValueError("Script has too few segments")
    for s in segs:
        s["text"] = " ".join(str(s["text"]).split())
        vis = s.get("visuals") or s.get("visual") or []
        if isinstance(vis, str):
            vis = [vis]
        s["visuals"] = [str(v).strip() for v in vis if str(v).strip()][:4]
        s["specific"] = bool(s.get("specific", False))
    script["segments"] = segs
    script["title"] = str(script.get("title", "Untitled"))[:95]
    script.setdefault("description", "")
    script.setdefault("tags", [])
    script.setdefault("hashtags", [])
    script.setdefault("thumbnail_text", script["title"][:30])
    return script
