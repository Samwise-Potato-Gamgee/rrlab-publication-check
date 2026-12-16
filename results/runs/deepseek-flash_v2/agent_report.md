# Agent report (main)

## Counts

| Group | N | Right | Wrong | Unsure (human) | Simple right | Simple not right |
|---|---:|---:|---:|---:|---:|---:|
| All cases | 63 | 59 | 1 | 3 | 35 | 28 |
| Real cases | 43 | 39 | 1 | 3 | 35 | 8 |
| Trap cases | 20 | 20 | 0 | 0 | 0 | 20 |
| extra | 36 | 35 | 0 | 1 | 22 | 14 |
| missing | 7 | 6 | 1 | 0 | 2 | 5 |
| wrong_year | 20 | 18 | 0 | 2 | 11 | 9 |

Simple comparison: always give the most common correct answer for that problem.

## Checks

- Answers not passed on (not unsure): right 59 of 60.
- Evidence check stopped an answer: 0 times.
- Comparison: The agent is better than the simple comparison.

## Wrong answers

| Title | Agent answer | Correct answer | Agent reason |
|---|---|---|---|
| Pose Estimation of an Autonomous Drilling Excavator. | other_version | outside_default_search | The lab list records the 2024 MTM & Robotics version, while OpenAlex exposes only the 2025 Mechanisms and Machine Science book chapter with the same title; no separate OpenAlex entry for the lab-listed conference version appears. |

## Timing

- Total: 155.5 s; mean per case: 2.47 s; median: 1.70 s; min/max: 0.82/19.43 s.
- Per-case times are in the agent answers CSV.
