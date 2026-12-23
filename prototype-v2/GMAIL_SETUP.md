# Connect a test Gmail account

This lets the prototype send real emails to one test Gmail inbox, and read your replies from it.
It takes about 20 minutes, once.

Read this first:

- Every email goes to your **test inbox only**. It never goes to a client, insurer or staff address.
  The email starts with a line that says who it was meant for.
- Only a few cases a day go live (5 by default). All other cases stay in the mock inbox, as before.
- You can turn it off at any time. See the last section.

All commands run in a terminal in this folder:

```bat
cd prototype-v2
```

## Step 1. Make a test Gmail account

1. Go to https://accounts.google.com/signup.
2. Make a **new** Gmail account just for this demo. For example `yourname.renewals.demo@gmail.com`.
3. Do **not** use your personal account. Do **not** use a work or university account.
4. Stay signed in to this test account in your browser for the next steps.

## Step 2. Set up Google Cloud (once)

1. Go to https://console.cloud.google.com. Sign in with the **test** account.
2. At the top, click the project list. Click **New project**. Name it `renewal-prototype`. Click **Create**.
3. Make sure the new project is selected at the top.
4. Open **APIs & Services** > **Library**. Search for **Gmail API**. Click it. Click **Enable**.
5. Open **APIs & Services** > **OAuth consent screen** (it may be called **Google Auth Platform**).
   - User type: **External**. Click **Create** (or **Get started**).
   - App name: `Renewal prototype`. Support email: the test account. Developer email: the test account.
   - Save and continue.
6. Add the scopes. In **Scopes** (or **Data access**), click **Add or remove scopes**. Add these two:
   - `https://www.googleapis.com/auth/gmail.send`
   - `https://www.googleapis.com/auth/gmail.readonly`

   Save.
7. Add yourself as a test user. In **Test users** (or **Audience**), click **Add users**.
   Type the test account address. Save.
8. Leave the app in **Testing** mode. Do not publish it.
9. Open **APIs & Services** > **Credentials** (or **Clients**). Click **Create credentials** > **OAuth client ID**.
   - Application type: **Desktop app**. Name: `renewal-prototype-desktop`. Click **Create**.
10. Click **Download JSON**.
11. Save the file as:

    ```
    prototype-v2\secrets\gmail_credentials.json
    ```

    The `secrets` folder already exists. Rename the file to exactly `gmail_credentials.json`.

## Step 3. Sign in once

1. Run:

   ```bat
   .venv\Scripts\python -m app.gmail_auth
   ```

2. A browser window opens. Choose the **test** account.
3. Google says the app is not verified. This is normal in Testing mode. Click **Continue**.
4. Tick both boxes (send email, read email). Click **Continue**.
5. The terminal prints `Connected as <your test address>`. The token is saved in `secrets\gmail_token.json`.

## Step 4. Test the connection

1. Run:

   ```bat
   .venv\Scripts\python -m app.gmail_auth test
   ```

2. It sends one test email to the test inbox. It prints the 3 newest inbox subjects.
3. Open the test inbox in Gmail. You see the test email. You can delete it.

## Step 5. Turn it on

1. Open `.env` in this folder (copy `.env.example` to `.env` if you have none).
2. Set this line:

   ```
   EMAIL_MODE=gmail
   ```

3. Optional: `GMAIL_SANDBOX_TO=` sets a different inbox for the emails. Leave it blank.
   Blank means the test account itself. The app only reads the test account's inbox,
   so replies must arrive there.
4. Stop the server (Ctrl+C) and start it again (`run.bat`).
5. Check it works: open http://localhost:8001/api/gmail/status.
   You want `"working": true` and your test address in `"account"`.

## Step 6. Demo

1. Open **Demo tools**. Click **Run pipeline**.
2. Up to 5 notices arrive in the test inbox. Their subjects start with a case number, like `[RC-00001]`.
   The other notices stay in the mock inbox, as before.
3. In Gmail, open one notice. Click **Reply**. Type, for example: `Yes please renew, same plan. Thank you.`
   Click **Send**. Replying from the same test account is fine.
4. Wait about one minute. Or click **Check Gmail inbox** on the dashboard.
   (Without that button: send `POST /api/gmail/poll` from http://localhost:8001/docs.)
5. Open the case in the dashboard. Your reply is there. The case is classified and routed, like a simulated reply.
   The confirmation email also arrives in the test inbox, in the same Gmail thread.

Good to know:

- Each email starts with `[SANDBOX] Intended for: <address> (client)`. This shows who would get it in real life.
- A reply to a closed case is saved on the case, but not classified.
- An email that matches no case is noted once in the audit log as "Unmatched inbound email".
- Change the number of live cases a day on the **Configuration** page ("Live Gmail cases per day", 0 to 50).
- There is also a hard limit of 100 sent emails a day (`GMAIL_MAX_SENDS_PER_DAY` in `.env`).
- **Reset demo data** does not delete anything in Gmail. Old emails in the inbox are ignored after a reset.

## When the status says needs_reauth

In Testing mode, Google ends the sign-in after 7 days. Then the status shows `"state": "needs_reauth"`,
and all emails stay in the mock inbox. Nothing breaks. To fix it:

1. Run `.venv\Scripts\python -m app.gmail_auth` again.
2. Restart the server.

## Turn it off

1. In `.env`, set `EMAIL_MODE=mock`.
2. Restart the server.

To remove access completely: delete `secrets\gmail_token.json`. Then, signed in as the test account,
remove the app at https://myaccount.google.com/permissions.

Keep the `secrets` folder private. See `secrets\README.md`.
