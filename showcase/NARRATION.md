# Voice lines for the showcase

Read these in your own voice. One file per line, MP3, saved under the name shown. Each chapter of the CAPME tour stays on
screen for 16 seconds, so keep each clip under about 14 seconds (roughly 35 words). Every fact below is from the recording.

Save the CAPME clips in `showcase/capme/public/audio/`, then run
`.venv/bin/python scripts/showcase/build_showcase.py --only capme`.

## CAPME tour

**phone.mp3**
> I was away from my desk, so I asked from my phone. CAPME gave one answer: the phone shows a glance, and the desk shows the full audit of the same answer.

**every-screen.mp3**
> The model writes the facts once. CAPME's compiler decides how they look: the two key steps on the phone, every step and its source on the desk. No model is asked twice.

**you-decide.mp3**
> The agent asks before it acts. Here it wanted to make the engine's read-only copy writable. I said no. Every request and every answer is kept.

**conflict.mp3**
> I told it to carry on, but the turn was cancelled with checks still open. CAPME flags that as a conflict, with a warning tone, so a tidy summary can't hide it.

**unseen.mp3**
> Seven commands ran without asking first. CAPME caught them afterwards and put a review in front of me, on the phone and on the desk.

**report.mp3**
> Back at the desk, the catch-up report sums up the week. Every line opens the turn it came from, so the summary is where I start digging, not where I stop.

**where-it-stands.mp3**
> This was CAPME's second real project, after a very simple sudoku app. We got the approval flow wrong a few times and fixed CAPME along the way. It needs more projects like this one.

## Garage notebook (optional)

The garage replay already supports one clip per run of the mallet and gada demos: see
`showcase/garage/audio/README.md` for the file names, and `apps/garage-notebook/notebook/demos/recorded/<demo>.audio.json`
for the lines.
