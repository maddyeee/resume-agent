---
name: gap-spec
description: Draft a buildable project spec, in one of three sizes (easy, medium, complex), that would close a skill gap that keeps showing up in job descriptions (from the gap radar). Writes bank/project_ideas/<slug>-<level>.md. Use when the user asks what to build or learn next, or clicks "Draft project spec" in the web UI.
argument-hint: [level=easy|medium|complex] <keyword or comma-separated keywords, e.g. "level=easy A/B testing, SQL">
---

# Project spec for a skill gap

Arguments: `$ARGUMENTS`

They may start with `level=easy`, `level=medium` or `level=complex`. That is the size of project the user wants;
everything after it is the gap keyword list. No level means medium.

## Context to read
- `ra radar` for demand: how many jobs ask for it, and how strongly.
- `ra bank`: PROFILE says who the candidate is (field, level, target roles) and which tools and resources they
  have access to; the items are their existing projects (finished and in progress); and the never-use list.
  The project must sit in their field and use only what PROFILE lists or what is free for anyone to use.

## The three sizes
| | easy | medium | complex |
|---|---|---|---|
| Aim | Just enough to make the keyword true on a resume, and no more | A solid standalone project | A portfolio piece that can carry an interview |
| Time | About one weekend (6 to 10 hours) | 2 to 4 weekends | 6 to 10 weekends |
| Shape | An add-on to a project already in the bank, where one fits; otherwise the smallest new piece of work that does the job | Its own subject and its own deliverable | A realistic, larger piece of work; fold in 2 to 4 gap keywords from the radar where they belong together |
| Milestones | 2 or 3 | 4 to 6 | 6 to 9, in stages; each stage ends with something usable that could go on a resume by itself |
| Result to report | One measured result | A results table | A results table, a written plan, and a short write-up of problems or trade-offs found |
| Sample bullets | 2 | 2 or 3 | 3, plus 1 or 2 alternates for different postings |

**Every size earns a real resume entry.** A project gets 2 or 3 bullets on the resume whatever its size: the
first says what was built or done and how, the next gives the result. So every size, easy included, must end in
a measured result worth a bullet of its own. What changes with size is how much the bullets can claim, not how
many there are.

**Easy is a floor, not a toy.** After finishing it, "I have used <keyword>" must be a true sentence, and the user
must be able to answer two follow-up questions about what they actually did. Don't pad it past that line: no extra
features, no second tool, no stretch goals. Prefer extending a project the bank already has (an in-progress one
is ideal), because that is the cheapest honest way to earn a keyword; then write the sample bullets for that
project as it will stand after the extension.

**Medium** should not overlap an existing bank project. **Complex** may build on one if that makes it stronger,
and must say which earlier stage to stop at if time runs out.

## Write `bank/project_ideas/<slug>-<level>.md`
```
# <Project name>

**Size:** <Easy | Medium | Complex> (<time estimate>)
**Closes gap:** <keywords> (asked in N recent jobs; required in M)
**Builds on:** <existing bank project, or "nothing; new project">
**Problem:** what it builds, does or answers
**Why it matters:** the specific gap, in hiring-manager terms
**Tools:** tools, languages and methods (free, or listed in the profile as available)
**Milestones:**
1. ...
**Deliverable:** <easy: a short write-up of the result, added to the existing project where there is one; medium
and complex: something public a hiring manager can open, with the results table and how to reproduce it>
**What you can say afterwards:** the honest one-sentence claim this earns
**What it does not cover:** what an interviewer could ask that this project would not answer (so the claim is
never stretched)

## Sample bullets: USE ONLY AFTER ACTUALLY COMPLETING THE PROJECT
- <what was built or done and how, naming the gap keyword>
- <the result, with the number the milestones produce written as a blank to fill in: "__%", "__ hours">
```
Never write a result number into a sample bullet: the project has not been run yet, so leave the blank.
Keep it concrete and in the candidate's field: real material to work on (public data, an open-source project,
a realistic brief), a measurable result to report, and no paid tool or access the profile doesn't list.
Do not add anything to `bank/projects/`; the user adds the project with /add-project once it is built.

Reply with the file path, the size, and a 3-line pitch.
