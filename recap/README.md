# Movie recap Shorts ("Cinema Explained")

Makes a vertical Short from movie clips the channel owner supplies:
AI voice (Kokoro) explaining what is happening or about to happen, word-by-word
subtitles under the picture, short moments with the movie's own sound, and a
beat-cut character edit at the end with the character's name.

## How a video gets made
1. ark puts clips in `Downloads\recap\<movie name>\` (cut from a copy they own or
   have legal access to; we never download movies).
2. Claude makes contact sheets to see the clips:
   `python -m recap.scan CLIPS_DIR SHEETS_DIR --every 2`
3. Claude writes a plan file (see `example_plan.json`): narration lines, which clip
   and second each line plays over, original-sound moments, and the edit shots.
4. Render: `python -m recap.make_recap PLAN.json --clips CLIPS_DIR --out OUT.mp4`
5. The MP4 goes back to ark's Downloads; ark reviews and uploads it in YouTube Studio.

## Copyright notes
- Keep the AI voice talking over most of the video; original-sound moments short
  (2 to 4 seconds each). The commentary is what makes it transformative.
- Use your own music file in the edit only if it is licensed for YouTube
  (e.g. YouTube Audio Library). Without one, an original beat is generated.
- Expect some Content ID claims anyway. That is why this runs on its own channel.
