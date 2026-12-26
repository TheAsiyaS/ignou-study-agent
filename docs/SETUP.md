# Setup on Windows

Do steps 1 to 5 first. Steps 6 to 8 are optional.

## 1. Install
1. Install Python 3.12 or newer from python.org. Tick **Add python.exe to PATH**.
2. Unzip the project, for example to `C:\ignou-agent`. Open that folder in PowerShell.
3. Run:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m playwright install chromium
copy .env.example .env
```

In every command below, `python` means `.venv\Scripts\python`.

## 2. Free model key
1. Open https://aistudio.google.com/apikey and create a key. Do not add billing.
2. Open `.env` and paste the key after `GEMINI_API_KEY=`.
3. Check your own free limits in AI Studio. If they are lower than `GEMINI_RPM` and `GEMINI_RPD` in `.env`, lower those numbers.
4. Run `python -m ignou_agent doctor`.

## 3. Sign in
Run `python -m ignou_agent login`. A browser opens. Sign in to the LMS, then to Samarth. The agent does not read or save your password. It keeps the browser session in `data\browser`, so never share the `data` folder.

## 4. Download units
Run `python -m ignou_agent sync`. It opens one page every 1.5 seconds.

## 5. Write notes
1. Start with one unit: `python -m ignou_agent notes --course BEVAE-181 --limit 1`
2. Open the dashboard: `python -m ignou_agent dashboard`, then http://127.0.0.1:8000
3. Compare the notes with your textbook. If they are good, run `python -m ignou_agent notes`.

If the day's free calls run out, run the same command the next day. It continues from where it stopped.

Measure quality with a unit you downloaded:
`python -m evals.run --pdf data\source\BEVAE-181\B1-U1\unit.pdf --live`

## 6. Email
1. Turn on 2-Step Verification in your Google account.
2. Create an app password at https://myaccount.google.com/apppasswords
3. Fill in `SMTP_USER`, `SMTP_PASSWORD` (the app password) and `EMAIL_TO` in `.env`.

Without this, messages are saved as text files in `data\outbox`.

## 7. Google Drive
1. In Google Cloud Console, create a project and turn on the **Google Drive API**.
2. In **Google Auth Platform**, set the audience to **Personal** if it is offered. If you use **External** in **Testing**, add yourself as a test user. That sign-in ends after 7 days and you must repeat step 4.
3. Create an OAuth client of type **Desktop app**. Save its file as `data\drive_client.json`.
4. Run `python -m ignou_agent drive-login`, then set `DRIVE_ENABLED=true` in `.env`.
5. The next `notes` run uploads everything that is not in Drive yet.

The agent can only see files that it created in your Drive.

## 8. Daily run
`powershell -ExecutionPolicy Bypass -File scripts\schedule_windows.ps1`

It checks IGNOU at 8 AM. If the laptop was off, Windows runs it when the laptop is on again. This run checks the portals and sends emails. It does not write notes.

## If something fails

| Message | What to do |
|---|---|
| please log in again | `python -m ignou_agent login` |
| another run is still working | Wait for the other window to finish |
| Today's free model calls are used up | Run `notes` again tomorrow |
| no units were found | The LMS page may have changed. See `data\agent.log` |
| Past paper is not counted | The file is missing, or its printed session is different. The notes count only readable papers |
| Please check: ... on a note | The checker still found a problem after two repairs. Compare that part with the book |

## A new semester
Add the subjects to `config/courses.yaml` with their codes and past paper links. Finish the first semester before you change `semester`.
