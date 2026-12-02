# Daily YouTube pipeline

Every day makes one 8-10 minute video, cuts its 3 best moments into Shorts, and
makes 2 brand-new Shorts (6 uploads, the most YouTube's free daily API quota allows), about space, nature,
dinosaurs, animals, insects or birds (set in `topics.txt`), using only free tools, and uploads them to YouTube.

**First time? Follow [SETUP.md](SETUP.md).**

How each video is made:

1. **Topic**: picks the niche used least recently and asks Gemini (free tier) for a
   fresh topic and angle it hasn't covered (`data/history.json` remembers past videos).
2. **Script**: Gemini writes the narration, then a second pass fact-checks it.
   Groq is used as a backup if Gemini fails.
3. **Voice**: Kokoro, an open-source voice (Apache-2.0, commercial use allowed) that
   runs on the GitHub machine itself, so there is no character limit.
4. **Footage**: Pixabay stock video (Pexels too if you have a key), plus NASA
   public-domain images and Wikimedia Commons photos (CC0 / CC BY, credited)
   with a slow zoom, matched to each sentence.
5. **Edit**: ffmpeg cuts it together with word-by-word captions, a soft original
   ambient track (or your own tracks in `assets/music/`), and a thumbnail.
6. **Upload**: YouTube Data API, with title, description, tags, captions, thumbnail.

Runs on GitHub Actions every day at 14:00 UTC (`.github/workflows/daily.yml`).
Finished videos are also kept for 7 days under each run's **Artifacts**.

Run locally: `pip install -r requirements.txt` (plus ffmpeg), set the keys as
environment variables, then `python -m pipeline.main --kind short --no-upload`.
Offline smoke test with fake voice/footage:
`PIPELINE_FAKE=1 python -m pipeline.main --kind short --no-upload --script-file examples/sample_short.json`
