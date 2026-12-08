## Input format

The workflow net is given as JSON:

- `start` / `end`: the source place (holds the initial token) and the sink place.
- `places`: place id → label (`null` = unlabelled).
- `transitions`: transition id → object with
  - `label`: the task name. If missing, the transition is a silent step and is not a task.
  - `split`: WoPeD operator on the output side. `"AND"` produces a token in every output
    place, `"XOR"` produces a token in exactly one output place.
  - `join`: WoPeD operator on the input side. `"AND"` consumes a token from every input place,
    `"XOR"` consumes a token from exactly one input place.
  - no `split` / `join`: ordinary Petri net transition. It consumes from all input places and
    produces in all output places (behaves like AND).
  - `subprocess`: id of a subnet in `subnets` (only present if subprocesses are passed on
    hierarchically).
- `arcs`: `[source, target]` or `[source, target, weight]`. Arcs always connect a place with a
  transition.
- `marking`: only present if the initial marking differs from one token in `start`.

Petri net semantics of places: a place with several outgoing arcs is an exclusive choice between
the following transitions; a place with several incoming arcs merges alternative paths.
