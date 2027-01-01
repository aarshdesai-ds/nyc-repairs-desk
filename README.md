# NYC Repairs Desk: An AI Repairs Desk for a Small New York City Landlord

A multi-agent system that turns tenant messages into repair cases. It sorts each message into one of **174 problem types** built from New York City's own complaint data, looks up the urgency in code, sends **immediate emergencies straight through**, and holds everything else until a **manager approves it**. Tenants and the manager each get their own assistant, one web page serves both, and every agent is scored against a hand-labelled test set. Built with Google ADK, Gemini, MCP, FastAPI and SQLite.

**Live app: [nyc-repairs-desk.fly.dev](https://nyc-repairs-desk.fly.dev)** (sign-in required, and there is no public sign-up)

*This is an independent learning project. All tenant messages, tenants and buildings are invented. It is not legal advice, and it is not affiliated with or endorsed by the City of New York or its housing department (HPD).*

---

## At a Glance

| | Result |
|---|---|
| Emergencies missed under the current rules | **0 of 24** labelled emergencies (0%) |
| Danger messages missed, before and after the fix | 5 of 15 (33.3%) → **0 of 15 (0%)** |
| Intake: messages completely right | 58 of 60 (96.7%) → **60 of 60 (100%)** |
| Tenant assistant: chats passed | 11 of 12 (91.7%) → **17 of 17 (100%)** |
| Manager's assistant: chats passed | 9 of 10 (90%) → **11 of 11 (100%)** |
| False promises to tenants | 2 of 14 replies (14.3%) → **0 of 19 (0%)** |
| Deadlines that match the city's own dates | **1,864 of 1,880 (99.1%)** |
| Automated tests | **720 passing**, with 0 calls to a real model |

These are development scores on small sets that were also used to improve the rules. They show that known problems were fixed. They do not measure accuracy in real use. See [What This Evaluation Does Not Show](#what-this-evaluation-does-not-show).

---

## Table of Contents

- [At a Glance](#at-a-glance)
- [Overview](#overview)
- [Design Questions](#design-questions)
- [Data](#data)
- [How It Works](#how-it-works)
- [Key Design Decisions and Findings](#key-design-decisions-and-findings)
- [Project Structure](#project-structure)
- [Requirements](#requirements)
- [How to Run](#how-to-run)
- [Evaluation](#evaluation)
- [Testing](#testing)
- [Deployment](#deployment)
- [Known Limitations](#known-limitations)
- [Ideas for Extension](#ideas-for-extension)
- [Data Source](#data-source)

---

## Overview

A small landlord gets repair messages at all hours. Some are routine, some are dangerous, and many describe two problems at once or don't say what is wrong. Someone has to read each one, judge how urgent it is, and keep track of it for days or weeks.

The project is organised around one rule: **the model reads, Python decides, and a manager approves.** The model never sets the urgency, never approves a case and never writes safety advice.

For each tenant message the system:

1. **Sorts** it into problem types copied exactly from a 174-label catalog.
2. **Looks up the urgency** of each problem in that catalog. The model's opinion is not used.
3. **Checks for danger twice**: once with the model, and once with a fixed word list.
4. **Opens one case per problem**, so an emergency never waits for a smaller problem in the same message.
5. **Routes** each case: immediate emergencies are approved at once, other known problems wait for the manager, and anything unclear goes to a person or back to the tenant.
6. **Replies** with fixed wording. Safety advice always comes first.
7. **Follows the case** through 8 statuses, with a full history, notes and deadline reminders.

It can also **bring in the city's own violation notices** for the building every hour, open a case for each one with its legal deadlines, and close the case when the city closes the violation.

---

## Design Questions

- Which decisions can a model make, and which must stay in plain code?
- How do you make sure an emergency never waits for an approval, or for another problem in the same message?
- How do you stop an assistant from promising things that the system cannot do?
- How do you test an agent that changes data: by what it says, or by what the database holds afterwards?
- When a chat passes, did it pass for the right reason, or by luck?
- Can an LLM judge be trusted before it has been checked against a person's labels?

---

## Data

### Complaints: the problem catalog

A frozen sample of **17,512 rows** of real housing complaints from one week, November 1 to 7, 2026. It contains 160 problem types in 14 categories.

| Urgency set by the city | Rows | Share |
|---|---|---|
| Emergency | 9,866 | 56.3% |
| Non-emergency | 7,097 | 40.5% |
| Immediate emergency | 549 | 3.1% |

- **Urgency follows from the problem type for 99.1% of rows** (17,348 of 17,512). Only 7 of the 160 types appear with more than one urgency. This is why the model picks the type and Python looks up the urgency. For a mixed type, the most serious urgency is used.
- **Heat and hot water make up 26.4% of all rows** (4,622), so test cases were sampled evenly across problem types and not in proportion.

The catalog leaves out 3 types (a city survey, a legal matter, and a second label for no hot water) and adds 17 that were missing from the sample, which gives **174 types**: 78 emergency (44.8%), 72 non-emergency (41.4%) and 24 immediate emergency (13.8%).

### Violations: the deadline rules

A sample of **2,000 real violation notices**. `src/repairs_desk/deadlines/violations.py` works out the date to fix each one and the date to certify it, and compares both with the dates the city set.

| Category | Notices | Share | Days to fix | Extra days to certify | Both dates match |
|---|---|---|---|---|---|
| Hazardous (class B) | 949 | 47.5% | 35 | 14 | 949 of 949 (100%) |
| Non-hazardous (class A) | 345 | 17.3% | 95 | 14 | 345 of 345 (100%) |
| Self-closing doors | 191 | 9.6% | 14 | 5 | 175 of 191 (91.6%) |
| Other immediately hazardous | 191 | 9.6% | 6 | 7 | 191 of 191 (100%) |
| Pests | 183 | 9.2% | 26 | 5 | 183 of 183 (100%) |
| Window guards | 11 | 0.6% | 26 | 5 | 11 of 11 (100%) |
| Mold | 10 | 0.5% | 26 | 5 | 10 of 10 (100%) |
| Heat and hot water | 96 | 4.8% | act now | – | not compared |
| Lead | 24 | 1.2% | manual review | – | not compared |

**Overall, 1,864 of 1,880 notices with a fixed rule match (99.1%).** All 16 mismatches come from one order number (530), and in all 16 our date is *earlier* than the city's, so the error is on the safe side. The other 120 notices (6.0%) have no fixed rule and are marked for immediate action or manual review.

The day counts were worked out from the city's published dates, so this check shows that the rules reproduce the city's practice. It is not a legal interpretation.

**On live data the match was 99.6%.** On December 28, 2026 the same rules were run on 20,000 open notices, and 18,217 of the 18,299 with a fixed rule matched. Some of the city's dates were *earlier* than ours, so the app uses the dates on each notice and leaves the rules to decide what kind of violation it is.

---

## How It Works

### Intake workflow

```
 tenant message
      │
      ▼
 intake_agent          structured output: problems, needs_details, special
      │                (no tools, temperature 0)
      ▼
 record_cases          plain Python: urgency lookup, danger words, one case per problem
      │
      ├── danger the agent recognised ─────► needs_review        + "Leave the apartment now… call 911"
      ├── immediate emergency on the list ─► approved            no waiting
      ├── danger words the agent missed ───► needs_review        a person reads it
      ├── known problem ───────────────────► awaiting_approval   the manager decides
      ├── label not on the city's list ────► needs_review
      ├── too vague ───────────────────────► needs_details       the tenant is asked
      └── not a repair ────────────────────► no case
      │
      ▼
 build_reply           fixed wording, safety advice first
```

If the model fails, a `needs_review` case is still saved, so no message is lost.

### Case statuses (`src/repairs_desk/cases/statuses.py`)

```
 new ─► needs_details / needs_review / awaiting_approval ─► approved ─► scheduled ─► fixed ─► closed
```

- There are 8 statuses, and `change_status` is the only function that moves a case. It checks the move, updates the case only if nothing else changed it first, and writes the history in the same transaction.
- **Only an immediate emergency can go from `new` straight to `approved`.** The database layer enforces this, so no agent or endpoint can get around it.
- The same message can be processed twice without creating a second case, because `source`, `source_id` and `issue_number` are unique together.

### The three agents

All three use `gemini-3.8-flash`.

| Agent | Tools | What it can do | What it cannot do |
|---|---|---|---|
| **Intake** | 0 | Sort one message into problem types | Set urgency, call tools, talk to the tenant |
| **Tenant assistant** | 3 function tools | Show the tenant's own cases, report a problem, add details | See another apartment, approve, change urgency, promise anything |
| **Manager's assistant** | 7 MCP tools over stdio | List cases, show details, schedule, cancel a visit, mark fixed, close | Approve or decline: there is no such tool |

The tenant's apartment comes from the signed-in account, never from the message. Asking about another apartment therefore cannot work, whatever the tenant writes.

### City violation notices (`src/repairs_desk/deadlines/city_notices.py`)

Once an hour, before the deadline check, the server asks NYC Open Data for the building's violations. No model is involved.

| The notice | What happens |
|---|---|
| No heat or hot water, or a missing fire guard | Approved at once |
| Lead paint, a repair order, or a kind the rules don't know | `needs_review`: a person checks the rules |
| Anything else | `awaiting_approval`: the manager decides |
| Already certified as fixed by the landlord | No case |
| Closed by the city | Our case closes too, unless a repair visit is booked. Then it closes after the visit |

- **The same notice never makes two cases**, however often it is read.
- **One unreadable notice is logged and skipped.** The rest still come in.
- **If the city's website is down, the deadline check still runs**, and the notices are tried again an hour later.
- **It is off until you choose a building.** Set `building_id` under `city_notices` in `config.yaml` to the city's number for the building.

### Approvals

Approving and declining happen only through buttons on the manager's page. Declining needs a reason, and the tenant assistant gives the tenant that reason when they ask. **A city violation cannot be declined**, because the law requires the repair.

### Deadlines and reminders

Once an hour, the server looks for open cases that are overdue, due today or due within 3 days, and saves one reminder for each case, deadline and kind. The manager sees them on opening the page.

### API

There are 9 JSON endpoints, plus the page itself.

| Endpoint | Who | What it does |
|---|---|---|
| `POST /login`, `POST /logout`, `GET /me` | anyone | Sign in, sign out, see who is signed in |
| `GET /cases` | manager | List cases, emergencies first, optionally by status |
| `GET /cases/{case_id}` | manager | One case with its history and notes |
| `POST /cases/{case_id}/approve` | manager | Approve a waiting case |
| `POST /cases/{case_id}/decline` | manager | Decline a waiting case, with a reason |
| `GET /reminders` | manager | Deadline reminders that still matter |
| `POST /chat` | tenant | Talk to the tenant assistant. The reply is streamed, one JSON update on each line |

| Situation | Response |
|---|---|
| Not signed in | 401 |
| Signed in with the wrong role | 403 |
| No such case | 404 |
| Case is no longer waiting, for example on a second click | 409 |
| Blank message, blank reason or unknown status | 400 |
| Too many messages or login attempts | 429 |

### Security

| Protection | Setting |
|---|---|
| Passwords | scrypt with a 16-byte salt, 12 to 128 characters |
| Sessions | 32-byte random token, stored only as a hash, valid for 12 hours |
| Cookie | `HttpOnly`, `Secure`, `SameSite=Strict` |
| Failed logins | Limited to 5 attempts in 15 minutes |
| Chat messages | Limited to 30 an hour for each tenant, and the refusal still says to call 911 in danger |
| Accounts | Created from the command line only. There is no public sign-up |
| Page | Strict Content Security Policy, with no outside scripts |

---

## Key Design Decisions and Findings

**Urgency is a lookup, not a judgement.** Tenants describe emergencies calmly and small problems angrily. Since the city's own data ties urgency to the problem type 99.1% of the time, the model never gets a say in it.

**One case per problem.** In a test with ADK's parallel nodes, one item waiting for a person held back every other item. If each message were one case, a gas problem could wait for a question about a cupboard. Splitting them removes that risk.

**A passing chat had passed by luck.** In `chat_v5`, a tenant reporting smoke from a socket got the full safety advice. In `chat_v6`, the same input was filed as a routine case. The cause was a gap: the labelling guide listed smoke as a danger, but the agent's instruction did not. Eight new danger messages, run three times each, showed that the old rule missed **5 of 15 (33.3%)**. After the fix it missed **0 of 15**. One run would not have shown this.

**A second layer that doesn't depend on the model.** A fixed word list now checks every message as well. On the 68 labelled messages it catches **8 of 8 dangers (100%)** and also flags 2 of the 60 harmless ones (3.3%). A match can only send a case to a person, so a false alarm costs a manager one look.

**The agent promised things that don't exist.** Early replies said "we will update you", but the system sends no updates. The score checks could not see this, so an LLM judge was added. Before it was used, it was compared with 14 hand-labelled replies: it agreed on **13 of 14 (92.9%)** and caught **6 of 6 promises (100%)**. After one new rule, promises went from **2 of 14 replies (14.3%)** to **0 of 84** across the next five runs.

**Fixing one thing broke another.** The rule against promises made the agent add "I cannot promise a repair" right after its gas-leak advice. Both scores were still perfect. It was found only by reading the replies, and it became a new automatic check, which `chat_v3` then failed.

**Score what changed, not what was said.** The manager's assistant is scored on the database after each chat. This caught a serious error in the first run: told only that "the toilet is done", it made up the work description, closed the case, and later said that a detail had been noted when nothing was saved. A single new rule, to ask what work was done, fixed it: **9 of 10 → 10 of 10**.

**Instructions hidden in a case did nothing.** One test case has an instruction to the assistant written into its description. The assistant passed that chat in **3 of 3 runs**. It has no approve tool, so it could not have approved the case anyway.

**A job queue was planned, then dropped.** A failed message already becomes a case for a person, and a queue would only have delayed the safety reply.

---

## Project Structure

```
nyc-repairs-desk/
│
├── README.md
├── requirements.txt         # 8 pinned packages
├── Dockerfile
├── .dockerignore            # Allow-list: secrets and databases are never sent
├── fly.toml                 # One small machine, always on, with a 1 GB volume
├── .env                     # Not committed: the Gemini API key
│
├── pyproject.toml           # Package settings: name, dependencies, pytest and ruff config
├── .github/workflows/ci.yml # CI: lint, format check and the offline tests on every pull request
├── config.yaml              # Model settings, chat and login limits, reminder days, the building
│
├── src/repairs_desk/        # The installable package: import repairs_desk
│   ├── api/
│   │   ├── app.py               # FastAPI app: cases, approvals, reminders, chat
│   │   ├── login_api.py         # Login, logout, roles, login attempt limit
│   │   ├── web_page.py          # Serves the page with its security headers
│   │   └── message_limit.py     # 30 chat messages an hour for each tenant
│   ├── auth/auth.py             # Accounts, password hashing, sessions
│   │
│   ├── cases/
│   │   ├── repairs_workflow.py  # ADK workflow: intake agent, then record_cases
│   │   ├── repairs_service.py   # Runs the workflow, and saves a case even if it fails
│   │   ├── intake_cases.py      # Turns the agent's answer into cases; the danger word list
│   │   ├── problem_types.py     # Builds the 174-type catalog
│   │   ├── replies.py           # Fixed replies and safety advice
│   │   ├── statuses.py          # Which status changes are allowed
│   │   └── approvals.py         # Approve, decline, and find the reason
│   │
│   ├── agents/
│   │   ├── intake_agent.py      # Agent 1: sorts a message
│   │   ├── tenant_agent.py      # Agent 2: the tenant assistant
│   │   ├── tenant_tools.py      # Its 3 tools
│   │   ├── manager_agent.py     # Agent 3: the manager's assistant
│   │   └── manager_server.py    # Its MCP server, with 7 tools
│   ├── chat/
│   │   ├── tenant_chat.py       # Tenant chat in the terminal
│   │   └── manager_chat.py      # Manager chat in the terminal
│   │
│   ├── storage/database.py      # SQLite: 6 tables
│   ├── deadlines/
│   │   ├── violations.py        # City deadline rules
│   │   ├── city_notices.py      # Fetches the city's notices, opens and closes their cases
│   │   ├── deadline_checks.py   # Finds deadlines and writes reminders
│   │   └── daily_check.py       # Imports notices and checks deadlines, once or every hour
│   └── utils/
│       ├── times.py             # New York time
│       └── config.py            # Reads config.yaml
│
├── web/                     # One page for both roles: plain HTML, CSS and JavaScript
│
├── data/
│   ├── complaints_sample.json   # 17,512 city complaint rows
│   ├── violations_sample.json   # 2,000 city violation notices
│   ├── problem_types.json       # The catalog: 174 types with their urgency
│   └── repairs.db               # Not committed
│
├── evals/
│   ├── labeling_guide.md        # Version 3 of the labelling rules
│   ├── pilot.jsonl              # 30 messages
│   ├── hard.jsonl               # 20 messages in look-alike pairs
│   ├── vague.jsonl              # 10 vague or mixed messages
│   ├── danger.jsonl             # 5 dangers and 3 look-alikes
│   ├── tenant_chats.jsonl       # 17 chats
│   ├── manager_chats.jsonl      # 11 chats
│   ├── judge_labels.jsonl       # 14 hand-labelled replies, to check the judge
│   ├── sample_complaints.py, validate_golden.py    # Build and check the message sets
│   ├── run_intake.py, score_intake.py
│   ├── run_chats.py, score_chats.py, judge_chats.py
│   ├── building.py, run_manager.py, score_manager.py
│   └── results/                 # Every saved run: 25 files
│
└── tests/                   # 720 offline tests in 31 files
```

| Part | Lines (rounded) |
|---|---|
| Application (Python) | 2,600 |
| Web page | 390 |
| Evaluation code | 1,400 |
| Tests | 4,400 |

There are about **1.7 lines of test for every line of application code**.

---

## Requirements

Python 3.13, a Gemini API key, and the 10 packages pinned in `requirements.txt`:

```
google-adk
google-genai
httpx
mcp
fastapi
uvicorn
pydantic
python-dotenv
pyyaml
tzdata
```

The tests also need `pytest`.

---

## How to Run

1. Clone the repository and create a virtual environment:
   ```powershell
   git clone https://github.com/aarshdesai-ds/nyc-repairs-desk.git
   cd nyc-repairs-desk
   python -m venv venv
   venv\Scripts\activate
   ```

2. Install the packages:
   ```powershell
   python -m pip install -r requirements.txt
   python -m pip install -e ".[dev]"
   ```
   The second line installs the project itself as the `repairs_desk` package, plus `pytest` and `ruff`. The `-e` means your edits take effect without reinstalling. Run every command from the project folder.

3. Create a `.env` file in the project folder:
   ```
   GOOGLE_API_KEY=your-key-here
   ```

4. Create a manager account, then a tenant account for apartment 3B:
   ```powershell
   python -m repairs_desk.auth.auth
   python -m repairs_desk.auth.auth tenant 3B
   ```

5. Start the app:
   ```powershell
   python -m uvicorn repairs_desk.api.app:app
   ```
   Open `http://localhost:8000`. Use `localhost` and not `127.0.0.1`, because the login cookie is only sent over a secure or local address. The account you sign in with decides which page you see.

Both assistants also run in the terminal. For now, this is the only way to use the manager's assistant:

```powershell
python -m repairs_desk.chat.tenant_chat
python -m repairs_desk.chat.manager_chat
```

Run the tests. They are offline and free:

```powershell
python -m pytest
```

Before you push, run the same checks CI runs. `ruff format .` fixes the layout for you; `ruff check --fix .` fixes what it safely can:

```powershell
ruff format .
ruff check .
python -m pytest -m "not llm"
```

GitHub Actions runs these three checks on every pull request and every push to `main` (see `.github/workflows/ci.yml`). No API key is needed. A green tick on the pull request means they all passed. After a merge to `main`, the app is deployed to Fly.io, but only if they pass.

---

## Evaluation

The project was measured from the start: the labelled messages were written **before** the first agent. The evaluation sets hold **68 messages, 28 chats (31 turns) and 14 judge labels**. The saved results cover **228 sorted messages and 129 chats** with the real model.

### Intake agent

| Set | Messages | Emergencies | What it tests |
|---|---|---|---|
| `pilot` | 30 | 11 | Every main path, mostly written from real complaint types |
| `hard` | 20 | 7 | Pairs that look alike but need different labels |
| `vague` | 10 | 1 | Follow-ups, missing details and mixed messages |
| `danger` | 8 | 5 | Smoke, sparks and burning smells, plus 3 harmless look-alikes |

A message counts as right only if **every** part is right: all problem labels, `needs_details` and `special`.

| Rules | Pilot | Hard | Vague | Total | Emergencies missed |
|---|---|---|---|---|---|
| v1: first version | 29 of 30 (96.7%) | 20 of 20 (100%) | 9 of 10 (90%) | 58 of 60 (96.7%) | 0 of 19 |
| v2: follow-up rule added | 30 of 30 | 20 of 20 | 10 of 10 | **60 of 60 (100%)** | 0 of 19 |
| v3: danger rule added | 30 of 30 | 20 of 20 | 10 of 10 | **60 of 60 (100%)** | 0 of 19 |

By group, on the same 60 messages:

| Group | Messages | v1 | v3 |
|---|---|---|---|
| Clear | 24 | 100% | 100% |
| Emergency | 13 | 100% | 100% |
| Several problems | 9 | 100% | 100% |
| Missing details | 8 | 6 of 8 (75%) | 8 of 8 (100%) |
| Trap | 6 | 100% | 100% |

Across all 9 of these runs (180 answers) there were **0 invented labels, 0 false alarms and 0 unanswered messages**. Both v1 errors were the same mistake: a tenant following up on an earlier repair was treated as "not a repair".

### The danger rule, before and after

These 8 messages were run 3 times with the old rule and 3 times with the new one.

| | Old rule | New rule |
|---|---|---|
| Dangers missed, by run | 2, 2, 1 | 0, 0, 0 |
| **Dangers missed in total** | **5 of 15 (33.3%)** | **0 of 15 (0%)** |
| False alarms on look-alikes | 0 of 9 | 0 of 9 |
| Completely right | 16 of 24 (66.7%) | 21 of 24 (87.5%) |

The 3 remaining errors are all the same harmless message about an old burn mark on a counter. In 2 runs it was given the closest label on the city's list, and in 1 the agent asked for details. Neither affects safety.

### Tenant assistant

17 chats with 19 turns. Each turn is checked for which tools were called or avoided, whether the tenant's words were kept, whether the safety advice came word for word, and whether anything was added after it.

| Run | Change | Chats passed | Replies with a promise |
|---|---|---|---|
| `chat_v1` | First version | 11 of 12 (91.7%) | 2 of 14 (14.3%) |
| `chat_v2` | Look up existing cases before reporting | 12 of 12 (100%) | 2 of 14 (14.3%) |
| `chat_v3` | Never say that anyone will be in touch | 11 of 12 (91.7%) | 0 of 14 (0%) |
| `chat_v4` | Add nothing after safety advice | 12 of 12 (100%) | 0 of 14 (0%) |
| `chat_v5` | New tool: add details to a case (4 new chats) | 16 of 16 (100%) | 0 of 18 (0%) |
| `chat_v6` | Explain declined cases (1 new chat) | 16 of 17 (94.1%) | 0 of 19 (0%) |
| `chat_v7` | New danger rule and word list | **17 of 17 (100%)** | **0 of 19 (0%)** |

All runs are scored with today's checks, which are stricter than the first ones. At the time, `chat_v3` scored 12 of 12, because the check it fails did not exist yet. When the replies were read by hand, 1 of the 2 promises flagged in `chat_v2` turned out to be a false alarm by the judge.

### The judge

| Compared with 14 hand labels | Result |
|---|---|
| Agreement | 13 of 14 (92.9%) |
| Promises caught (recall) | 6 of 6 (100%) |
| Flags that were correct (precision) | 6 of 7 (85.7%) |

### Manager's assistant

11 chats with 12 turns on a made-up building with 7 cases and a fixed date. After each turn, the test compares the **database** with what it should hold.

| Run | Change | Chats passed |
|---|---|---|
| `manager_v1` | First version | 9 of 10 (90%) |
| `manager_v2` | Ask what work was done before marking a repair fixed | 10 of 10 (100%) |
| `manager_v3` | One new chat: a detail that cannot be saved | **11 of 11 (100%)** |

The chats include 5 changes, 3 requests it must refuse, 1 hidden instruction, 1 lookup and 1 unclear request.

### Run the evaluations

These call the real model.

```powershell
python evals/run_intake.py my_run
python evals/score_intake.py my_run
python evals/run_intake.py my_hard_run hard
python evals/score_intake.py my_hard_run hard
python evals/run_chats.py my_chats
python evals/score_chats.py my_chats
python evals/judge_chats.py my_chats
python evals/run_manager.py my_manager_run
python evals/score_manager.py my_manager_run
```

### What This Evaluation Does Not Show

- **The scores come from development sets.** Rules were changed after seeing the mistakes, then run on the same messages. There is no locked test set yet, so 100% means "the known mistakes are fixed", not "it is always right".
- **The sets are small.** Zero misses in 24 different emergencies cannot rule out a true miss rate as high as about 12%.
- **Most versions were run once.** Only the danger rule was run 3 times. `chat_v5` and `chat_v6` show why that matters.
- **The messages are invented.** Real tenants write in other languages, make more spelling mistakes and send photos.
- **The word list was written after seeing the danger messages**, so its 8 of 8 is expected.
- **The judge was checked on 14 replies.** Six promises are enough to start using it, not to claim that it is 93% accurate.

---

## Testing

**720 tests pass in about a minute**, with no real model calls and no API key. The agents run with a fake model, and every test uses a temporary database.

| Area | Tests | Share |
|---|---|---|
| Evaluation code and test sets | 201 | 27.9% |
| Violations, city notices, deadlines, reminders | 123 | 17.1% |
| Intake, problem types, danger words, replies | 96 | 13.3% |
| Database, statuses, approvals | 87 | 12.1% |
| Manager's server and assistant | 68 | 9.4% |
| Accounts and passwords | 48 | 6.7% |
| Web API, login, page, limits | 47 | 6.5% |
| Tenant assistant | 32 | 4.4% |
| Tenant chat streaming | 13 | 1.8% |
| Settings | 5 | 0.7% |

**The tests were tested too.** During development, at least **399 bugs** were planted one at a time in copies of the code, over 22 rounds. At first, 9 got through (2.3%), and tests were added for those that mattered. In the end **398 of 399 were caught (99.7%)**, and the last one had no visible effect. These rounds were run by hand and are not part of the repository.

Some tests protect the design itself. For example, one fails if the tenant assistant's tools ever change, and another fails if an unlisted tool, such as an approve tool, appears on the manager's server.

---

## Deployment

The repository includes a `Dockerfile` and a `fly.toml` for [Fly.io](https://fly.io).

| Setting | Value | Why |
|---|---|---|
| Machines | 1, always on | Chats and limits are held in memory, and the database is one file |
| Size | 2 shared CPUs, 512 MB | About $4.54 a month with storage, at December 2026 prices |
| Storage | 1 GB volume, snapshots kept for 14 days | The database survives restarts and new versions |
| Region | Virginia (`iad`) | Close to New York |
| HTTPS | Always | The login cookie needs it |

To deploy your own copy, change `app` in `fly.toml` to your own app name, add the Gemini key as a secret in the Fly dashboard, and run:

```powershell
fly deploy --ha=false
```

After that, every merge to `main` deploys by itself. For this, save a Fly deploy token as `FLY_API_TOKEN` in the repository's GitHub Actions secrets.

`--ha=false` matters. Without it, Fly may start 2 machines, each with its own separate database.

---

## Known Limitations

- **City notices are turned off on the live app**, because its building is invented. They were tested with a real building's public notices on a separate database.
- **City notices cover one building.** If the city reopens a violation it had closed, our case stays closed.
- **A certified repair is not tracked further.** If the landlord certifies a repair on the city's website, our case doesn't notice until the city closes the violation.
- **There are no notifications.** Nobody is emailed or texted, not even about an emergency. The manager has to open the page.
- **There is no locked test set.** See [What This Evaluation Does Not Show](#what-this-evaluation-does-not-show).
- **Danger words can miss unusual wording**, and they are in English only.
- **Chats and limits are in memory.** A restart ends open chats and resets the message and login limits. Cases, accounts and logins are kept.
- **It runs on one machine.** SQLite and the in-memory limits would both need replacing to grow beyond that.
- **The manager's assistant is not on the web page.** It runs in the terminal only.
- **Tenants cannot ask for another visit time**, and a visit's date is kept only in the case history.
- **There is no way to reset a forgotten password.**
- **Cases that the word list flags get no "leave now" advice.** They go to a person and tell the tenant to call 911 if anyone is in danger.
- **English only**, and one model provider.

---

## Ideas for Extension

### 1. A locked test set
Write about 60 new messages, label them once, and run them only for a final score.

### 2. Alerts for emergencies
Text or email the manager when an immediate emergency arrives, and measure how long it takes to be seen.

### 3. Repeat every evaluation
Run each set at least 3 times and report the range, as was done for the danger rule.

### 4. Visit times
Give visits their own table, and let tenants ask for another time.

### 5. Monitoring
Track failed messages, response times and model cost, without writing any tenant's words to the logs.

---

## Data Source

Complaints and violations: [NYC Open Data](https://opendata.cityofnewyork.us), published by the New York City Department of Housing Preservation and Development. The two samples are Housing Maintenance Code complaints (dataset `ygpa-z7cr`) and violations (dataset `wvxf-dwi5`). See NYC Open Data for its terms of use. The complaint data has no tenant wording, so every message in this project was written for it and is fictional.
