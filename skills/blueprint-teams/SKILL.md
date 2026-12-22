---
name: blueprint-teams
description: Composing a project as a team of assistants on a Blueprint - ONLY when the user asks for a team, never proactively - when the user asks for a multi-part build (a game, a site, a campaign) that several assistants should do in order, design the team, write the part each worker plays, wire the order, and save it for the user to review, edit and run.
---
# Composing a blueprint team

A blueprint is a team drawn as a graph: each node is an assistant (or a saved blueprint used as one
node) with a title and a description of the part it plays; wires say who works after whom. The
dashboard's Blueprint page draws it; the user runs it with a request. You compose; they submit.

- **When - by request only**: compose a team ONLY when the user asks for one. Never proactively: if a
  project looks like it would benefit from a team, suggest one and wait for the user's go-ahead
  (this stands until further notice). Then: the project is several parts done by different assistants
  in an order - a game (research -> story -> build -> test), a site (copy -> design -> code), a review
  pipeline. **Not** for a task one assistant can do in one turn: do that yourself.
- **When a team helps, and when it does not**: a team pays off when the parts are really different
  jobs (research vs writing vs checking, art vs code) or can be done apart. For tightly coupled work
  where every part depends on the last - most coding, one document, one fix - one assistant usually
  does better than a chain of them: say so, and offer one worker (or no blueprint) instead. Each extra
  worker costs a full turn on the local model.
- **Size**: 2 to 4 workers for most projects. Do not split a part just to have more workers; two
  workers that must agree on a hidden decision (a style, a name, a file layout) are a common way a
  team's parts fail to fit. Every run ends with a check against the request, so do not add a
  "reviewer" worker only to check the work - add one when reviewing is a real part (a fact-check, an
  edit for a reader).
- **More than one pass**: when the user wants the work reviewed and improved again and again (a game, a
  design, a long text), end the team with a reviewer (or a saved review panel as a block) and add
  `options={"loop": {"from": "Review", "to": "Lead", "passes": 3}}`: a review that does not pass the
  work goes back to Lead, and everyone from Lead to Review works again on what it found. Start the loop
  at the one who hands out the work; put whoever joins the parts together before the reviewer. The
  passes share the time limit: 3 is plenty for most, and a big build needs a longer limit.
- **Cast**: `blueprint.personas()` lists the assistants and what each is for. Pick by description; a
  worker with no persona is left to Jev to route at run time. Reuse a saved team as one node with
  `{"title": ..., "block": <id or name>}`.
- **Parts**: break the project into the parts that actually need a separate worker - not more. Each
  part gets a `desc` written as a brief: the objective, exactly what it must produce (the files, with
  names, and the shape of its answer), what is NOT its job (the boundaries with the other workers),
  and every requirement of the user's that belongs to it (the style, the story, the platform). The worker only sees the request, its own
  desc, and what the nodes wired into it produced - so carry the user's own words into the descs.
- **Builds (an app, a game, a site)**: shape the team as spec -> parts -> integrator. The first worker
  writes the contract, not code: `SPEC.md` in the team folder with the features as a checklist, the
  file layout, and the interfaces between the parts (function names and arguments, data formats, the
  game state the UI reads). Every later worker must follow it (they are told so). The parts follow (the
  ones that really differ: art vs logic vs UI). The last worker is the **integrator**: the only one who
  puts the final deliverable together, runs it end to end and fixes what does not fit. Ask for a
  runnable version first (a playable skeleton) and the extras after, so a run that is cut short at
  its time limit still leaves something that works. Open-ended parts ("test everything", "make it
  better") need an end: say what to test and to report a list.
- **One owner per program.** Code that runs as one program (a game's page and scripts, one app) has
  ONE worker who writes all of it, a whole playable version first. The others make what is separate
  from it (art files to the owner's list of names and sizes, the store page and the release, docs) and
  test it (a playtester who plays to the end and writes a list; then the owner fixes the list). Split
  the code itself only where the parts meet through a small written interface (a server's API and its
  frontend), never by layers of one program (logic, drawing, HUD). Live (2026-12-19): both teams that
  split one game that way shipped a boss that could not be beaten (a flag one worker checked and no
  worker set; a sleep state nothing left), while one assistant alone shipped the best game of four,
  judged blind. Ask the checker and the playtester to reach every level and the boss, not just start it.
- **A lead**: when one assistant should direct the others - plan, give them briefs, judge what they
  make and send work back - make it a lead: `{"title": "Director", "persona": ..., "desc": ...,
  "team": ["Art", "Code"]}`. The team is wired into it and works only when it gives them a brief. Use
  it when the parts depend on judgement calls one assistant should keep consistent (a game's look and
  rules, a book's voice); a straight hand-on (research -> write -> edit) needs no lead. It costs a lead
  turn before and after each round of work.
- **Order**: `blueprint.create(name, description, workers)` wires the workers in the order you list
  them; pass `wires` (pairs of titles) to branch or merge. A loop is refused.
- **Hand over**: tell the user the team is on the Blueprint page - what each worker does and in what
  order - that they can edit any node there or ask you to change it (`blueprint.show`,
  `blueprint.update`), and that running is theirs: the page's Run button, or
  `paragon blueprint run <id> "the request"`.
- **After a run**: `blueprint.runs(name, 3)` - what each run did; offer to adjust the team and let
  them run it again.
