---
name: outreach
description: Draft the cover letter, LinkedIn connection notes, and cold emails for an application, using only bank-backed facts, then lint and render them (outreach.md + cover letter PDF). Use after /tailor and /find-recruiters have finished.
argument-hint: <application folder>
---

# Draft outreach

Application folder: `$ARGUMENTS`

## Read first
- `<folder>/content.yaml` (what the resume claims), `<folder>/jd_keywords.json`, `<folder>/tailor_notes.md` if present.
- `<folder>/recruiters.json` if present (otherwise write only the cover letter).
- `ra bank` for facts. Write only what it says: every claim must be a usable bank fact, same as the resume.
  Never invent an employer, project, tool, number or result.
- Optionally one WebSearch for a recent company development relevant to the team (last 6-12 months),
  to give the cover letter one specific, verifiable hook. Skip it if nothing solid turns up.

## Write `<folder>/outreach.json`
```json
{
  "cover_letter": {
    "greeting": "Dear Hiring Team,",
    "paragraphs": ["...", "...", "..."],
    "closing": "Sincerely,"
  },
  "messages": [
    {"contact": "Full Name (exactly as in recruiters.json)",
     "linkedin_note": "<= 300 characters",
     "email_subject": "...",
     "email_body": "120 to 180 words"}
  ]
}
```

## Rules
- Cover letter: 200 to 300 words, 3 to 4 paragraphs. Open with the role and the single strongest match on the
  resume; one paragraph connecting 2 specific bank facts to the JD's top requirements; one on why this
  company/team (use the researched development if you have one); short close. No generic praise, no resume
  recap list.
- Messages: top 3 to 5 contacts from recruiters.json, best_first first. Use their first name.
  - LinkedIn note (hard limit 300 characters): name the role/team and one relevant credential, ask a short
    question about their team or experience. Don't ask for a referral in the first message.
  - Email: subject names the role; body says who you are in one line, two bank-backed specifics tied to the
    role, a clear low-effort ask (a quick chat or the right person to talk to), and mentions the attached
    resume. Recruiters get a direct "I applied to <role> (req <id>)" line.
- Direct peer-to-peer tone. **No em dashes. No bracketed placeholders.** If a detail is unknown, write
  around it.

Then run `ra outreach <folder>`, typed exactly like that with the folder path written out (see the shell rule
in CLAUDE.md; read files with the Read tool, not the shell). If it reports `lint_errors`, fix outreach.json and
run it again until the list is empty. This step renders outreach.md and the cover letter PDF, so the drafts are
not done without it. Reply with the files written and the lint status.
