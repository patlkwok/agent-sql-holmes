# Agent SQL Holmes - Puzzle Validation Strategy

## 1. Objective

Every generated game must be proven to have:

- exactly one Stage 1 solution;
- exactly one Stage 2 solution after the stage gate;
- an evidence path accessible through the same controlled SQL interface used by
  humans and agents;
- natural-language instructions that faithfully express the generated clue
  predicates;
- no answer, seed, label, or Stage 2 leakage.

No single validation technique establishes all of these properties. Validation is a
layered pipeline. Deterministic checks are authoritative for correctness and
uniqueness. Human and LLM review test linguistic clarity but never replace the
deterministic proof.

## 2. Generation contract

The first-release generator does not ask an LLM to invent instructions. It selects
from at least four structurally distinct case-plan families and creates a typed
semantic puzzle specification containing:

- crime or incident family;
- Stage 1 and Stage 2 relational paths;
- required table and operator sets;
- public Stage 1 clue predicates;
- hidden Stage 2 clue predicates;
- required relational paths;
- generated clue values;
- difficulty and decoy requirements.

A deterministic renderer turns this specification into natural-language
instructions using a versioned pool of human-reviewed templates. Randomization
changes plan structure, slot values, clue carriers, prose form, and optional clue
ordering, while each rendered sentence retains a precise typed meaning.

This design makes each reshuffle deterministic from its seed and prevents a
free-form model from silently changing the puzzle rules.

## 3. Mandatory per-puzzle validation

Every candidate database must pass all checks below before receiving a game ID or
becoming active.

### 3.1 Artifact and schema integrity

- Open the database in read-only mode.
- Verify the exact allowlisted gameplay tables, columns, indexes, and foreign keys.
- Verify foreign-key integrity and required non-null relationships.
- Reject unexpected tables, views, triggers, comments, or generator-only columns.
- Verify that private instructions, answers, seeds, and labels are absent.
- Record a checksum of the accepted immutable database.

### 3.2 Independent candidate enumeration

The validator is implemented separately from record construction. It receives the
database and the stage's semantic clues, but not the expected person ID or generator
answer labels.

For Stage 1:

1. use only the Stage 1 clue specification;
2. translate every clue into independent SQL predicates;
3. enumerate all stable person IDs satisfying their conjunction;
4. require exactly one candidate.

For Stage 2:

1. make the Stage 2 clue specification available only after the Stage 1 validation
   step succeeds;
2. translate its clues independently;
3. enumerate every qualifying stable person ID;
4. require exactly one candidate.

After enumeration, the evaluator may compare the sole candidate to the private
generator answer as an integrity check. The answer is never used to derive the
candidate set.

### 3.3 Clue contribution and difficulty

For each stage, calculate candidate counts for:

- each individual clue;
- cumulative clue prefixes;
- the full clue conjunction;
- the full conjunction with each clue removed in turn.

The `standard-v1` profile rejects a puzzle when:

- any individual clue directly identifies the answer;
- the final conjunction has zero or multiple candidates;
- a stated clue contradicts another clue;
- a clue references a missing record or unreachable relationship;
- the required path falls below the standard difficulty floor;
- decoys do not survive meaningful intermediate steps;
- a clue has no measurable role in the intended investigation.

The exact numeric thresholds are versioned with `standard-v1` and covered by
deterministic seed-suite tests.

### 3.4 Canonical controlled-API playthrough

The validator executes a canonical evidence-gathering sequence through the public
application contracts, never through a private database shortcut:

1. create a fresh human-mode test run;
2. retrieve only Stage 1 instructions and schema;
3. execute the canonical Stage 1 SQL through the controlled query service;
4. submit the enumerated Stage 1 person ID;
5. verify that Stage 2 was absent before submission and is now revealed;
6. retrieve any Stage 2 clue-bearing database record named by the revealed package,
   such as the Stage 1 person's interview;
7. execute the canonical Stage 2 SQL through the controlled query service;
8. submit the enumerated Stage 2 person ID;
9. require successful completion.

Repeat the contract test using the reference-agent action schemas. Both controllers
run inside a temporary candidate-only runtime, must reach the same evidence,
results, answers, and stage transitions, and are deleted before activation. They
never enter user history or leaderboards. This proves interface reachability; it
does not attempt to predict an individual human's skill.

### 3.5 Rendered-language consistency

Every rendered clue keeps an evaluator-only link to its typed predicate and source
values. Tests verify that:

- every generated value appears in its typed clue carrier (rendered instruction or
  gameplay record) using the intended wording or approved equivalent;
- units, ranges, dates, negation, inclusivity, and entity references are rendered
  correctly;
- clue reordering does not change meaning;
- no private field is interpolated;
- template snapshots remain human-readable;
- the rendered Stage 2 package is not present in pre-gate artifacts.

When a Stage 2 package intentionally points to a clue-bearing interview, validation
also requires the instruction package not to duplicate the interview's generated
predicate values.

Because grammar is typed and versioned, linguistic review is performed on every
case-plan family, its template pool, and representative generated examples rather
than delegated to a nondeterministic model for the proof of every seed.

### 3.6 Leakage and immutability

Run the release-blocking leakage tests in `docs/threat-model.md`, verify that accepted
database bytes remain unchanged, and ensure the new file follows:

`runtime/puzzles/puzzle_[game_id].db`

Any future filename containing a game ID uses the same underscore convention, such
as `manifest_12.json` or `validation_12.json`.

### 3.7 Structural diversity

Every generated plan has a normalized fingerprint containing:

- case-plan family and incident family;
- relevant tables per stage;
- relational edges and path ordering;
- predicate and aggregation types;
- clue-bearing record types;
- Stage 1-to-Stage 2 relationship;
- decoy strategy.

Validation rejects:

- a candidate with the same fingerprint as the immediately previous game;
- a candidate whose normalized fingerprint is not distinct under the
  `standard-v1` adjacent-game threshold;
- a release seed suite that does not exercise every first-release plan family;
- a suite whose normalized canonical SQL signatures collapse to one reusable
  strategy.

For `standard-v1`, the runtime adjacent-game threshold requires a different
normalized fingerprint. The deterministic game-ID family cycle additionally makes
the adjacent family and canonical SQL signatures different. Broader distance and
cross-family transfer checks remain release-suite checks rather than runtime
reshuffle work.

Cross-game tests remove literal values from canonical solutions and verify that a
query shape from one family does not solve another family by simple substitution.

## 4. Human and LLM semantic certification

Typed templates greatly reduce natural-language ambiguity, but deterministic
predicates cannot by themselves establish that prose is clear to a reader.

Before a template version is released:

1. a human reviewer solves representative unseen seeds from the rendered
   instructions;
2. an independent LLM receives only the ordinary reference-agent interface and
   attempts the same seeds;
3. the reviewer and model must cite the SQL evidence used for each answer;
4. failures are inspected for ambiguous wording, inaccessible evidence, or agent
   weakness;
5. template or generation changes require the certification suite to run again.

The current semantic-certification model is the exact OpenRouter model slug:

`openai/gpt-5.6-sol`

This is the current OpenAI flagship model available through OpenRouter. The exact
slug, reasoning setting, prompt version, reference-agent version, tokens, cost, and
trace are stored with certification results. A moving alias is not used because it
would make certification results irreproducible. The pinned model is reviewed and
updated explicitly when preparing a new benchmark release.

The Settings page stores a different default for optional local semantic checks on
newly generated puzzles and an explicit opt-in toggle. That convenience setting does not change the pinned
release-certification model or make an LLM check part of the deterministic
uniqueness proof.

LLM certification is not used to manufacture expected answers and is not the
mathematical uniqueness oracle. A model success cannot make an ambiguous puzzle
valid, and a model failure cannot override a deterministic uniqueness proof without
human diagnosis.

## 5. Runtime reshuffle behavior

The mandatory deterministic pipeline runs for every Reshuffle Game operation. It is
sufficient to accept a puzzle because all prose comes from a certified template
version.

The local application must not require an OpenRouter key merely to generate a puzzle
for human play. When enabled, the local setting runs the selected LLM certification
playthrough after deterministic validation and activation during reshuffle. Such runs:

- are excluded from leaderboards;
- are stored as validator runs;
- never receive expected answers or private labels;
- cannot replace any deterministic gate;
- record their cost separately.

The UI reports the resulting run in local history with purpose
`semantic_validation`. It is diagnostic: failure leaves the deterministically valid
puzzle active for human inspection.

## 6. Rejection and activation

Validation is fail-closed:

- A candidate that fails a mandatory check receives no game ID.
- The rejection record is evaluator-only.
- The generator may try a new seed within a bounded attempt limit.
- The currently active game remains unchanged throughout generation.
- A new game ID is assigned only after every mandatory check passes.
- Database persistence and active-game switching occur atomically from the
  application's perspective.

## 7. Required automated test families

- Unit tests for every clue predicate and renderer.
- Mutation tests that introduce a second valid candidate and require rejection.
- Mutation tests that remove the only valid candidate and require rejection.
- Tests for missing joins, contradictory ranges, and broken foreign keys.
- Tests proving individual clues are non-unique and the full conjunction is unique.
- Human-controller and agent-controller canonical API playthroughs.
- Stage 2 absence and early-submission tests.
- Seed determinism and database checksum tests.
- Filename and hidden-metadata leakage tests.
- Template snapshot and semantic-certification fixtures.
- Plan-fingerprint distance and normalized-query diversity tests.
- Cross-family query-strategy transfer tests.
- Coverage of every first-release case-plan family.
- A broad deterministic seed suite treated as release-blocking.
