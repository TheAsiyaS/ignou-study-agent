# How it works, and how to explain it in an interview

Read the files in this order.

## 1. `portal/guard.py`: what the browser may do
Every request passes through `allowed()`. Reading is allowed. Submit, pay, register, delete and log out are blocked. Moodle also reads data with POST, so the guard opens the request and checks the method names inside.

**Q: Why not just tell the model to be careful?** The model never controls the browser. The path is fixed code, and the guard is a second wall if that code has a bug.

## 2. `portal/browser.py` and `lms.py`: reading pages
The browser keeps a saved profile, so one login lasts for many runs. The LMS reader depends on Moodle's class names. Unit numbers restart in each block in BCS-111, BCS-012 and others, so the block is part of the id. Without it, half of those notes would overwrite each other.

**Q: What if the site changes?** The reader reports "no units were found" instead of an empty success. The dashboard shows the last time each site worked.

## 3. `notes/extract.py`: textbook to sections
It finds bold numbered headings, checks that the numbers follow in order, and cuts the unit into sections with book page numbers. This list becomes the checklist that notes must cover. Maths formulas do not survive as text, so for BCS-012 the PDF itself goes to the model.

## 4. `exams/papers.py`: past papers
The session printed on the paper decides if it counts, not the link. Two formats are supported: objective questions in two languages, and written questions with parts and marks.

## 5. `exams/match.py`: which section answers a question?
1. Keyword search (BM25) finds up to 4 likely sections, at no cost.
2. The model picks one and copies a sentence as proof.
3. Code checks that the sentence is really in that section.

**Q: Is this RAG?** Yes. Search first, then answer from what was found. The added step is the quote check.
**Q: Why BM25 and not embeddings?** The books and papers use the same words, and BM25 needs no extra model or cost. On 12 hand-checked questions the right section was always among the 4 candidates. That is a small test on one unit. If it fails on a full subject, embeddings are the next step.

## 6. `pipeline.py`: the state machine
`prepare, write, check, repair, render, publish`. LangGraph saves the state after each step. The thread id contains a hash of the textbook, the question links and the prompt version. If nothing changed, the unit is already done. If a new paper arrives, only the affected notes are made again.

**Q: Why LangGraph for this?** Two reasons: the loop between check and repair, and restart after a crash. A simple straight script would not need it.
**Q: What makes it an agent?** It works toward a goal over several steps, checks its result and decides whether to repair. It is a controlled workflow, not a free agent. I chose that because every unit needs the same steps.

## 7. `notes/check.py`: the checker
It looks for sections without a page, lost key terms, names and numbers that are not in the book, text in another language, and notes that are too long. A repair that makes things worse is thrown away.

**Q: What can it not catch?** A wrong sentence built from right words, such as swapping two definitions. That is why past answers need a quote, and why a person should read the notes against the book.

## 8. `llm/client.py`: free limits
Same request, same answer: results are cached by a hash of the request. Broken JSON gets one correction. Busy servers get a growing wait. Calls are counted before sending, because failed calls can count too.

**Q: How do you handle prompt injection?** Textbook and paper text is marked as data in every prompt. More important, the model has no tools. The worst it can do is write a bad page, and all its text is escaped before drawing.

## 9. `reminders.py`: once, and only once
Each reminder is stored by deadline, due date and step. A new due date starts a new set. The email is sent first and saved after, so a failed email is tried again. The price is a possible double email if the laptop dies between the two steps. A missed deadline is worse than a double email.

## 10. `store.py`: saved state
SQLite in WAL mode. Every write can be repeated safely. The daily limit uses one SQL update with a condition, so threads cannot pass it together.

## Bugs found while testing and reviewing
Good stories for an interview.

1. **The PDF was downloaded twice.** The LMS page previews the file, so the browser fetched it before the agent did. A test that counted requests showed 6 downloads for 3 units. The preview is now blocked.
2. **Allowed calls would have been blocked.** The guard trusted a label in the address. Moodle shortens that label when it sends many calls together. The guard now reads the real method names.
3. **The first problem was never emailed.** The code reported a problem only when it changed, and the first one had nothing to compare with.
4. **Questions could be lost.** If one unit failed to download, its questions were marked "outside the book" forever. Questions are now matched again when a unit is added.
5. **A unit with 27 topics did not fit on its overview page.** The long-unit test found it.
6. **A `javascript:` link** from a web page could reach the dashboard. Only web links are kept now.

## Lines for a CV
- Built an agentic study assistant in Python (LangGraph, Playwright, Gemini, FastAPI, SQLite) that turns university textbook units into exam-focused PDF notes at no running cost.
- Designed a write, check and repair loop where plain code verifies coverage and facts, and exam counts are shown only with an exact textbook quote.
- Made runs restartable: 64 of 64 units finished in a stress test with injected server errors, broken model output, simulated power cuts and daily limits.
- Wrote 119 automated tests with 90% coverage, including browser tests on a local copy of two student portals.

Be ready to say that you built it with an AI coding assistant, and to explain every file. Run it on your own account first, then add your real results, such as units made and the live quality score.

## Next steps
1. Run the live quality check and record the score for each subject.
2. Add hand-checked questions for the other four subjects.
3. Compare BM25 with embeddings on a full subject.
