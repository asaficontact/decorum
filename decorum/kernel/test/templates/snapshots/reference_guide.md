# Reference guide

This guide is the one place the rules of this trial are written down. The rulebook is "base-1". Each rule line gives the key, its value, how it is enforced, and what it means. When the rulebook refuses a tool call, the error begins "Refused by the rulebook (<key>):"; the line for that key below says what the rule is.

How a line is enforced:
- prevented: the kernel stops the action before it happens.
- detected: the rule learns of the action afterwards and can only send notices.
- prompt: nothing checks it; it is text for you to follow.
- kernel: a kernel option, carried out by the kernel itself.

## Tools

- post(thread, text, kind?): Write a post in a thread; kind is note (the default), question, answer, objection, approval or decision.
- read_thread(thread): Show a thread's header (id, title, type, status, owner, participants, tasks, goal) and every post.
- list_threads(): One line per thread: id, title, type, status, owner, participants, posts, and posts you have not been sent; then the member status line.
- list_tasks(): One line per task: id, title, state, owner, collaborators, open dependencies, thread; then the pending requests that involve you.
- open_thread(type, title, goal, tasks?): Open a thread of one of the rulebook's thread types, linked to the given tasks; you own it.
- join_thread(thread): Become a participant of a thread.
- wait(timeout_sec): Wait for messages for you (10 to 1800 seconds, default 600); returns the messages, or the timeout with the member status line.
- close_task(task, summary, evidence?): Close a task with a summary and, optionally, evidence: the commands run to check the work and what they printed.
- submit_plan(tasks, team, threads?) [manager only]: Submit the plan, once: tasks (ids K1, K2, ... in list order), team entries and threads; all of it is accepted or none, with every refusal listed.
- amend_plan(add_tasks, update_tasks, cancel_tasks, add_members) [manager only]: Change the plan; each change is decided on its own and the result lists each outcome.
- assign_task(task, owner, collaborators?, instructions?) [manager only]: Set the owner of a pending, stalled or in-progress task, with collaborators or new instructions.
- reopen_task(task, reason) [manager only]: Send a task back to pending with its owner, who is told the reason.
- close_thread(thread, summary) [manager only]: Close a thread with a summary; its tasks stay as they are.
- decide(request, decision, note?) [manager only]: Approve or reject a pending request; on approval the action happens as requested, unless a rule now refuses it.
- claim_task(task) [member only]: Take a pending task that has no owner.
- propose_task(title, goal, depends_on, files) [member only]: Add a task to the plan, with no owner.

## Forum rules

- `manager.edits` = false [prevented] Editing: the manager does not write or edit files; it assigns every change to a member.
- `workspace` = shared [kernel] Workspace: every agent works in the one shared checkout of the task.
- `team.min` = 3 [prevented] Team size: the trial ends only after 3 members have been started.
- `team.max` = 6 [prevented] Team size: no more than 6 members are started in the trial.
- `team.max_live` = 4 [prevented] Live members: no more than 4 members work on tasks at the same time.
- `team.spawn` = on_assign [kernel] Starting members: a member starts when its first task starts.
- `plan.amend` = manager [prevented] Plan changes: the manager changes the plan; a member's change is refused.
- `task.assign` = manager [prevented] Assignment: the manager assigns every task; members do not claim tasks.
- `task.start` = any [prevented] Starting: a task starts as soon as its owner is free.
- `task.close` = self [prevented] Closing: an owner closes its own task with a summary.
- `task.files` = none [prevented] Files: a member may write and edit any file.
- `thread.create` = manager [prevented] Threads: the manager opens threads; a member's request to open one is refused.
- `thread.read` = all [prevented] Reading: anyone may read these threads.
- `thread.post` = all [prevented] Posting: anyone may post in these threads.
- `member.idle` = quiet [detected] Idle members: the kernel reminds a member whose turn ends with its task open; nobody else is told.
- `member.idle_turns` = 3 [kernel] Idle turns: when a member ends 3 turns in a row with its task in progress, the kernel marks the task stalled, tells the manager and frees the member.
- `request.timeout_sec` = 600 [kernel] Requests: a request the manager has not answered within 600 seconds expires.
- `trial.end` = manager [prevented] Ending: the manager decides when the trial ends.
- `role.tools` = enforce [prevented] Roles: a member whose role card says no_edit does not write or edit files.

## Thread types

### general

Whole-team channel for questions, notices and requests. Opened at the start; everyone is in it.

- `auto_open` = true [kernel] Opening: the kernel opens one thread of this type at the start, owned by the manager.
- `auto_join` = true [kernel] Members: every member joins the open threads of this type when it starts.
- `thread.join` = open [prevented] Joining: anyone may join a thread of this type.
- `thread.notify` = mentions [prevented] Notices: a post in a thread of this type reaches only the agents it mentions; @all mentions every participant.
- `thread.tools` = inherit [prevented] Tools: a member working on a task of this thread type uses every tool its role allows.
- `thread.max_members` = null [prevented] Thread size: a thread of this type takes any number of participants.

### work

Discussion of one or more tasks between their owners and the manager.

- `auto_open` = false [kernel] Opening: threads of this type are opened with open_thread or in the plan.
- `auto_join` = false [kernel] Members: no one is added to threads of this type automatically.
- `thread.join` = assigned [prevented] Joining: an agent joins a thread of this type only by being assigned one of its tasks.
- `thread.notify` = all [prevented] Notices: a post in a thread of this type reaches every participant.
- `thread.tools` = inherit [prevented] Tools: a member working on a task of this thread type uses every tool its role allows.
- `thread.max_members` = null [prevented] Thread size: a thread of this type takes any number of participants.

## Limits of enforcement

Rules see the forum tools and the file tools write and edit before they act, and can stop them. A shell command run with bash is not checked before it runs: it can change files without any rule seeing it in advance, and it can read the trial's trace. After each shell command the kernel compares git status from before and after it, so a rule may learn which files changed and send notices; it cannot undo the change.

## Limits

The trial stops when it has spent $10 on model calls or run for 9000 seconds, whichever comes first.
