# WorkTime v1.0

Employee time and activity tracker with **no own server**. Each employee computer runs a small app that sends a daily report to the company's own **Google Sheet**. Screenshots go to the company's **Google Drive**.

## What the manager sees in the Google Sheet

| Tab | What it shows |
|---|---|
| Live | Each employee: Active / Idle / Offline now, current app and window, active time today |
| Daily | One row per employee per day: start, end, active, idle, breaks, PC on, activity %, top apps, top websites, active periods, break periods |
| Apps YYYY-MM | Time per app, per website and per window title, per employee per day |
| Hourly YYYY-MM | Each hour: active minutes, activity %, main app |
| Screens YYYY-MM | Screenshot time, app, window, activity %, "View" link to the image in Drive |
| Employees | Computers seen. Type a proper name in "Display name" to rename an employee |
| Settings | Screenshots on/off, interval, blur, titles on/off, idle limit, upload interval, screenshot retention |
| Report | Pick From/To dates: total active/idle/breaks per employee, plus app and website totals |

### Definitions

| Term | Meaning |
|---|---|
| PC on | Minutes the app was running (computer on and signed in) |
| Active | Minutes with keyboard/mouse input, plus pauses shorter than the idle limit (default 5 min, e.g. reading) |
| Idle | PC on minus Active |
| Breaks | Idle gaps between two active periods |
| Activity % | Share of 10-second checks with keyboard/mouse input, during active time |
| Website | Taken from the browser tab title (e.g. "Gmail"), not the full URL |

**Not recorded:** keystrokes, typed text, passwords, microphone, camera.

## Setup (manager, once, about 15 minutes)

### 1. Google Sheet
1. Create a new Google Sheet named `WorkTime` with the Google account that should own the data.
2. **Extensions > Apps Script**. Delete the sample code. Paste all of [`google-sheet/Code.gs`](google-sheet/Code.gs). Save.
3. In the code, change `SECRET` to a long random text (20+ characters). Save.
4. In the toolbar choose the function **setup** and click **Run**. Allow the permissions (Sheets, Drive, triggers).
5. **Deploy > New deployment**. Type: **Web app**. Execute as: **Me**. Who has access: **Anyone**. **Deploy**.
6. Copy the **Web app URL** (ends with `/exec`).

"Anyone" is needed because the employee apps are not signed in to Google. Without the SECRET the web app accepts nothing.

### 2. Build the installer
Do it on GitHub (no Python on your PC needed):
1. Put this folder in a **private** GitHub repository. The build stops on a public repository, because anyone could download the installer and its key.
2. Repo **Settings > Secrets and variables > Actions > New repository secret**:
   - `WORKTIME_URL` = the Web app URL
   - `WORKTIME_KEY` = the SECRET text
3. **Actions > Build WorkTime app > Run workflow**. After about 10 minutes, download **WorkTimeSetup-Windows** from the run's Artifacts.

Or build on a Windows PC: `cd agent`, `pip install -r requirements.txt pyinstaller`, set `WORKTIME_URL` and `WORKTIME_KEY`, then `python build_agent.py`. Then compile `installer\worktime.iss` with Inno Setup 6.

### 3. Install on employee PCs
- Double-click `WorkTimeSetup.exe`. It shows the employee notice, installs, and starts. No admin rights needed. It starts again at every sign-in.
- Silent install for many PCs: `WorkTimeSetup.exe /VERYSILENT /SUPPRESSMSGBOXES`
- Before giving it out, fill the `[PLACEHOLDER]` lines in `installer/notice.txt`.

**Never share the installer outside the company.** It contains the key to your Sheet.

## Changing settings later
Edit the **Settings** tab. The apps pick up changes at their next report (within `upload_minutes`). No reinstall needed.

## After you change Code.gs
Go to **Deploy > Manage deployments > Edit (pencil) > Version: New version > Deploy**. The URL stays the same.

## Limits

| Item | Note |
|---|---|
| Google quotas | Apps Script free accounts: [PLACEHOLDER: check current quotas at developers.google.com/apps-script/guides/services/quotas]. With 10-minute reports and screenshots, about 12 calls per employee per hour |
| Drive space | One screenshot is about 100-300 KB (assumption, depends on the screen). 4 per hour x 8 hours x 10 employees = 320 a day, roughly 32-96 MB per day. Old ones are deleted after `screenshot_keep_days` |
| Offline PCs | Data is kept on the PC and sent when the internet is back (last 14 days) |
| macOS | Screenshots and window titles need Screen Recording and Accessibility permission (System Settings > Privacy & Security) |
| Legal | Tell employees in writing (the installer notice does this). Check India's DPDP Act 2023 with your legal advisor |

## Files

| Path | Purpose |
|---|---|
| `agent/worktime_agent.py` | Employee app: tracking, upload, screenshots, tray icon |
| `agent/wt_day.py` | Daily calculations (active, idle, breaks, hourly, apps) |
| `agent/wt_platform.py` | OS helpers: idle time, app in front, screenshot, user name |
| `agent/build_agent.py` | Builds the app with the URL + key baked in |
| `google-sheet/Code.gs` | Google Sheet backend |
| `installer/` | Windows installer script and employee notice |
| `tests/` | `node tests/test_sheet.js` tests Code.gs with mocked Google services |

## Test status
- Tested on Linux (virtual display): tracking, breaks, apps/websites, screenshots, upload, resend, packaged app. Code.gs tested against mocked Google services (27 checks).
- **Not tested yet:** Windows, macOS, real Google Apps Script and Drive, the installer, the GitHub Actions run.
