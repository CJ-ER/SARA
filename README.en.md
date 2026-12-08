# SARA · Several AI models that review each other

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24969443.svg)](https://doi.org/10.5281/zenodo.24969443) · [Versión en español](README.md)

**Try it without installing anything:** [sara-5kbe.onrender.com](https://sara-5kbe.onrender.com) (demo mode, no keys needed, interface in Spanish; the first load can take a minute while the server wakes up).

Several AI models answer the same request **independently**. Then they score each other's answers **without knowing who wrote what**. A **judge elected every day** from among them reviews everything and writes one final answer. Errors **confirmed by evidence** are recorded, and a model that fails twice in a row goes through a **recovery course** before it works again.

SARA stands for *Sistema de Agentes con Revisión y Aprendizaje* (agent system with review and learning). The interface and the full documentation are in Spanish; this page summarizes them.

---

## The idea: an orchestration pattern, not a model

Instead of trusting a single model, or a chain of models that copy each other and lose information along the way, SARA has several models answer in parallel and apart, review each other anonymously, and lets a judge, rotated daily according to who reviews best, consolidate one verified answer. The system learns from its confirmed errors.

It is a pattern I propose, implemented here and working. Its thesis: *reliability comes not from one bigger model, but from several models that check and correct each other.*

- **Independence before consensus.** Answering without seeing each other avoids shared bias.
- **Anonymous cross-review.** Every answer earns its place on its merits.
- **Consolidation with judgement.** The judge does not average; it decides and explains.
- **Learning.** A confirmed error is recorded and corrected.
- **One engine, many tasks.** Chatting, auditing a server or acting on your computer are task types on the same pipeline.

Anyone can run it with **their own accounts** (OpenAI, Anthropic, Gemini…), with **a single OpenRouter key**, or with no keys at all in **demo mode**.

---

## Does it work? An experiment with known answers

![SARA got 60 of 60 right: one more than the best single model and 3 more than the majority vote](experimento/resultados/20261208-1157/grafico-en.svg)

Sixty questions that can be checked without argument (multi-step arithmetic, counting letters, calendar questions, decimals and trick questions), four low-cost models on OpenRouter, US$0.24 in total. This is the second run, with SARA 1.2.0 and a fresh question bank:

- **SARA got all 60 right.** The best single model, Gemma 4 31B, got 59; a majority vote of the workers, 57; the other three models, between 44 and 57.
- With 60 questions none of these differences is conclusive (exact McNemar test: p = 1 against Gemma, p = 0.25 against the vote).
- **The exact checks make the difference.** On 50 of the 60 questions SARA computed the answer itself (arithmetic, dates, letter counts, comparisons) and showed it to the judge. The vote failed 3 of those 50, because two workers agreed on the same wrong weekday or all three disagreed, and SARA got all three right. The model acting as judge missed 3 questions when answering alone; as the judge, with the checks in front of it, it missed none.
- **What it does not show.** Those checks are calculation, not intelligence: a single model with a calculator would have them too. On the 10 trick questions, where nothing can be checked, every model was right, so this time they tell no one apart. And since SARA stated 100% confidence on everything and got everything right, the confidence adjustment was not put to the test.
- **Cost:** about US$0.004 and 38 s per question with SARA, against US$0.0002 and 1.3 s for Gemma alone.

**The first run** (SARA 1.1.0, a different question bank) scored 58 of 60, one below Gemma. Both misses were the judge's call: it backed a wrong calculation against two right ones and picked the wrong weekday in a split, each time at 95–100% stated confidence. Version 1.2.0 came out of that. Re-reading those answers with its checks, not one verdict contradicts the experiment's grading, both wrong conclusions get flagged and their confidence drops to 30%.

Full reports, every answer and an independent re-check of the numbers (in Spanish): [second run](experimento/resultados/20261208-1157/informe.md) and [first run](experimento/resultados/20261208-0100/informe.md), with [its re-reading](experimento/resultados/20261208-0100/relectura-1.2.0.md). To rerun it with your own key: `python -m experimento.ejecutar`.

## Quick start

You only need **Python 3.10 or later**. Nothing to install: no `pip`, no libraries.

| System | How |
|---|---|
| **Windows** | Double-click `iniciar.bat` |
| **WSL / Linux / macOS** | `bash iniciar.sh` |
| **Any** | `python3 -m sara` |

Your browser opens at **http://127.0.0.1:8765**. Stop it with `Ctrl+C`. If the port is busy or reserved, SARA tries others and remembers the one that works.

**Demo mode.** Until at least two real models are available, SARA starts with four simulated models. They are not real AI; they show the whole mechanism, including a model that keeps making mistakes, gets caught by anonymous reviewers and is sent to recovery.

**Real models.** Create a key at [OpenRouter](https://openrouter.ai), put `OPENROUTER_API_KEY=sk-or-...` in the `.env` file and restart. `config/modelos.json` enables four cheap paid models from four companies (Gemma 4 31B, Llama 3.3 70B, Mistral Small 3.2 and Qwen3 235B) and ships templates for OpenAI, Anthropic, Gemini, Cortecs and local models through Ollama.

---

## What happens to a request

| Step | What happens |
|---|---|
| 1. Intake | ID, validation, retention and budget |
| 2. Preparation | Available models, today's judge, diversity warning |
| 3. Distribution | **The same request** to every worker, in parallel and in isolated conversations |
| 4. Answers | Each answer is **frozen** on arrival; the database refuses to modify it |
| 5. Peer review | Neutral labels (P1, P2…), hidden names, random order, shared rubric; nobody reviews their own |
| 6. Supervision | The judge reviews and can ask for one round of corrections; a deputy steps in if it fails |
| 7. Consolidation | Conclusion, contributions, corrections, disagreements, confidence and traceability |
| 8. Delivery and learning | Confirmed errors, lessons, the two-error rule and recovery |

![The "How it was decided" panel of a real question from the experiment](docs/capturas/experimento-decision.png)

*A real question from the experiment: which day of the week is 26 September 2096? Two workers said Sunday, one said Wednesday. The judge redid the calculation, kept Wednesday, which is correct, and confirmed the other two errors with evidence, so they became lessons for those models.*

**Rules that keep it honest.**

- **Daily judge election:** 70% objective metrics as a reviewer (error detection, false positives, calibration on questions with known answers, impartiality) and 30% votes from anonymous dossiers; nobody votes for itself; at most three terms in a row.
- **Errors:** a reviewer can only *suspect* an error. Confirming it takes the judge's evidence plus an independent corroboration, such as another reviewer or an exact check (arithmetic, dates, letter counts, number comparisons). An unconfirmed error never penalizes anyone.
- **Recovery:** after two confirmed errors in a row the judge prepares new exercises in the same skill and grades them; the model returns at 67% or more. With API models, "learning" means lessons in the context; SARA never touches model weights.
- **Audit trail:** every step is stored in a hash-chained log, so any answer can be traced back to who said what.

---

## SARA as an agent on your computer

The «Actuar en mi equipo» button (local install only) makes SARA **act** instead of only answering. Workers propose the next action independently; if they agree it runs, otherwise the judge picks one, fixes it or rejects them all, for example when a proposal follows instructions hidden in a web page. Reading needs no approval; **anything that changes your computer is shown to you first**.

![The agent asking for approval before creating a document (demo mode)](docs/capturas/agente-demo.png)

- Tools: list, read (including .docx and .xlsx), search, write, edit and delete files; create Word, PDF, HTML or Markdown documents and Excel or CSV sheets; run commands (PowerShell on Windows, bash on Linux and macOS); read web pages and search the web.
- Permission modes: always ask (default), files without asking, or autonomous.
- **Administrator commands** need two confirmations: yours in SARA and the operating system's (UAC on Windows, `sudo`/`pkexec` on Linux, the system dialog on macOS). The elevated process only runs the script if its SHA-256 hash matches the one SARA prepared.
- Always on: file tools cannot leave the working folder you choose; catastrophic commands are always blocked; keys and passwords are masked before any model sees them; commands run without SARA's own API keys; without a token only SARA's own page can drive the agent (CSRF and DNS-rebinding protection).

SARA can also **audit Linux servers you own** over SSH with more than 50 read-only checks, and apply fixes you approve, with backups and automatic rollback.

---

## Sharing it in the cloud

With `SARA_PUBLICO=1`, each user enters their own keys, which stay in their browser and are never written on the server; conversations are separated per user; the agent and server audits are disabled. The repository includes a `Dockerfile` and a `render.yaml` for [Render](https://render.com), and a Docker Compose setup for your own server.

---

## Command line

```bash
python -m sara                            # server + browser
python -m sara preguntar "¿Cuánto es 17 × 24?"
python -m sara modelos                    # model catalogue and availability
python -m sara pruebas                    # automated tests
python -m experimento.ejecutar            # the experiment (US$1.50 cap)
```

The code is pure Python standard library with SQLite. Start from `sara/core.py` (the request cycle), `sara/judge.py`, `sara/election.py`, `sara/learning.py` and `sara/agente_ciclo.py`.

## Limits

- Several models agreeing does **not** prove they are right. The confidence SARA reports is an assessment, not a guarantee.
- The exact checks only cover arithmetic, dates, letter counts and number comparisons, and only when the request is unambiguous; everything else depends on the evidence the models give.
- The simulated models of demo mode show the mechanism, not real answers.

## How to cite

Use the DOI of all versions, [10.5281/zenodo.24969443](https://doi.org/10.5281/zenodo.24969443), or the one of version 1.2.0, [10.5281/zenodo.24972433](https://doi.org/10.5281/zenodo.24972433). GitHub's *Cite this repository* button gives the reference from [`CITATION.cff`](CITATION.cff).

Licence: MIT.
