# Setup guide (about 45 minutes, once)

Everything here is free. You only do this once. After that, GitHub makes and
uploads one YouTube Short and one long video every day at 14:00 UTC.

You will collect a few "keys" (long passwords that let the robot use free
services) and paste them into GitHub. Keep a notepad open to collect them.

| Key name (exact) | Where it comes from | Needed? |
|---|---|---|
| `GEMINI_API_KEY` | Google AI Studio | Yes (writes the scripts) |
| `PIXABAY_API_KEY` | Pixabay | Yes (free stock video and photos) |
| `YT_CLIENT_ID` | Google Cloud | Yes (to upload) |
| `YT_CLIENT_SECRET` | Google Cloud | Yes (to upload) |
| `YT_REFRESH_TOKEN` | OAuth Playground | Yes (to upload) |
| `PEXELS_API_KEY` | Pexels | Optional (only if Pexels gives you a key) |
| `GROQ_API_KEY` | Groq | Optional (backup script writer) |

---

## Step 1. Make your YouTube channel

1. Go to youtube.com, sign in with the Google account you want to use.
2. Click your picture (top right) → **Create a channel**. Pick a name and picture.
3. Go to https://www.youtube.com/verify and verify your phone number.
   (This unlocks custom thumbnails and videos longer than 15 minutes.)

## Step 2. Gemini key (free script writer)

1. Open https://aistudio.google.com/apikey and sign in.
2. Click **Create API key** → copy it. This is `GEMINI_API_KEY`.

## Step 3. Pixabay key (free stock video and photos)

1. Open https://pixabay.com/accounts/register/ and make a free account (confirm the email).
2. While logged in, open https://pixabay.com/api/docs/ and scroll to **Parameters**.
   Your key is shown in green next to `key`. Copy it. This is `PIXABAY_API_KEY`.

No key needed for the other two sources the robot uses: NASA's image library
(public domain) and Wikimedia Commons (only photos that are public domain or CC BY,
and the photographer is credited in each video's description automatically).

(Optional) Pexels: Pexels has paused new API keys. If they reopen, get one at
https://www.pexels.com/api/ and add it as `PEXELS_API_KEY` for even more video.

(Optional) Groq: https://console.groq.com/keys → **Create API key**. This is `GROQ_API_KEY`.

## Step 4. Google Cloud (permission to upload to YouTube)

Use the **same Google account** as your YouTube channel.

1. Open https://console.cloud.google.com/projectcreate → name it `youtube-bot` → **Create**.
   Make sure `youtube-bot` is selected in the top bar.
2. Open https://console.cloud.google.com/apis/library/youtube.googleapis.com → **Enable**.
3. Open https://console.cloud.google.com/auth/overview → **Get started**.
   - App name: `youtube-bot`. Support email: your email. **Next**.
   - Audience: **External**. **Next**. Contact email: your email. **Next**, agree, **Create**.
4. Left menu **Audience** → under "Publishing status" click **Publish app** → **Confirm**.
   (Important: if you skip this, the upload permission stops working after 7 days.)
5. Left menu **Clients** → **Create client**.
   - Application type: **Web application**. Name: `youtube-bot`.
   - Under **Authorized redirect URIs** click **Add URI** and paste exactly:
     `https://developers.google.com/oauthplayground`
   - **Create**. Copy the **Client ID** (`YT_CLIENT_ID`) and **Client secret** (`YT_CLIENT_SECRET`).

## Step 5. Get the refresh token (lets the robot upload while you sleep)

1. Open https://developers.google.com/oauthplayground
2. Click the gear ⚙ (top right) → tick **Use your own OAuth credentials** →
   paste your Client ID and Client secret → close the box.
3. On the left, in the box "Input your own scopes", paste:
   `https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.force-ssl`
   → **Authorize APIs**.
4. Pick your channel's Google account. You'll see "Google hasn't verified this app".
   That's normal because it's your own app: click **Advanced** → **Go to youtube-bot (unsafe)** → **Continue**.
   If it asks which channel, choose your YouTube channel.
5. Back in the Playground, click **Exchange authorization code for tokens**.
6. Copy the **Refresh token**. This is `YT_REFRESH_TOKEN`.

## Step 6. Put the keys into GitHub

1. Open https://github.com/aravind384384/daily-youtube-pipeline/settings/secrets/actions
2. For each key: click **New repository secret**, type the exact name from the table,
   paste the value, **Add secret**.

## Step 7. Test run (makes videos but does NOT upload)

1. Open https://github.com/aravind384384/daily-youtube-pipeline/actions
2. Click **Daily videos** on the left → **Run workflow** → untick "Upload to YouTube" → **Run workflow**.
3. Wait (the long video takes 20 to 40 minutes). Click the run, scroll down to
   **Artifacts**, download the zip, and watch both videos.

## Step 8. First real upload, and the "locked private" check

1. Run it again with the upload box ticked.
2. Open YouTube Studio → Content. If the new videos say **"Locked (private)"**,
   it's because Google first wants to review new upload apps. It's free:
   fill in https://support.google.com/youtube/contact/yt_api_form ("YouTube API
   Services – Audit and Quota Extension"), saying it's a personal app that uploads
   your own original videos to your own channel.
3. Until Google approves it, turn auto-upload off and upload by hand:
   GitHub repo → Settings → Secrets and variables → Actions → **Variables** tab →
   New variable `AUTO_UPLOAD` = `false`. Each day, download the videos from the
   Actions page and upload them in YouTube Studio (the title and description are
   in the `.json` file next to each video). Delete the variable once approved.

---

## Weekly 15-minute check (strongly advised)

YouTube does not pay channels that look mass-produced or contain mistakes.
Once a week:
- Watch a couple of the week's videos. Delete any with a wrong fact or bad footage.
- Reply to comments (it helps growth a lot).
- Look at YouTube Studio → Analytics: which niche gets the most views? You can
  focus on it with the `NICHES` variable, e.g. `space,dinosaurs`.

## Add your own topics

Open https://github.com/aravind384384/daily-youtube-pipeline/edit/main/topics.txt,
add lines like `space: Why is Venus hotter than Mercury?`, then click
**Commit changes** (green button) and **Commit changes** again. The robot uses your
ideas first, each one once. The `niches:` line in the same file controls which
subjects it rotates through.

## Optional settings (Actions → Variables tab)

| Variable | Example | What it does |
|---|---|---|
| `NEW_SHORTS` | `2` | Brand-new Shorts per day (plus the clips) |
| `CLIPS_PER_LONG` | `3` | Shorts cut from each day's long video |
| `UPLOAD_PRIVACY` | `public` / `unlisted` / `private` | How new videos are posted |
| `AUTO_UPLOAD` | `false` | Make videos but don't upload |
| `KOKORO_VOICES` | `am_michael,af_heart` | Narrator voice(s), picked at random each video |
| `BACKGROUND_MUSIC` | `off` | Turn off the soft background music |
| `DECLARE_SYNTHETIC_MEDIA` | `true` | Ticks YouTube's "altered or synthetic content" label |

**Your own music:** download tracks from YouTube Studio → Audio Library (free to
use on YouTube) and put the mp3 files in the `assets/music/` folder of the repo.
The robot picks one at random. Without them it makes a soft original ambient track.

**Change the time:** edit the `cron` line in `.github/workflows/daily.yml`
(`0 14 * * *` means 14:00 UTC every day).

## Free limits to know

- GitHub gives private repos 2,000 free minutes a month. A day's two videos use
  about 30 to 45 minutes, so ~1,000 to 1,400 a month. Check usage at
  https://github.com/settings/billing.
- YouTube allows about 6 API uploads a day for free. We use 2.
- Gemini's free tier is plenty for 2 scripts a day.

## Copyright rules (please read)

- Never add movie clips, trailers, teasers, TV, or other people's YouTube videos.
  These get copyright strikes (3 strikes = channel deleted) and can never earn money.
- The robot only uses Pixabay and Pexels (free licenses), NASA (public domain) and
  Wikimedia Commons photos that are public domain or CC BY (credited), and makes
  its own narration and music.
