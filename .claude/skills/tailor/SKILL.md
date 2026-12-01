---
name: tailor
description: Build the tailored 1-page LaTeX resume for an analyzed application. Writes content.yaml from the candidate bank, then loops ra check (build, truth gate, ATS score) and applies fixes until the score reaches the target (95 by default) with all gates passing, or the honest ceiling is reached. Use after /analyze (and after gap answers, if any).
argument-hint: <application folder> [optional note, e.g. "lead with the most recent job"]
---

# Tailor the resume

Arguments: `$ARGUMENTS` (first token is the application folder; anything after it is the user's note).

## Inputs (read all of these first)
- `ra bank`: the bank, compact. **The only source of truth about the candidate.** RULES are their standing rules.
- `<folder>/jd_keywords.json`, `<folder>/gaps.json`.
- If present: `<folder>/content.yaml` and `<folder>/ats_report.md` from a previous run (start from them on re-runs).

## Hard rules
1. Write only what the bank says: every claim comes from a usable fact of that item (shown under `facts`).
   Rephrasing and reordering are fine; inventing or adding scope, ownership, scale, tools, or results is not.
   Never move a fact from one item to another.
2. **Numbers** in a bullet must appear in that item's facts. **Every named tool, product, standard, method or
   certification, and every word that is not ordinary English,** must appear in that item's own bank record.
   `ra check` enforces both; a truth violation means rewrite the bullet, never edit the bank.
3. Never use an unverified entry, a never-use term, or a term the person said no to. Keywords listed by
   `ra check` under "not backed by bank (do NOT add)" stay off the page, even if that caps the score.
4. Follow every line under RULES. They outrank the score.
5. Skills list only things that appear in an Experience/Projects bullet (gate).
6. No em dashes. No first-person pronouns.

## content.yaml shape
```yaml
summary: >-
  2 to 4 lines (about 45-70 words). Must contain the JD's title_core verbatim, the years of experience
  PROFILE states (when above zero), and the top required keywords the bank backs.
coursework:                       # optional
  <education id>: [subset of that degree's coursework_pool, most relevant first]
education_notes: [<item id>]      # optional; items with a compact_line, one line each under Education
experience:
  - id: <job id from the bank>
    title: "..."                  # optional; must be the bank title or a title_variant
    bullets: ["...", "..."]       # usually 4-7 for the job that matters most here, fewer for the rest
projects:                         # at most 3, each with 2 or 3 bullets (see "Choosing projects")
  - id: <project id from the bank>
    title: "optional retitle using JD language (same truth rules apply)"
    show_context: true
    bullets: ["...", "..."]
skills:                           # 3-5 groups, labels in the JD's language
  - label: <group name>
    items: [<skill>, <skill>, <skill>]
```
An item with a `compact_line` goes in `education_notes` (one line) or, when it is central to this posting, in its
own section as a full entry; never both. Projects with status in_progress get "(in progress)" appended automatically.

## Choosing projects
Projects add to the Experience section; they don't compete with it. A short list of solid projects reads better
than a long list of one-line ones, so `ra check` has a `projects` gate (limits in `config.yaml` -> `projects`).
- **At most 3 projects**; none is fine when Experience fills the page and carries every required keyword.
- **2 or 3 bullets each:** first what was built or done and how, then the result (a number from that project's
  facts). A third bullet only for a second, distinct result.
- **Pick a project for what it adds:** a required keyword or responsibility that no job in Experience can
  truthfully carry. The `projects` line of the check output lists what each one adds, and `not on the page,
  would add` lists bank projects that would add something. A project that only repeats Experience is the first
  to go.
- Prefer a completed project with a measured result over one still in progress, unless the in-progress one is the
  only truthful home for a required keyword.
- **One fact in the bank means one bullet.** Don't split or pad a single fact into two bullets. Keep such a
  project only when a required keyword has no other truthful home, and name it in `tailor_notes.md` so the user
  can add its result to the bank.
- When a project goes, the lines it frees go to Experience first. Cut a project bullet before an Experience bullet
  that carries a required keyword.

## Writing rules (what moves the score)
- Use the JD's **exact** keyword wording where it truthfully describes the work ("front-end" vs "frontend",
  "health care" vs "healthcare").
- Put required keywords inside **Experience bullets** first, Projects second. Skills-only mentions score 0
  for context. At most 2 uses of a keyword per bullet.
- Mirror the JD's responsibility phrases in bullets when the fact supports it.
- Start each bullet with a strong past-tense verb ("Building" for in-progress work); keep each bullet under
  ~230 characters (2 lines); quantify with bank numbers wherever possible.
- Fill the page (fill >= 0.92) without overflowing; prefer another Experience bullet, or a second bullet on a
  project already listed, over padding. Add a project only below the limit.
- When the page is under the fill target, the check prints `unused facts`: bank facts of the jobs and projects
  on the page that no bullet reflects. Turn the relevant ones into bullets before you stop. When it says every
  fact is already used, the bank is simply small: stop, do not pad, and say so in `tailor_notes.md`.
- Licences and certifications are printed from the profile in their own section. Don't repeat them in the
  skills rows; name one in the summary when the posting requires it.

## Loop
1. Write `<folder>/content.yaml`. Never write the `.tex` yourself: `ra check` typesets content.yaml into LaTeX
   and compiles it with pdfLaTeX (the `latex:` line of its output names the file and the page count).
2. Run `ra check <folder>` and read the output. Type the command exactly like that, with the folder path written
   out (see the shell rule in CLAUDE.md).
3. Fix in order: build errors, GATE lines (truth, skills, one page, projects), then the fixes list top-down.
4. Repeat until the output says `PASSED`, `LIMIT` or `PLATEAU`, then stop editing. The first line shows the
   round (`round=3/6`). After `PASSED`, run another round only to correct something that is wrong on the page.
5. If the output has a `NOTE:` saying an earlier round scored higher, run `ra check <folder> --restore-best`
   before finishing.

Work from the check output and `ats_report.md`. Don't open the scorer's source to find wording tricks.

## Finish
Write `<folder>/tailor_notes.md`:
- Positioning in one sentence, and which items/projects were chosen and why (for each project: what it adds
  that Experience doesn't show). List any project that got one bullet because the bank has one fact for it.
- Score history and final category breakdown.
- If below target: the honest ceiling and exactly which JD keywords would need real new experience
  (point to the gap radar), not excuses.
- Any term the truth gate refused that the person may want to add to that item themselves (in the web UI).
- Interview risks for every item used (copy from the bank) plus anything newly emphasized.

Then reply with: final score, pass/fail, the paths of the `.tex` and the PDF, and the top 3 remaining issues.
