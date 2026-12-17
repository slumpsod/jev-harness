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
- **Cast**: `blueprint.personas()` lists the assistants and what each is for. Pick by description; a
  worker with no persona is left to Jev to route at run time. Reuse a saved team as one node with
  `{"title": ..., "block": <id or name>}`.
- **Parts**: break the project into the parts that actually need a separate worker - not more. Each
  part gets a `desc`: the part it plays, what it must produce, and every requirement of the user's
  that belongs to it (the style, the story, the platform). The worker only sees the request, its own
  desc, and what the nodes wired into it produced - so carry the user's own words into the descs.
- **Order**: `blueprint.create(name, description, workers)` wires the workers in the order you list
  them; pass `wires` (pairs of titles) to branch or merge. A loop is refused.
- **Hand over**: tell the user the team is on the Blueprint page - what each worker does and in what
  order - that they can edit any node there or ask you to change it (`blueprint.show`,
  `blueprint.update`), and that running is theirs: the page's Run button, or
  `paragon blueprint run <id> "the request"`.
- **After a run**: `blueprint.runs(name, 3)` - what each run did; offer to adjust the team and let
  them run it again.
