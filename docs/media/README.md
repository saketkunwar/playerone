# Media

Screenshots and silent demo videos. Add the audio yourself with the matching `narration.md`.

| Folder | What |
|---|---|
| `garage/video/` | `garage-notebook.mp4` (about 4 min, 1920x1080, no audio) and `narration.md` |
| `capme/video/` | `capme.mp4` (about 3 min, 1920x1080, no audio) and `narration.md` |
| `garage/` | stills: the real phone screenshot (Android 0.4.0), the replay stage, the CAPME audit page over the recording, paper pages |
| `capme/` | stills: an early desk and phone, and `wave4/`, `wave5/` review screenshots from the build (plain, with test paths; for reference, not for the video) |

## The videos

Each `narration.md` is split into scenes with a start time. A scene's length was set from its text at a calm
pace (about 138 words a minute), so reading each block at that pace fits the picture. If you read faster or
slower, trim or hold frames in the editor.

- **Garage video.** Replays the recorded hammer session on the exported replay site. The first sentences are the
  owner's own words. The sanding numbers are made up. No model calls are made.
- **CAPME video.** A real run of the desk against a throwaway backend, recorded in Chromium. The project,
  the file and its text are invented, and the coding agent is scripted. The approval card, the diff, the evidence
  check (the real `tev1:0.8b` classifier, run locally), the audit bundle check and the catch-up report are the real
  software. The backend, `data/` and HOME were temporary and were deleted afterwards.
- The phone card near the end of the CAPME video is a real screenshot from 27 Nov. It shows two of your own
  project names and paths (`voice_test`, `GarageNote`). Swap it before you publish if you do not want them visible.

## Re-recording

```bash
# garage (exports the replay site first)
PYTHONPATH=apps/garage-notebook .venv/bin/python apps/garage-notebook/app.py export-site /tmp/garage-site
.venv/bin/python scripts/capture_garage_video.py

# CAPME (needs Ollama serving tev1 on localhost, for the evidence check)
.venv/bin/python scripts/capture_capme_video.py
```

Each run records a continuous video in Chromium and uses about 1 GiB. Run one at a time. The helpers are in
`scripts/video_lib.py`. To change the story, edit the scene text in the capture script: the length of each scene
follows its narration.
