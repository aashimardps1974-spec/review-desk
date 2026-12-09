# Review Desk, OpenAI edition

The same Review Desk app, but the new design image is made by OpenAI's image models. Your poster and the changes you ticked (or typed) are sent to OpenAI, and the edited image is shown in the before/after slider.

OpenAI also writes the review points and answers Ask Desk, so you need only one key.

## Run it on your computer (Windows)

1. Create an API key at https://platform.openai.com/api-keys (the account needs billing credit).
2. Double-click `run.bat`. The first time it creates `.env` and opens it: paste your key after `OPENAI_API_KEY=`, save, close.
3. Double-click `run.bat` again. Open http://127.0.0.1:8000. Never run it twice at once.

## Put it online (works on phone and computer, with voice and downloads)

Phones only allow the microphone and saving on secure (https) sites, so use a host that gives you an https link. Render has a free plan:

1. Put this folder on GitHub (a private repo is fine). `.env` is excluded by `.gitignore`, so your key is NOT uploaded.
2. Go to https://render.com, sign in with GitHub, click New, then Blueprint, and choose the repo. Render reads `render.yaml`.
3. When it asks, fill in `OPENAI_API_KEY` (your key) and `APP_PASSWORD` (a password you make up). Click Apply.
4. After a few minutes Render shows your link, like https://review-desk-xxxx.onrender.com . Open it on any device and enter the password.

`APP_PASSWORD` matters: without it, anyone with the link could spend your OpenAI credit. `MAX_IMAGES_PER_HOUR` adds a second guard.
The free plan sleeps when unused, so the first load can take about a minute.

## Features by device

| Feature | Computer | Android | iPhone |
| --- | --- | --- | --- |
| Review, tick, own changes, new image | yes | yes | yes |
| Voice input (mic button) | Chrome, Edge | Chrome | limited, depends on Safari version |
| Spoken answers | yes | yes | yes |
| Download PNG, JPG, PDF, report | file saved | share sheet, then Save | share sheet, then Save Image or Save to Files |

## Notes

- Image models redraw the whole picture, so small text and logos can change slightly. Always check the result.
- `.env` options: `OPENAI_IMAGE_MODEL`, `OPENAI_IMAGE_QUALITY` (low, medium, high), `OPENAI_IMAGE_MODE` (auto, edit, generate), `OPENAI_TEXT_MODEL`.
