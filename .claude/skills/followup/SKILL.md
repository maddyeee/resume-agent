---
name: followup
description: Draft short follow-up messages for an application that has had no reply (to the people already messaged, or to the recruiter if nobody was messaged yet), then lint and save them as followup.md. Use when a follow-up is due or the user asks for a nudge message.
argument-hint: <application folder>
---

# Draft a follow-up

Application folder: `$ARGUMENTS`

## First: is the posting still up?
Run `ra posting <folder>`. It prints `POSTING OPEN`, `CLOSED` or `UNKNOWN` with the evidence.
- `UNKNOWN`: try WebFetch on the link in `<folder>/jd.md` once. If the page plainly says the job is closed,
  filled or expired, record it: `ra posting <folder> --set closed --evidence "<the page's words>"`.
  If the page plainly shows the job with an apply button, use `--set open`. Otherwise leave it unknown.
- `CLOSED`: a posting that came down is not a rejection. Write the follow-up to match: say when the application
  went in, note that the posting has since closed, and ask whether the team is still reviewing candidates or has a
  similar opening. Never write as if the role were still open.

## Read first
- `ra trackinfo <folder>`: status, dates, who was messaged and how, follow-ups already sent.
- `<folder>/outreach.md` (what was sent the first time), `<folder>/recruiters.json`, `<folder>/jd_keywords.json`.
- `<folder>/submitted/content.yaml` if it exists (the resume they actually received), else `<folder>/content.yaml`,
  for facts. Every claim must already be on the resume or in the bank (`ra bank`). No new claims, numbers, or tools.

## Who gets one
- Everyone listed under "messaged", through the same channel they were first contacted on.
- If nobody was messaged: the `best_first` contact from recruiters.json (LinkedIn note), as a first touch
  that mentions the application date.
- At most 3 messages.

## Write `<folder>/followup.json`
```json
{"messages": [
  {"contact": "Full Name", "channel": "linkedin", "text": "at most 300 characters"},
  {"contact": "Full Name", "channel": "email", "subject": "Re: ...", "text": "50 to 110 words"}
]}
```

## Rules
- A follow-up is shorter than the first message and adds one new thing: a relevant detail from the resume that
  the first message did not use, or a specific question about the team. Never repeat the first message.
- Reference the earlier message and its date naturally ("I wrote last week about..."). One clear, low-effort ask.
- If this is the second follow-up (trackinfo shows one already sent), make it a brief, gracious last note.
- Polite and direct. No guilt, no "just checking in", no "circling back". **No em dashes. No bracketed placeholders.**

Then run `ra followup <folder>`; fix followup.json until `lint_errors` is empty.
Reply with who each message is for, the posting status you found, and the lint status.
