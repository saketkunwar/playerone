# Narration for the CAPME tour

One file per chapter, named by the chapter id: `phone.mp3`, `every-screen.mp3`, `you-decide.mp3`, `conflict.mp3`,
`unseen.mp3`, `report.mp3`, `where-it-stands.mp3`. A chapter plays its file when it exists and the tour is playing, and
shows a small player; a missing file is skipped. The lines to read are in `showcase/NARRATION.md`.

After adding files, rebuild: `.venv/bin/python scripts/showcase/build_showcase.py --only capme`.
