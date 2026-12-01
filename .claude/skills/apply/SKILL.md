---
name: apply
description: Full interactive application pipeline in the terminal. Takes a job link plus pasted JD, creates the application folder, analyzes it, asks the user the gap questions, tailors the resume to the target score, finds recruiters in parallel, and drafts outreach. Use when the user runs /apply or pastes a job posting and asks for a tailored resume.
argument-hint: <job link> (then paste the job description)
---

# /apply: end-to-end in the terminal

Input: `$ARGUMENTS` (a job link, possibly followed by the JD text). The web UI runs the same stages
headless; this skill is the interactive version.

1. **Get the JD.** If the JD text isn't in the arguments or the conversation, ask the user to paste it.
   Write it to `applications/_inbox/pending_jd.txt` (create the file with the Write tool).
2. **Create the folder.** Company and role from the paste if obvious:
   `ra new --company "<Company>" --role "<Role>" --link "<link>" --req-id "<id>" --jd-file applications/_inbox/pending_jd.txt`
   (omit `--company/--role` if unknown). It prints the folder path; use it from now on.
3. **Analyze.** Invoke the `analyze` skill on the folder. If the folder is under `applications/_inbox/`,
   run `ra relocate <folder>` afterwards and use the path it prints.
4. **Fit check.** Read `<folder>/fit.json` (written by the gap check) and tell the user the verdict, the honest
   ceiling, and each reason in one line. If the verdict is `weak`, or there are blockers, ask whether to continue
   or skip. On skip: `ra track <folder> --status skipped` and stop. Don't start the recruiter search or the
   tailor for a posting the user skips.
5. **Gap questions.** Launch the recruiter search in the background first: an Agent (general-purpose) with the
   prompt "Use the find-recruiters skill on <folder>. Follow its rules exactly." Don't wait for it.
   Then read `<folder>/gaps.json` and run `ra bank` (jobs, item ids). Use AskUserQuestion in batches of up to 4:
   - each `missing` keyword: "Have you actually used <keyword>?" Options: No; Yes, at <their most recent job,
     as the bank names it>; Yes, in a project; the user can pick Other to explain. For any Yes, ask where and
     how in one line if it isn't already clear (which bank item, what exactly they did).
   - each `unverified` entry: "Is this true: '<text>' (<item>)?" Options: Confirm; Reject; Other to reword.
   Write `<folder>/answers.json`:
   ```json
   {"missing": [{"keyword": "<keyword>", "has": true, "item": "<bank item id>", "how": "one-line fact in the user's words"},
                {"keyword": "<keyword>", "has": false}],
    "unverified": [{"keyword": "<keyword>", "item": "<bank item id>", "kind": "tech", "text": "<the entry>",
                    "action": "confirm|reword|reject", "new_text": ""}]}
   ```
   Then run `ra answer <folder>`.
   Never guess an answer on the user's behalf. Skip this step if `needs_answers` is false.
6. **Tailor.** Invoke the `tailor` skill on the folder (pass along any note the user gave).
7. **Outreach.** When the recruiter agent has finished, invoke the `outreach` skill on the folder.
8. **Report** briefly:
   - final score versus the honest ceiling, and pass/fail;
   - the paths of the resume PDF, cover letter PDF, `recruiters.md` and `outreach.md`;
   - the best first contact;
   - the next step: after applying, run `ra track <folder> --status applied`.
