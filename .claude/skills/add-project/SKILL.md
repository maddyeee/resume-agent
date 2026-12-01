---
name: add-project
description: Add a new project (or new work experience) to the candidate bank from the user's own description, as a structured YAML item with facts, tech, and pre-verified bullets. Use when the user describes something they built or did and wants it available for future resumes.
argument-hint: <free-text description of the project, links, dates, results>
---

# Add a project to the bank

User's description: `$ARGUMENTS`

The bank is the only source of truth for every future resume, so record **exactly what the user said**,
no more. Unknowns stay unknown.

## Steps
1. Run `ra bank` to see existing ids/projects (avoid duplicates; if this extends an existing project, edit
   that file instead of creating a new one) and the never-use list.
2. In `tech`, name each tool, language, standard or method the way the user wrote it, in its full standard form
   where they gave one. If `ra bank` already lists the same thing on another item, spell it the same way.
3. Write `bank/projects/<id>.yaml` (kebab-case id). For a job, use `bank/experience/<id>.yaml` with `kind: experience`, `start`, `end`, `location`.

```yaml
id: <short-kebab-case-id>
kind: project
title: "Descriptive title using the field's standard terms"
org: "Personal project"            # or "<School> coursework", "<School> team project", "<Employer>", ...
date_label: "2026"
status: completed                  # completed | in_progress | planned
priority: 5                        # 1 = lead with this; 9 = rarely used
include_by_default: true
tech: [...]                        # only what the user says they used
tech_unverified: []
facts:                             # atomic, verifiable; the ONLY source of numbers
  - text: "..."
    confidence: confirmed          # the user just told you
    source: "user via /add-project YYYY-MM-DD"
bullets:                           # 1-3 strong resume bullets using only the facts above
  - "..."
interview_risks:
  - "What an interviewer will probe, and what to prepare"
```
4. Never use a term from the never-use list. Team projects say "team project" in `org`.
   Planned work is `status: planned` (it won't appear on resumes by default).
5. Verify with `ra bank --item <id>`.
6. Reply with a summary of the item and a `QUESTIONS:` list of anything that would strengthen it
   (measured results, your specific role on a team, dates, tools), so the user can answer and re-run.
