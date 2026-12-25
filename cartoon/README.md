# Cartoon Shorts

The cartoon Shorts are made by hand (story, scenes, animation), then uploaded from here.

To upload one, push these two files to a `claude/project-thread-*` branch:

- `cartoon/queue/<date>-short-cartoon-<name>.mp4` (under 100 MB, GitHub's limit per file)
- `cartoon/queue/<date>-short-cartoon-<name>.json` with `title`, `description` and `tags`

The "Upload cartoon Short" workflow uploads it and schedules it for the next free publish
time. It skips any file already listed in `data/history.json`. Remove the video from the
branch before merging, so it doesn't stay in the repository.
