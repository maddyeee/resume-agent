# Resume Agent

Paste a job posting and get a one-page resume written for it from **your own** experience, scored the way
applicant-tracking software reads it, plus a cover letter, real people to contact, and message drafts.
It runs on your computer with your own Claude plan. Nothing about you is uploaded anywhere by this app.

## What you need
- A Mac or a Windows PC.
- A paid Claude plan (Pro or Max). The app uses whichever Claude account is signed in on your computer.

## Install (once, about 15 minutes, mostly downloads)
1. **Get the app.** On the GitHub page press **Code → Download ZIP** and unzip it somewhere you will keep it
   (Documents is fine; avoid a cloud-synced folder such as OneDrive or iCloud Drive).
2. **Run the installer.**
   - Mac: double-click `install.command`. The first time, macOS may refuse a downloaded file: right-click it,
     choose **Open**, then **Open** again.
   - Windows: double-click `install.bat`. If Windows SmartScreen appears, choose **More info → Run anyway**.

   It lists what is missing, asks once, then installs Python, Claude Code, LaTeX (which typesets the resume)
   and, on Windows, Git. It puts a **Resume Agent** shortcut on your Desktop and opens the app.
3. **Follow the setup screen** in your browser: it checks the computer, takes your details, reads the resume
   you upload, and shows you the result to look over.

Three things only you can do, and the installer and setup screen walk you through each:
- have a paid Claude plan;
- sign in to Claude when the browser window opens;
- accept Claude Code's "trust this folder" question once (the app will not answer it for you).

Running the installer again is safe: it only does what is still missing, and it never touches your data.

**Updating.** Get the new version of the app's files, then run the installer again so its packages match.
- If you downloaded a ZIP: download the new one, unzip it next to the old folder, and move your `bank` and
  `applications` folders and `config.local.yaml` into it (or use **Settings → Download my data** in the old
  copy and unzip that file into the new folder).
- If you used `git clone`: run `git pull` in the folder.

## Every day
Open **Resume Agent** from your Desktop (or `start.command` / `start.bat` in the folder). It opens
http://127.0.0.1:5057 in your browser; the page only exists on your computer.

- **New:** paste a posting (several at once with a line of `---` between them).
- **Board:** every application as a card with its resume, score and status. Tiles and chips filter it;
  **Pipeline** shows the same cards by status and lets you drag them.
- **Search:** press `/` anywhere.
- **An application:** tabs on the left (Overview, Edit, Keywords, Contacts, Outreach, Notes, Activity) and the
  PDF on the right, so you see every edit.
- **Bank:** everything a resume is allowed to say about you. Add a job or project by describing it.
- **Skill gaps:** what your postings keep asking for that you can't show yet, with project plans in three sizes.
- **Settings:** resume layout, the model that writes, your data as a zip.

## What happens to a posting
1. **Analyze:** keywords, requirements and flags are pulled out of the posting.
2. **Fit check** (instant, free): the best score your bank can honestly reach. Strong fits go straight on;
   others wait for you to choose **Tailor it** or **Skip**.
3. **Your answers:** anything the posting wants that your bank doesn't show is asked once and remembered.
4. **Tailor** writes the resume and re-checks it until it reaches the target; **contact search** runs alongside.
5. **Outreach drafts** for the people found.

If your Claude usage limit is reached mid-run, the run pauses and continues by itself when the limit resets.

## It writes only what you told it
Your **bank** is the only source. Every line of a resume is checked against it before you see it:
- a number must appear in that job's or project's facts;
- a tool, product, standard or certification must be something you listed for that job or project;
- any other word that is not ordinary English must be in your bank too.

When the check refuses something that is true, the application page shows it with an **Add to my bank** button:
say where you did it and it is yours from then on. The app never adds to your bank by itself, and it never
invents an employer, a project or a result. If a posting wants something you don't have, **Skill gaps** drafts
a small real project that would earn it.

What you put in your bank is your own responsibility; the app does not question it.

## Your data
- `bank/` (you) and `applications/` (one folder per posting: resume `.tex` and `.pdf`, report, contacts,
  drafts) live in the app's folder and are ignored by git, so they can't be pushed by accident.
- `config.local.yaml` holds your settings.
- **Settings → Download my data** gives you all of it as a zip, for a backup or a new computer.
- What uses the internet: Claude Code, under your account, for the analysis, writing and contact search; and a
  plain page request to the job link when you ask whether a posting is still open. Nothing else.

## If something is off
- **Settings → This computer** shows each requirement with the exact fix.
- "Folder not trusted": open a terminal in the app's folder, run `claude`, accept the question, type `/exit`.
- A run stopped with a sign-in message: run `claude auth login` in a terminal, then press Retry.
- The resume preview is blank: LaTeX is missing; run the installer again.
- First Windows install: `docs/windows-checklist.md` lists what to check and what to send back if a step fails.

## For developers
| Path | What |
|---|---|
| `ra/` | deterministic core: LaTeX build, the truth gate (`truth.py`), the scorer, the CLI (`ra --help`) |
| `ra/vocab/` | `common.txt` (same-thing names for any field), `english.txt` + `modern.txt` (ordinary words), `packs/` (optional field vocabularies) |
| `web/` | Flask UI, the runner that starts Claude Code, setup and settings |
| `.claude/skills/` | what Claude Code is asked to do at each stage |
| `templates/` | LaTeX templates (Jinja) |
| `examples/` | two made-up people; every test runs against them |
| `config.yaml` | defaults; personal overrides go in `config.local.yaml` |

Using the skills from a terminal (`claude`, then `/apply`): they call the command `ra`, so start `claude` from
a shell where the app's environment is active (`source .venv/bin/activate`; Windows: `.venv\Scripts\activate`).
The web app does this by itself.

Tests: `.venv/bin/python -m pytest ra/tests -q` (Windows: `.venv\Scripts\python -m pytest ra/tests -q`).
They never read a real bank. One test fails if a tracked file contains the name, email or phone from your own
bank, so your details can't ride along in a commit.

The check works in any field without a vocabulary for it: `examples/*/gate_cases.yaml` are the lines it must
accept and refuse for a backend engineer and a marketing analyst. Add a field pack only to teach it the many
names one thing goes by.
