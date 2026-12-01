# Audio for the replay

Each recorded run has a line to read aloud. The lines and file names are in
`notebook/demos/recorded/<demo id>.audio.json`.

Save a recording of run 3 of the mallet as `site/audio/joinery-mallet/03.mp3`, and so on. Then run
`python app.py export-site`. The replay plays a clip when its file exists and skips it when it does not,
so you can record some runs and not others. Audio files are not made or edited by any code here.
