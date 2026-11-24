# Conditional repair experiment

Twenty-four new synthetic cases, three configurations, and two repeats produced 144 trials.
The cases span eight domain families and include eight assumption violations, eight interacting
two-defect cases, and eight cases without a healthy Git revision.

| Configuration | Oracle-correct repairs | Median latency | Median reported tokens | Total reported tokens | Agent calls | Full localization in top 3 | False accepts |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Git symbol rollback | 45/48 | 0.70 s | 0 | 339,766 | 16/48 | 48/48 | 3/48 |
| Flat retrieval | 44/48 | 16.32 s | 18,153.5 | 1,124,739 | 48/48 | 48/48 | 4/48 |
| Graph expansion | 45/48 | 3.96 s | 379 | 436,076 | 16/48 | 46/48 | 3/48 |

The graph configuration used 61.2% fewer reported tokens than flat retrieval and avoided
32 of its 48 coding-agent handoffs. The Git baseline was faster and used fewer tokens than
the graph configuration with the same oracle-correct repair count. This study supplies no
correctness advantage for graph expansion over the Git baseline.

All configurations accepted 48 repairs after public and regression checks. The private oracle
rejected ten accepted repairs across the 144 trials. False acceptance rates among accepted
repairs were 6.25% for Git, 8.33% for retrieval, and 6.25% for graph expansion. Regression
checks provide bounded evidence. Passing them did not guarantee the held-out behavior.

For cases without healthy history, every configuration called the coding agent in all 16
trials. Correctness was 15/16 for Git and graph and 16/16 for retrieval. The native rollback
stage requires a reference revision.

Localization means every seeded cause appears in the final top-three hypothesis list.
Mean cause recall was 100% for Git and retrieval and 97.9% for graph expansion. A correctly
localized defect can still receive an incomplete or incorrect repair.

The model was GPT-6.2-sol with medium effort for all fallbacks, with local Qwen 2.5 Coder 3B
for shared intent analysis in the retrieval and graph configurations. Every configuration had
the same source, public tests, regression checks, and available Git history. Retrieval and
graph used the same intent analyser and shortlist. Graph additionally expanded dependency
and value-flow edges. Native proposal limits and acceptance checks were shared.

Latency includes native search, any agent fallback, and regression gating. Fixture preparation
and private scoring are excluded. Token totals include reported cached input and output and
local-model usage. All 144 trials have known token counts. Local usage may omit failed retries.
The source was included in fallback prompts to reduce extra tool calls.

Two repeats were selected in response to the user's token-budget request. The trial order
was randomized with seed 71. Runs crossed an API-quota interruption and resumed with identical
configuration. Provider load and cache state were not controlled. Two repeats and eight related
domain families support descriptive comparisons, without strong statistical confidence.

A corpus-generator error initially replaced the assumption and interacting mutation lists with a single policy mutation. It was corrected
before this final study, and checks now require exactly two defects and prove that fixing
either alone still fails the private oracle. The corrected corpus checksum is recorded in the
configuration. Twenty-four earlier trials were reused only where complete case definitions
were identical. Other old-suite observations are excluded from these results.

All 144 acceptance decisions, oracle outcomes, and localization scores were independently
replayed on fresh repositories. The corpus is synthetic and small. These results do not
establish behavior on production repositories or real incident histories.

The [configuration](config.json), [individual trials](trials.json), [summary](summary.json),
and [budget/corpus amendments](amendments.json) preserve the experiment. The corrected corpus
is in commit `d37abb2`. The experiment's Node repair engine was frozen in `f853b47`.
