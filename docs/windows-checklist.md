# First run on a Windows laptop (about 30 minutes)

Nothing in this app has run on Windows yet. This session finds out whether it does, before more is built on
top. It needs a Windows 10 or 11 laptop (64-bit), an internet connection, and the owner of the laptop, who
signs in with their own paid Claude plan (Pro or Max).

Do the steps in order. Each one says what should happen and **what to copy back if it does not**. Copy text
out of the window (select it, press Enter) rather than retyping it. A file called `install.log` in the app
folder records everything the installer did; when in doubt, send that file.

One thing to check before sending anything: `claude auth status` prints the account's email address. Leave
that line out unless the owner is happy to share it.

## 0. Put the folder somewhere plain (2 minutes)

- [ ] Unzip (or clone) the app into `C:\Users\<you>\resume-agent`.
      Not inside OneDrive (a synced Desktop or Documents folder): the app makes thousands of small files.
- [ ] Open that folder in File Explorer.

Write down: the Windows version (Start, type `winver`), and whether the user name has a space or an accent
in it (this decides where LaTeX is installed).

## 1. Installer (10 to 15 minutes, mostly downloads)

- [ ] Double-click `install.bat`.
      If Windows shows "Windows protected your PC", choose **More info**, then **Run anyway**. Note that it
      happened.
- [ ] It lists what is missing and asks `Install what is missing now? [Y/n]`. Press Enter.
- [ ] Watch for these, in this order. Tick each one that printed an `ok:` line.
  - [ ] `== uv`
  - [ ] `== Python and the app's packages` (ends with: the 'ra' command works)
  - [ ] `== Git for Windows` (a Windows permission prompt here means the per-user install did not work:
        note it, then allow it)
  - [ ] `== Claude Code`
  - [ ] `== LaTeX` (the slow one, about 70 MB)
  - [ ] `== Sign in to Claude`: a browser page opens; sign in; come back to the window
  - [ ] `== Trust this folder`: Claude Code opens and asks. Choose **Yes, I trust this folder**, then type
        `/exit` and press Enter
  - [ ] `== Desktop shortcut`
  - [ ] `== Result`: a list of `OK` lines, then `OK   Test PDF: a test PDF was built`
- [ ] A second window opens, then the browser shows the app. Leave both open.

**If a step shows `PROBLEM:` or the window closes early, copy back:**
1. the file `install.log`;
2. the last screenful of the installer window;
3. which of the boxes above were ticked.

Then run `install.bat` once more (it only redoes what is missing) and note whether the second run got further.

## 2. Is the sign-in the right kind? (2 minutes)

Open **PowerShell** (Start, type `powershell`), then:

```powershell
cd $HOME\resume-agent
claude auth status
.venv\Scripts\python.exe -m web.system
```

- [ ] `claude auth status` shows `"loggedIn": true` and `"authMethod": "claude.ai"`, and a `subscriptionType`.
- [ ] `web.system` prints seven lines, every one starting with `OK`: Python packages, LaTeX, Claude Code,
      Signed in, Claude subscription sign-in, This folder is trusted, Git for Windows.

**If a line starts with `FIX`, copy back** the whole output of both commands (without the email line).

If the only `FIX` is "This folder is trusted" although the trust question was answered with Yes, also copy
back what this prints. It shows how Claude Code writes folder names on Windows, which the app has to match:

```powershell
.venv\Scripts\python.exe -c "import json, pathlib; print(list(json.loads((pathlib.Path.home() / '.claude.json').read_text(encoding='utf-8')).get('projects', {})))"
```

## 3. One PDF build (1 minute)

```powershell
.venv\Scripts\python.exe -m web.system --pdf
```

- [ ] It prints `OK   Test PDF: a test PDF was built (... KB) with ...pdflatex.exe`.

The test document uses the resume template's own LaTeX packages, so this is the real question.

**If it prints `FIX`, copy back** that line, and the output of:

```powershell
where.exe pdflatex
dir $env:APPDATA\TinyTeX\bin, $env:ProgramData\TinyTeX\bin
```

## 4. One background run that starts `ra --help` (3 minutes)

This is the step the whole design rests on: Claude Code, started by the app with nobody there to approve
anything, has to find and run the app's own `ra` command. It is a real run on the owner's Claude plan, with
the smallest model and one command.

```powershell
.venv\Scripts\python.exe -m web.system --smoke
```

- [ ] The log shows `auth: Claude subscription login`.
- [ ] The log shows a line with `$ ra --help`.
- [ ] There is **no** line starting with `REFUSED`.
- [ ] The last line is ``OK   Background run: Claude Code started `ra --help` by itself``.

**If the last line starts with `FIX`, copy back the whole output.** What the usual failures mean:

| What the log says | What it means |
|---|---|
| `REFUSED ...: $ ra --help` | the permission rule `Bash(ra *)` did not match, or the folder is not trusted |
| `REFUSED ...` with a PowerShell-looking command (`Get-...`, `& ...`) | Claude Code used PowerShell instead of Git Bash |
| a warning that `ra` was not found (`command not found`) | the app's `.venv\Scripts` folder did not reach Git Bash's PATH |
| `This folder isn't trusted by Claude Code yet` | step 1's trust question was not answered with Yes |
| `Sign in to Claude first` or `not a Claude subscription` | step 2 |
| nothing for five minutes | copy back the output, and what `tasklist /FI "IMAGENAME eq claude.exe"` prints |

## 5. Start and stop from the shortcut (2 minutes)

- [ ] Close the app's window (the black one that says "Keep this window open").
- [ ] Double-click **Resume Agent** on the Desktop. The window and the browser page come back.
- [ ] Double-click it a second time: it says the app is already running and only opens the page.

**If the shortcut is missing or does nothing, copy back** what `start.bat` prints when double-clicked in the
app folder.

## 6. If there is time: the automatic tests (3 minutes)

These start a stand-in for Claude Code, so they use nothing from the Claude plan. They cover the parts that
differ on Windows: stopping a run together with everything it started, reading accented text, and the
environment each run gets.

```powershell
& "$HOME\.local\bin\uv.exe" pip install --python .venv\Scripts\python.exe pytest
.venv\Scripts\python.exe -m pytest ra/tests/test_runner.py ra/tests/test_system.py -q
```

- [ ] The last line says `passed` and no `failed`. (A few `skipped` are expected: they need Mac or Linux.)

**If any failed, copy back** everything from the first line that starts with `FAILED` or `____` to the end.

## What to send back in every case

- `install.log`
- the ticked and unticked boxes of this page
- the Windows version, and whether the user name has a space or an accent
- how long the installer took, and whether Windows asked for permission (and at which step)
