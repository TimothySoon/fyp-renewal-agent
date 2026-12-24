# Renewal Agent Prototype v2

An agent-based workflow that automates insurance policy renewal for a Malaysian insurance agency.
Clients and replies are made up. Policy records are anonymised and are not in this repo.
By default, no real email is sent. The optional Gmail mode sends only to your own test inbox.

This version was developed on a local PC from November to December 2026. It was uploaded to GitHub in stages in December 2026.

## 1. Start it

Fast path: double-click `run.bat` in this folder. Or run it from a terminal:

```bat
cd prototype-v2
run.bat
```

`run.bat` does this for you:

1. Creates `.venv` if it is missing.
2. Installs the packages in `requirements.txt`.
3. Builds the dashboard if `frontend\dist` is missing. This needs Node.
4. Starts the server on port 8001.

Then open http://localhost:8001 in your browser. Press Ctrl+C in the terminal to stop the server.

Port 8001 is used because the old prototype uses port 8000. Both can run at the same time.

The first start takes about 10 seconds. It imports the Excel file into `data\renewals.db`.

To start from zero, stop the server and delete the `data` folder. You can also click **Reset demo data** on the Demo tools page.

### Manual start

```bat
cd prototype-v2
.venv\Scripts\python -m uvicorn app.main:app --port 8001
```

### What you need

| Tool | Version |
| --- | --- |
| Python | 3.11 or newer |
| Node.js | 18 or newer (only needed to build the dashboard) |

## 2. Five-minute demo script

Follow these steps in order.

1. Start the server and open http://localhost:8001.
2. The **Overview** page shows a first-run hint. Read it.
3. Open **Demo tools**. Click **Run pipeline**.
4. Go back to **Overview**. Check the counts and the red alert.
5. Open **Renewal cases**. Click each tab in turn. Note the counts on each tab.
6. On **Demo tools**, find **Simulate client replies**. Keep the number at 10. Click **Simulate**. Read the result table.
7. Open **Escalation queue**. Click one row. The **Resolve case** page opens.
8. Choose an outcome. Write a short note. Click **Resolve case**.
9. On **Demo tools**, find **Advance clock**. Type 3 in the day box. Click **Advance**. The Overview then shows cases under **Reminded**.
10. Do not advance about 12 days in a demo. Every silent case then hits the reminder cap and escalates. That floods the queue. If you do it, do it last, or reset after.
11. Open **Configuration**. Move one slider. Save.
12. Open **Audit log**. Find the line for your configuration change. It shows the staff member and the old and new values.
13. Open **New business**. Fill in the form. Submit it. A new case appears.

Extra steps, if you have time:

14. Open **Escalation queue**. Click the **Missing data** chip. Open one row. Click the client name. Click **Edit client**. Type an email. Save. The audit log shows the old and the new value.
15. Open a **Pending** case. In **Simulate client reply**, type a reply. Click **Plan this reply**. Go to **Demo tools** and click **Simulate**. The result table marks that row as **Planned**.
16. Open **Renewal cases**. Click the **PREMIUM** header to sort. Click it again to sort the other way.

## 3. Turn on the LLM (optional)

Without an LLM, the system uses a simple keyword classifier. The top bar shows **Keyword fallback**. Everything else still works.

There are two LLM options. Use one.

### Option A: Qwen3.5-4B on Modal (recommended)

The model runs on your own Modal GPU (an L4). Modal gives free credits each month. Check https://modal.com/pricing for the current amount.

You need the `modal` Python package and a Modal login. Do this once:

```bat
pip install modal
python -m modal setup
```

Then, from this folder, run:

```bat
python modal_llm\setup.py
```

This makes an API key, stores it in Modal and in `.env`, deploys the model, and writes the endpoint URL to `.env`. It never prints the key. The first deploy takes 5 to 10 minutes.

Test it:

```bat
python modal_llm\setup.py test
```

Then restart the prototype. The top bar shows **LLM: qwen3.5-4b**.

How the cost stays low:

- One GPU at most.
- The GPU turns off after 5 idle minutes. You pay nothing while it is off.
- The first reply after that waits 1 to 3 minutes (a "cold start"). The prototype wakes the GPU when it starts, to hide this.
- "Thinking" mode is off, and the answer must match a JSON schema. Each call returns only a short JSON object.
- **Simulate replies** is capped at 50 per click.

To stop the GPU app completely:

```bat
python modal_llm\setup.py stop
```

### Option B: OpenRouter free model

To use OpenRouter:

1. Get a key at https://openrouter.ai/keys.
2. Copy `.env.example` to `.env` in this folder.
3. Paste the key after `OPENROUTER_API_KEY=`.
4. Restart the server.

The `.env` file is read at start. Do not share it.

Free tier limits:

- About 50 requests a day on a new account.
- Each call can take 10 to 30 seconds.
- **Simulate replies** is capped at 20 per click when OpenRouter is on.
- Free providers can log prompts. Use fake data only.

The LLM is used only to classify client replies. Email bodies are fixed templates.

## 3b. Turn on Gmail (optional)

Without Gmail, every email stays in the mock inbox. The top bar shows **Email: mock inbox**.

With Gmail on:

- Up to 5 new cases a day send real emails. You can change this number on the Configuration page.
- Every email goes to **your test inbox only**. The first line says who it was meant for.
- You reply to an email in Gmail. The app reads the reply and classifies it like a client reply.
- The app checks the inbox every 60 seconds. It also checks at each pipeline run. You can click **Check Gmail inbox now** on Demo tools.
- The app sends no more than 100 Gmail emails a day.
- If Gmail fails, the app uses the mock inbox and keeps running.

Setup takes about 20 minutes, once. Follow `GMAIL_SETUP.md` in this folder.

Google ends the sign-in after 7 days while the Google app is in Testing mode. When the top bar says **Gmail: sign in again**, run:

```bat
.venv\Scripts\python -m app.gmail_auth
```

Keep the `secrets` folder private. It holds your Gmail sign-in.

## 4. The data

The source file is `TEST DATA.xlsx`, in the folder above `prototype-v2`. It has 3,624 anonymised policies.

| Item | What happens |
| --- | --- |
| Product | SolarPro (rooftop solar PV insurance) |
| Insurers | AGIC and TMI |
| Names, emails, phones | Not in the file. The importer makes about 3,000 fake clients with `@client.test` emails. |
| Clients with no email | About 30, on purpose. They test the required-field guard. |
| `md_deductible`, `endt_no` | Never imported. |
| Policies ending within 60 days | About 387 cases on the first run. |
| Notices sent | About 383 go to the sandbox. |
| Blocked notices | 4, because the client has no email. These become escalations. |

Data flags show problems in the source rows. Bad rows are kept. They never stop the import.

- **Placeholder policy number.** 152 policies have text such as `TMI`, `AGIC` or `HOLD` instead of a policy number. The dashboard shows a flag. The notice still goes out.
- **Expired policies.** A policy that ended before today is history. It shows as **Expired**. The system never contacts it.

## 5. What the dashboard shows

| Page | What it is for |
| --- | --- |
| Overview | Counts, the red alert, data flags, recent activity. Start here. |
| Renewal cases | All cases, split into tabs by status. Filters for insurer, intent and handler. |
| Case detail | One case: policy, client, emails, audit trail. Send or plan a client reply here. |
| Escalation queue | Cases that need a person. Oldest first. Filter by category. |
| Resolve case | Close an escalation with an outcome and a note. |
| Policies | All policies, with search and filters. |
| Policy detail | One policy and its cases. Edit the policy here. |
| Clients | All clients, with search. |
| Client detail | One client and their policies. Edit the client or add a policy here. |
| New business | Add a new client and policy. |
| Audit log | Every system and staff action. Filter by actor or case. |
| Configuration | Change four workflow settings. |
| Demo tools | Run the pipeline, move the clock, simulate replies, reset data. Prototype only. |

### Sort and filter

Click a column header to sort. The first click sorts up. The second click sorts down. The third click returns to the normal order. Search, filters, sort and page number stay in the address bar, so the Back button restores the list.

### Edit and add records

- **Edit client**: on the Client detail page. You can change name, email, phone, address and state.
- **Edit policy**: on the Policy detail page. The data flags update after you save. For example, a real policy number removes the placeholder flag.
- **Add policy**: on the Client detail page. It adds a record only. It makes no case and sends no email. The next pipeline run picks it up when it is in the scan window.
- Each change writes one line in the audit log with the old and the new value.
- A new email does not close an open "Missing data" escalation. Staff resolve it by hand.

### Escalation categories

| Category | When |
| --- | --- |
| Missing data | A required field is empty (for example, no client email). |
| Change request | The client wants to change something, or a clear yes or no also has a change word (for example, "tukar"). |
| Client question | The client asks a question. |
| Low confidence | The classifier score is below the threshold, or a yes or no is too short to act on (2 words, or 3 Chinese characters, or less). |
| No reply | The client did not answer after all reminders. |
| Other | All the rest. |

### Your own replies

On the Case detail page, in **Simulate client reply**:

- **Send reply now** sends the text at once.
- **Plan this reply** stores the text for this case. The next **Simulate** run on Demo tools uses it for this case first.
- **Save as my reply** keeps the text in the **My replies** list, so you can use it again.

**Reset demo data** also deletes your saved and planned replies.

## 6. What is mocked

| Real system (proposal) | This prototype |
| --- | --- |
| Gmail API send and inbox | By default, emails are rows in the `EmailMessage` table (mock inbox). Addresses end in `.test`. With Gmail on, up to 5 new cases a day send real emails, but only to your test inbox. See section 3b. |
| Staff login | No login. Every action is done by Aisyah Rahman, Case Manager (`ST-01`). |
| Daily scheduler | No scheduler. The Demo tools page runs the pipeline and moves a simulated clock. |
| Anthropic API | Qwen3.5-4B on Modal, or an OpenRouter free model, with a keyword fallback. |
| Insurer and client replies | Typed by hand or simulated on the Demo tools page. |
| Database | SQLite only. |

## 7. How it fits together

Files in `app\`:

- `main.py`: FastAPI routes. The dashboard and the API both use it.
- `workflow.py`: The renewal steps. Outreach is plain code. Replies go through a LangGraph graph. A paused escalation is saved in `data\checkpoints.db`, so it survives a restart.
- `importer.py`: Reads `TEST DATA.xlsx`. Makes the fake clients. Sets the data flags.
- `llm.py`: The intent classifier. Modal (Qwen3.5-4B) or OpenRouter first, keyword fallback second.
- `records.py`: Staff edits of clients and policies, and adding a policy.
- `mailer.py`: Sends every email. Mock inbox, or Gmail to the test inbox. Reads replies from Gmail.
- `gmail_auth.py`: One-time Gmail sign-in (`python -m app.gmail_auth`).
- `db.py`: SQLite tables, seed data, settings, demo clock. It also updates an old database in place at start.
- `__init__.py`: Marks the folder as a Python package.

Other folders:

- `frontend\`: The React dashboard. Pages are in `frontend\src\pages\`. Built with Vite and Tailwind. `frontend\package.json` lists the packages.
- `modal_llm\`: `serve_qwen.py` runs Qwen3.5-4B with vLLM on Modal. `setup.py` deploys it and fills in `.env`.
- `tests\`: Automated tests. See section 8.
- `data\`: Created at first start. Holds `renewals.db` and `checkpoints.db`.

Built with FastAPI, LangGraph, SQLite, React, Vite and Tailwind.

## 8. Run the tests

From this folder:

```bat
.venv\Scripts\python -m pytest -q
```

There are 106 tests. They take a few seconds. They need no network. The Modal and Gmail tests use fakes.

## 9. Known limits

- Free LLM limits apply (see section 3). A busy free model can fail. The system then uses the keyword fallback.
- The keyword fallback is simple. The report uses it as the baseline (`baseline_keywords.py`).
- The second test set is in `new_test\`. Steps: `new_test\sheet.py` (top of the file).
- A burst of several hundred escalations takes a few seconds.
- Advancing the clock creates no new cases. The data has no policies that end later than 60 days from today.
- There is no login.
- The dashboard works on desktop screens only. On a narrow window, a wide table scrolls sideways inside its box.
