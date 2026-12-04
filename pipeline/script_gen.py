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
    "one surprising fact explained step by step, cause and effect",
    "a myth most people believe, and the real science",
    "a 'what would happen if...' thought experiment grounded in real science",
    "a recent or famous discovery and why it matters",
    "a comparison of scale that is hard to imagine",
    "a mystery scientists are still trying to solve",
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


# The 5 hook types. Each original Short in a batch gets a different one, so the
# channel never feels like a template.
HOOK_TYPES = {
    "action scene": "Open mid-action: drop the viewer into a moment as it happens.",
    "surprising number": "Open with one surprising, true number and what it means.",
    "direct question": "Open with a direct question the viewer can't answer yet.",
    "sensory moment": "Open with what you would see, hear or feel if you were there.",
    "myth correction": "Open by naming a common belief, then say it is wrong.",
}

BANNED_PHRASES = [
    "in a world where", "little did they know", "buckle up", "delve", "tapestry",
    "unbelievable", "scientists are baffled", "let's dive in", "let us dive in",
    "mind-blowing", "mind blowing", "nature is amazing", "but here's the thing",
    "and that's not all", "did you know", "in this video", "hey guys", "smash that",
]

WRITING_RULES = f"""
- Short, spoken sentences. Concrete nouns and verbs. One subject, explained through
  cause and effect: say WHY, not just what. Never a list video ("5 facts about...").
- Write numbers the way they are spoken ("about two hundred million years", "ten
  thousand kilometres"). No tongue-twisters.
- Never use these phrases: {", ".join(f'"{b}"' for b in BANNED_PHRASES)}.
- ACCURACY: only real species, behaviours, timelines and physics, based on current
  science. Mark uncertain or debated points ("we think", "the evidence suggests").
  A "what if" idea must be framed as speculation grounded in real science.
  If unsure of a number, leave it out.
- The narrator is a storyteller, not a scientist. NEVER invent quotes, researchers,
  studies, or "experts say" claims.
- No distress bait: no lingering on suffering, gore or rescue drama. Predation or death
  only when it explains the biology, told with restraint.
- Pauses: to let a big moment land, set "pause_after": 0.5 or 1 on that segment
  (max a few per video). Never write pause markers in the text.
- Plain spoken English. No emojis, no stage directions, no markdown in the narration."""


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
not a common "top facts" item and not a list. Prefer one specific species, object or event.
Also state its ORIGINAL ANGLE: one clear idea a viewer could not get from the top 5
existing YouTube videos on this subject.
Return JSON: {{"topic": "...", "angle": "{angle}", "original_angle": "one sentence", "why_interesting": "..."}}"""
    topic = llm.ask(prompt)
    if _too_similar(str(topic.get("topic", "")), recent):
        print(f"[script] '{topic.get('topic')}' is too close to an old video, asking again")
        topic = llm.ask(prompt + "\nYour first idea was too close to an old video. Pick a clearly different subject.")
    return topic


def related_topics(long_script, niche, history, count):
    """Topics for the original Shorts of a batch: side stories of today's long video
    (a different species/object or a surprising connection), not a repeat of it."""
    recent = [h["title"] for h in history[-300:]] + [h.get("topic", "") for h in history[-300:]]
    recent = [t for t in dict.fromkeys(recent) if t]
    covered = " ".join(x["text"] for x in long_script["segments"])[:4000]
    prompt = f"""Today's long YouTube video is "{long_script['title']}" ({niche}).
Its narration: {covered}

Suggest {count} topics for separate 50-60 second YouTube Shorts that are RELATED to it
but do NOT repeat its content: a side story, a different species or object, or a
surprising connection, so a viewer who likes the Short wants to watch the long video.
Each must be one true, checkable idea, little-known, and different from each other.
Do not repeat any of these earlier videos: {json.dumps(recent[-150:], ensure_ascii=False)}
Return JSON: {{"topics": [{{"topic": "...", "original_angle": "one sentence", "connection": "how it links to the long video"}}]}}"""
    try:
        topics = [t for t in llm.ask(prompt).get("topics", []) if isinstance(t, dict) and t.get("topic")]
        return [t for t in topics if not _too_similar(str(t["topic"]), recent)][:count]
    except Exception as e:  # noqa: BLE001
        print(f"[script] related topics failed: {e}")
        return []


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


def write_script(kind, niche, topic, hook_type=None):
    fmt = config.FORMATS[kind]
    lo, hi = fmt["words"]
    slo, shi = fmt["segments"]
    if kind == "short":
        hook_type = hook_type or random.choice(list(HOOK_TYPES))
        style = (
            f"HOOK ({hook_type}): {HOOK_TYPES[hook_type]} The first sentence is the hook, "
            "max 12 words, spoken in under 2 seconds. ONE idea only. Every 2-3 sentences "
            "add a new surprise. PAYOFF in the last 5 seconds: the answer or reveal the hook "
            "promised. LOOP: where possible the last sentence flows naturally back into the "
            "first, so a replay sounds continuous. No calls to subscribe, no outro."
        )
    else:
        style = (
            "LONG-FORM STRUCTURE: HOOK (first 5 seconds): open mid-action or with a "
            "surprising true fact that raises a question. No intro, no greeting, no "
            "channel name. Follow ONE subject through cause and effect. RE-HOOK every "
            "45-60 seconds (about every 120-150 words) with a new question or higher stakes. "
            "4-6 chapters: put a 'chapter' field (2-5 word name) on the FIRST segment of each "
            "chapter; the first one is 'Intro'. Each chapter must contain one self-contained "
            "passage of 100-135 words (hook then reveal) that makes sense on its own as a "
            "Short: give all segments of that passage the same 'clip' number (1, 2, 3...). "
            "PAYOFF: answer the opening question, then end on an insight that changes how "
            "the viewer sees the topic. No subscribe begging."
        )
    original = topic.get("original_angle") or topic.get("connection") or ""
    prompt = f"""Write an original narration script for {'a YouTube Short' if kind == 'short' else 'a long YouTube video'}.
Niche: {niche}. {guide(niche)}
Topic: {topic['topic']}
Angle: {topic.get('angle', '')}
Original angle (the idea viewers can't get from the top 5 videos): {original}

Rules:
- Total narration {lo}-{hi} words, split into {slo}-{shi} segments of roughly equal length.
- {style}{WRITING_RULES}
- {VISUAL_RULES}

Return JSON exactly like:
{{
  "original_angle": "one sentence",
  "takeaway": "one sentence: what the viewer leaves knowing",
  "title": "working title, under 60 characters",
  "description": "2-3 sentences. The first sentence must contain the main search words people would type to find this (e.g. the species or object name).",
  "sources": [{{"claim": "a key claim from the script", "source": "publisher and page/paper name", "url": "https://... a real page you are sure exists (NASA, USGS, museum, university, journal)"}}],
  "pinned_question": "one question for viewers to answer in the comments",
  "tags": ["5-8 search phrases people actually type, from specific to broad"],
  "hashtags": ["#3", "#relevant", "#hashtags"],
  "thumbnail_text": "1-3 words for a thumbnail with one subject and one emotion",
  "headline": "3-6 punchy, true words shown on screen in the first 2 seconds of a Short (e.g. A FROG THAT FREEZES SOLID)",
  "segments": [{{"text": "narration...", "visuals": ["exact subject", "close match", "broad scene"], "specific": true, "chapter": "", "clip": 0, "pause_after": 0}}]
}}
Give 3-5 sources."""
    script = llm.ask(prompt)
    script = fact_check(script, niche)
    script = remove_banned(script)
    script["title"] = best_title(script, kind) or script.get("title", "")
    script["hook_type"] = hook_type or "long-form"
    script["sources"] = verify_sources(script.get("sources"))
    return script


def _banned_in(text):
    low = text.lower().replace("\u2019", "'")
    return [b for b in BANNED_PHRASES if b in low]


def remove_banned(script):
    """Rewrite any sentence that uses a banned phrase; as a last resort cut the phrase."""
    bad = [i for i, x in enumerate(script.get("segments", [])) if _banned_in(str(x.get("text", "")))]
    if bad:
        print(f"[script] rewriting {len(bad)} segment(s) that used banned phrases")
        texts = {i: script["segments"][i]["text"] for i in bad}
        try:
            r = llm.ask("Rewrite each text so it says the same thing without these phrases: "
                        f"{BANNED_PHRASES}. Keep it spoken, accurate and the same length. "
                        'Return JSON: {"texts": {"<number>": "new text"}}\n'
                        + json.dumps(texts, ensure_ascii=False))
            for k, v in (r.get("texts") or {}).items():
                if str(k).isdigit() and int(k) in texts and isinstance(v, str) and v.strip():
                    script["segments"][int(k)]["text"] = v
        except Exception as e:  # noqa: BLE001
            print(f"[script] banned-phrase rewrite failed, cutting phrases: {e}")
    for field_holder, key in [(x, "text") for x in script.get("segments", [])] + \
            [(script, "title"), (script, "description")]:
        val = str(field_holder.get(key, ""))
        for b in _banned_in(val):
            val = re.sub(re.escape(b) + r"[,:!.]?\s*", "", val, flags=re.I)
        field_holder[key] = val.strip()
    return script


def verify_sources(sources):
    """Keep only sources whose web page really opens, so no invented references
    end up in a description."""
    import requests
    ok = []
    for src in sources or []:
        if not isinstance(src, dict):
            continue
        url = str(src.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        if config.FAKE:
            ok.append(src)
            continue
        try:
            r = requests.get(url, timeout=15, allow_redirects=True, stream=True,
                             headers={"User-Agent": "Mozilla/5.0 (source check)"})
            r.close()
            # 401/403/429: the site blocks robots but the page is there. 404 = made up.
            if r.status_code < 400 or r.status_code in (401, 403, 429):
                ok.append({"claim": str(src.get("claim", ""))[:200],
                           "source": str(src.get("source", ""))[:120], "url": r.url})
            else:
                print(f"[sources] dropped (HTTP {r.status_code}): {url}")
        except Exception as e:  # noqa: BLE001
            print(f"[sources] dropped ({type(e).__name__}): {url}")
    print(f"[sources] {len(ok)} checked source(s) kept")
    return ok


def best_title(script, kind):
    """Write several honest, clickable titles and keep the strongest one."""
    limit = 50 if kind == "short" else 60
    text = " ".join(s.get("text", "") for s in script.get("segments", []))[:3000]
    prompt = f"""Write 6 YouTube titles for this {'Short' if kind == 'short' else 'video'}, then pick the best.
Rules: max {limit} characters; put the key subject (species/object name) near the start;
create a curiosity gap or show a surprising number/contrast; must be 100% true to the
script (no promise the video doesn't deliver, no ALL CAPS, max one '?' or '!');
plain words a 12-year-old understands.
Script: {text}
Return JSON: {{"titles": ["..."], "best": 0}}"""
    try:
        r = llm.ask(prompt)
        titles = [t for t in r.get("titles", []) if isinstance(t, str) and 10 < len(t) <= limit + 10]
        if titles:
            i = r.get("best", 0)
            return titles[i] if isinstance(i, int) and 0 <= i < len(titles) else titles[0]
    except Exception as e:  # noqa: BLE001
        print(f"[script] title step failed, keeping the draft title: {e}")
    return None


def extend(script, niche, extra_words):
    """Make a too-short script longer by about extra_words, keeping it accurate."""
    prompt = f"""This YouTube video script is too short. Add about {extra_words} more words of
genuinely interesting, accurate detail (not filler, not repetition) so it flows naturally,
keeping the hook at the start and the payoff at the end. You may add new segments or
lengthen existing ones. Keep the same JSON structure, including each segment's
'visuals', 'specific' and 'pause_after'. Follow these rules:{WRITING_RULES} Return only the JSON.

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
Speculative ideas must be clearly framed as ideas, and debated points must be hedged
("we think", "the evidence suggests"). Remove any invented quote, researcher, study or
"experts say" claim. Drop any source you are not sure really exists. Also fix any spelling or grammar mistakes in the title,
headline, description and narration, and make sure the title and headline only promise what the video shows. Keep the JSON structure identical
and keep each segment's 'visuals', 'specific', 'chapter', 'clip' and 'pause_after'. Return only the corrected JSON.

{json.dumps(script, ensure_ascii=False)}"""
    try:
        checked = llm.ask(prompt)
        if checked.get("segments") and len(checked["segments"]) >= len(script["segments"]) // 2:
            return {**script, **checked}   # keep any field the checker dropped
    except Exception as e:  # noqa: BLE001
        print(f"[script] fact-check pass failed, keeping draft: {e}")
    return script


PAUSE_RE = re.compile(r"\[\s*pause[^\]]*?([\d.]+)?\s*s?\s*\]", re.I)


def _split_pauses(seg):
    """'text [PAUSE 1s] more' -> two segments, the first with pause_after=1."""
    parts, out, pos = list(PAUSE_RE.finditer(str(seg.get("text", "")))), [], 0
    text = str(seg.get("text", ""))
    for m in parts:
        chunk = text[pos:m.start()].strip()
        try:
            p = float(m.group(1) or 0.5)
        except ValueError:
            p = 0.5
        if chunk:
            out.append({**seg, "text": chunk, "pause_after": p})
        elif out:
            out[-1]["pause_after"] = p
        pos = m.end()
    rest = text[pos:].strip()
    if rest:
        out.append({**seg, "text": rest})
    for k, o in enumerate(out):   # chapter only on the first piece
        if k:
            o["chapter"] = ""
    return out


def validate(script):
    pieces = []
    for x in script.get("segments", []):
        if isinstance(x, dict):
            pieces += _split_pauses(x)
    segs = [s for s in pieces if str(s.get("text", "")).strip()]
    if len(segs) < 3:
        raise ValueError("Script has too few segments")
    for s in segs:
        s["text"] = " ".join(str(s["text"]).split())
        vis = s.get("visuals") or s.get("visual") or []
        if isinstance(vis, str):
            vis = [vis]
        s["visuals"] = [str(v).strip() for v in vis if str(v).strip()][:4]
        s["specific"] = bool(s.get("specific", False))
        s["chapter"] = str(s.get("chapter") or "").strip()[:40]
        try:
            s["clip"] = int(s.get("clip") or 0)
        except (TypeError, ValueError):
            s["clip"] = 0
        try:
            s["pause_after"] = min(1.5, max(0.0, float(s.get("pause_after") or 0)))
        except (TypeError, ValueError):
            s["pause_after"] = 0.0
    script["segments"] = segs
    script["title"] = str(script.get("title", "Untitled"))[:95]
    script.setdefault("description", "")
    script.setdefault("tags", [])
    script.setdefault("hashtags", [])
    script.setdefault("thumbnail_text", script["title"][:30])
    script["headline"] = str(script.get("headline") or "").strip()[:45]
    script["tags"] = [str(t) for t in script.get("tags", [])][:8]
    script.setdefault("sources", [])
    script["pinned_question"] = str(script.get("pinned_question") or "").strip()
    return script
