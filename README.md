# Online degree assist agent 

An agent that reads my university's student portals, turns official textbook units into exam-focused notes, and reminds me about deadlines. It runs on a laptop and uses only free services.

The hard part is trust. A language model can miss a topic, invent a fact or miscount how often something was asked. Here the model only writes. Plain code checks every draft against the textbook, and an exam count is shown only when an exact quote from the book proves it.

## What it does

1. **Reads the LMS and the student portal** with Playwright, using a session that the student opened by hand.
2. **Downloads each unit once** and splits it into its numbered sections, figures and key terms.
3. **Reads past papers** and links each question to the section that answers it.
4. **Writes notes** as a PDF: black page, pink title, yellow key terms, exam frequency at the side, textbook questions answered, and a two-minute revision page.
5. **Checks the draft** for missing sections, missing key terms, and names or numbers that are not in the book. It repairs the draft up to two times. If problems remain, the notes are marked "please check".
6. **Uploads to Google Drive** (optional) with no duplicates.
7. **Emails** new announcements, changed dates, and reminders at 30, 14, 7, 3 and 1 day.
8. **Dashboard** with notes ready and studied tracked separately, and a box to ask the textbooks a question. Answers come with a page number.
9. **Assignment guide**: points to cover, pages to read and similar examples. It does not write the final answers.

## Architecture

```mermaid
flowchart TD
    P[LMS and Samarth<br/>student signs in by hand] --> G[Playwright<br/>read-only guard]
    G --> E[extract<br/>sections, figures, key terms]
    Q[past papers<br/>session printed on paper is checked] --> M[link questions<br/>BM25 search, model picks, code checks the quote]
    E --> M
    M --> W[write]
    subgraph LangGraph, saved after every step
      W --> C{check<br/>plain code}
      C -->|problems, tries left| R[repair]
      R --> C
      C -->|clean, or out of tries| D[render PDF]
      D --> U[publish]
    end
    U --> F[folder and Google Drive]
    U --> H[dashboard]
    G --> N[deadlines and news] --> S[email]
    DB[(SQLite<br/>units, links, quota, reminders)] -.- M
    DB -.- U
    DB -.- N
```

## Design decisions

| Decision | Reason |
|---|---|
| Code checks, the model writes | A model that marks its own work misses its own mistakes. Code gives the same result every time. |
| Exam counts need an exact quote | A wrong count sends the student to the wrong topic. No proof means no count. |
| The browser can only read | Submit, pay, register and log out are blocked for every request, so a bug cannot trigger them. |
| The student signs in | The portal has a captcha, and the agent should never hold the password. |
| Save after every step | If the laptop shuts down, finished model calls are not paid for again. |
| Count calls before sending | Free limits are daily. The agent stops cleanly and continues the next day. |
| SQLite, not a server | One user, one laptop, no cost. |

## Test results

Measured on 25 December 2026, in a 4-core Linux container with Python 3.13.

| Check | Result |
|---|---|
| Unit and integration tests | 114 passed, 90% line coverage |
| Stress: 64 units with random busy errors, broken answers, power cuts and a limit of 25 calls a day | 64 of 64 finished, 64 files, no duplicates, the daily limit was never passed |
| Stress: 8 threads sharing the database | 320 tries for 100 allowed calls gave exactly 100 |
| Load: one user, 600 requests without pause, 64 units | p95 below 40 ms on every action, 0 errors |
| Search quality, 12 hand-checked questions on one real unit | right section among the 4 candidates 12 of 12, first 11 of 12 |
| Page reader on the live LMS | all 64 units found in 5 subjects |

**What these tests do not show.** Integration and stress tests use a local copy of the two websites and a stand-in for the model. The page reader's selectors were tried on the live LMS from a normal Chrome window, not by this program. The quality of notes written by the real model has not been measured yet. `evals/run.py --live` does that with your own key. The search result covers one unit only, not a full subject.

## Quick start

Full steps for Windows are in [docs/SETUP.md](docs/SETUP.md).

```bash
python -m venv .venv
.venv\Scripts\activate            # macOS or Linux: source .venv/bin/activate
pip install -e ".[dev]"
playwright install chromium
copy .env.example .env            # add GEMINI_API_KEY

pytest                                        # no key or internet needed
python -m ignou_agent login                   # you sign in, the agent waits
python -m ignou_agent sync                    # download units and deadlines
python -m ignou_agent notes --course BEVAE-181 --limit 1
python -m ignou_agent notes                   # all subjects
python -m ignou_agent dashboard
```

## Layout

```
ignou_agent/
  portal/      browser session, read-only guard, LMS and Samarth readers
  exams/       past paper reader, question to section links
  notes/       textbook reader, prompts, checks, PDF drawing
  llm/         providers, cache, limits, retries
  web/         dashboard
  pipeline.py  one unit as a LangGraph state machine
  service.py   the agent's jobs
  store.py     all saved state
  reminders.py, notify.py, drive.py, helpers.py
config/courses.yaml   subjects and past papers
tests/         unit, integration, stress, load
evals/         quality checks with hand-checked answers
```

## Limits

- Nothing is sent while the laptop is off. The missed reminder goes out at the next run.
- The portal login ends from time to time. The agent then asks you to sign in again.
- A page redesign can break the readers. The dashboard shows which site failed and when it last worked.
- Public notice pages are checked as well as possible, because IGNOU hides some notices behind tabs.
- Textbooks and papers belong to IGNOU. They stay on your computer and are not part of this project.
- On Gemini's free plan, Google may use what you send to improve its products. The agent sends textbook text, past questions, your typed questions, and an assignment paper if you ask for a guide. It does not send your login, name or enrolment number.
