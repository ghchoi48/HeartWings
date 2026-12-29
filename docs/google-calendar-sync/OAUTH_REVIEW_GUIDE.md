# 마음나래 (HeartWings) — Google Calendar review

마음나래 is a Korean desktop application for school counselors. Google Calendar is optional. Use a dedicated Google account and fictional events. Do not use student records or an existing counseling database.

[Homepage](https://xn--910bu6k7xbp1x.kr/) · [Privacy policy](https://xn--910bu6k7xbp1x.kr/privacy/#google)

## Start the review build

Install the review build supplied with the submission. Quit any running copy first. The launch flag shows the account connection button. It does not grant Google access. Use a new database path for the first run and the same path when restarting.

**Windows** — Open PowerShell in the folder containing the installed `maeumnarae.exe` and run

```powershell
.\maeumnarae.exe --show-google-connect --db "$env:LOCALAPPDATA\HeartWings-Review\review.db"
```

**macOS** — Copy 마음나래.app to Applications and run in Terminal

```sh
"/Applications/마음나래.app/Contents/MacOS/maeumnarae" --show-google-connect --db "$HOME/HeartWings-Review/review.db"
```

Follow the first-run prompts to create a local database. Set a local password, keep the recovery key private and skip importing records. No developer login, API key or Google credentials file is required. If the connection button is missing, quit the app and relaunch with the flag. If the app reports missing Google configuration, request the configured build from the developer.

## Connect and verify access

1. Open **캘린더** (Calendar) → **캘린더 목록** (Calendar list) → **구글 계정 연결** (Connect Google account).
2. Enter a local alias such as “Review” and select **브라우저에서 연결** (Connect in browser). Choose the test account and approve access in the system browser. Return to the app to confirm the connection.
3. Select an existing writable test calendar and click **추가** (Add). Leave a second calendar unselected and verify that its events do not appear. Check that an existing test event is visible.
4. Create “Review A” on the selected Google calendar, not the offline calendar. Verify it in Google Calendar on the web. Rename it in the app, verify the change on the web, then delete only this test event and verify its removal.
5. Add a calendar owned by another test account with permission to edit events. Create and edit a simple test event without guests. Verify the change on the web. A calendar shared as read-only should not allow edits.
6. Restart with the same command, unlock the database and check that the connected calendar is still available. Change a test event on the web and refresh in the app.
7. In **캘린더 목록**, choose **계정 연결 해제** (Disconnect account) next to the alias and confirm **연결 해제**. The account and its cached events disappear from this database. Check that the original test event still exists on Google. To revoke the Google grant separately, use [Google Account connections](https://myaccount.google.com/connections).

## Why the app requests these scopes

| Scope | Function |
| --- | --- |
| `openid` | Match the stable subject identifier to the local alias and prevent reconnecting a different account. The app does not request email or profile scopes. |
| `https://www.googleapis.com/auth/calendar.calendarlist.readonly` | List existing calendars and identify their access levels so the user can choose which to sync. The app does not modify calendar subscriptions. |
| `https://www.googleapis.com/auth/calendar.events` | Read, create, update and delete events on selected calendars as permitted. Read-only access cannot save changes. Owned-only access excludes writable shared calendars. App-created calendars exclude existing calendars. |

The app communicates directly with Google. Access tokens stay in memory. The encrypted local database stores refresh tokens and synced events separately from app backups. Connecting does not upload local counseling records. The calendar integration does not feed Google data into speech recognition, drafting or model training.
